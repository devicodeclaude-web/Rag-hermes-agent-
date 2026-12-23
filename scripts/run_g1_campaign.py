#!/usr/bin/env python3
"""G1 RAG campaign worker (external GPU + Qdrant) — INTERMEDIATE, NOT pre-registered.

G1 is the production RAG path: retrieval R3 (dense+sparse/RRF) + canonical ACL
barrier + locked reranking + cited generation, bound to ONE audited Qdrant
runtime and contrasted with the no-retrieval G0 baseline.

The scored core is `execute_g1_campaign`: it takes already-resolved inputs and
INJECTED components (chunker, hybrid encoder, reranker, tokenizer, generator),
runs `run_bound_audited_g1_campaign_with_records`, and returns the G1 report body
via `build_g1_report`. It performs NO IO and no model/Qdrant construction, so it
is unit-tested on CPU with fakes + patched Qdrant clients (see test_g1_worker.py).

`main()` resolves the manifest/dataset/corpus/models/git and builds the REAL
components (BGE-M3, BGE-reranker, vLLM generator) against a live Qdrant; it runs
only on the pod. The heavy imports (torch, FlagEmbedding) live inside
`_build_components` so this module imports without a GPU. The staging report is
written to RAG_G1_OUTPUT; scripts/run_g1_campaign_with_receipt.py wraps this
command with run_with_receipt to publish the only consumable artifact.

See docs/g1-campaign-runbook-fr.md for the end-to-end external procedure.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import platform
import re
import time
import tempfile
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence, cast
from urllib.parse import urlsplit

from rag_hermes.abstention_calibration import (
    publish_gpu_report_atomic,
    read_clean_repository_revision,
    read_repository_json_snapshot,
    read_repository_snapshot,
    require_clean_code_revision,
)
from rag_hermes.acl import AuthorizationContext, Chunk
from rag_hermes.g1_audited_candidates import run_bound_audited_g1_campaign_with_records
from rag_hermes.g1_report import build_g1_report
from rag_hermes.generator import validate_endpoint
from rag_hermes.ingestion import Document
from rag_hermes.eval_corpus import corpus_manifest_payload
from rag_hermes.qdrant_identity import validate_audit_tokens

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "data/results"
MANIFEST = Path(
    os.environ.get("RAG_G1_MANIFEST", ROOT / "manifests/gpu/g1-human-154.json")
)
OUTPUT = Path(
    os.environ.get("RAG_G1_OUTPUT", RESULTS / "g1_human_154_report.json")
)

# The G1 generator decodes at temperature 0 / max_tokens 512, identical to the G0
# baseline receipt so the two configurations are compared under locked decoding.
_REQUIRED_DECODING = {"temperature": 0, "max_tokens": 512}
_SOURCE_URI_RE = re.compile(
    r"git\+https://github\.com/NousResearch/hermes-agent\.git@"
    r"([0-9a-f]{40})#([A-Za-z0-9_./-]+)"
)


def _check_effective_profile(
    hybrid: Mapping[str, object], manifest: Mapping[str, object] | None = None,
) -> None:
    """The current repository hardcodes these values in hybrid_candidates()."""
    effective = {
        "dense_candidates": 40, "sparse_candidates": 40,
        "fusion_k": 60, "dense_weight": 1.0, "sparse_weight": 1.0,
        "fusion": "weighted_reciprocal_rank_fusion",
        "deduplication_key": "chunk_id",
    }
    for key, value in effective.items():
        if hybrid.get(key) != value or type(hybrid.get(key)) is not type(value):
            raise ValueError(f"G1 hybrid {key} disagrees with effective retrieval code")
    if manifest is None:
        return
    blocks = {
        "retrieval": {"stage": "R3", "reranked": True},
        "embedding": {
            "precision": "fp32", "batch_size": 1, "dense_dimension": 1024,
            "return_dense": True, "return_sparse": True,
            "return_colbert_vecs": False,
        },
        "reranker": {"precision": "fp16", "truncation_policy": "reject"},
    }
    for block_name, expected in blocks.items():
        block = manifest.get(block_name)
        if not isinstance(block, dict):
            raise ValueError(f"G1 {block_name} block is required")
        for key, value in expected.items():
            if block.get(key) != value or type(block.get(key)) is not type(value):
                raise ValueError(f"G1 {block_name}.{key} disagrees with effective code")
    chunking = manifest.get("chunking")
    reranker = manifest["reranker"]
    if not isinstance(chunking, dict) or not isinstance(reranker, dict):
        raise ValueError("G1 chunking/reranker block is required")
    raw_budgets = (
        chunking.get("question_max_tokens"), chunking.get("passage_max_tokens"),
        chunking.get("special_token_reserve"), reranker.get("max_length"),
    )
    if any(type(value) is not int or value < 1 for value in raw_budgets):
        raise ValueError("G1 chunking token budget must be positive integers")
    question_budget, passage_budget, reserve, pair_budget = cast(
        tuple[int, int, int, int], raw_budgets,
    )
    if question_budget + passage_budget + reserve > pair_budget:
        raise ValueError("G1 chunking token budget exceeds reranker pair budget")


def _check_question_budget(
    cases: Sequence[Mapping[str, object]], tokenizer: object, limit: int,
) -> None:
    """Reject inputs above the question budget the manifest claims was used."""
    if type(limit) is not int or limit < 1 or not callable(tokenizer):
        raise ValueError("question_max_tokens requires a callable tokenizer and positive limit")
    encode = cast(Callable[..., Mapping[str, Sequence[int]]], tokenizer)
    for case in cases:
        question = case.get("question")
        if type(question) is not str or not question:
            raise ValueError("G1 case question is missing")
        encoded = encode(question, add_special_tokens=False, truncation=False)
        if len(encoded["input_ids"]) > limit:
            raise ValueError("G1 question_max_tokens exceeded in dataset")


def _new_model_run_root(parent: Path) -> Path:
    """Avoid stale cache files and reduce concurrent-writer exposure on a pod."""
    parent.mkdir(parents=True, exist_ok=True)
    if parent.is_symlink():
        raise ValueError("model root must not be a symlink")
    return Path(tempfile.mkdtemp(prefix="g1-", dir=parent))


def _check_generator_alias(generator: Mapping[str, object], model: str) -> None:
    """Matching an alias is necessary, but cannot attest the served checkpoint."""
    alias = generator.get("served_model_name")
    if not isinstance(alias, str) or not alias or model != alias:
        raise ValueError("RAG_GENERATOR_MODEL must equal manifest served_model_name")


def _check_generator_url(base_url: str) -> None:
    """Only a bare /v1 endpoint may be copied into an auditable receipt."""
    try:
        validate_endpoint(base_url)
        parsed = urlsplit(base_url)
    except ValueError:
        raise ValueError("generator URL must be a bare /v1 endpoint") from None
    if (parsed.path not in ("/v1", "/v1/") or "?" in base_url
            or "#" in base_url or any(ord(char) < 33 or ord(char) > 126
                                        for char in base_url)):
        raise ValueError("generator URL must be a bare /v1 endpoint")


def _check_gpu_hardware(
    expected: Mapping[str, object], model: str, count: int, vram_bytes: int,
) -> dict[str, object]:
    minimum = expected.get("minimum_vram_gib")
    if (not isinstance(minimum, (int, float)) or isinstance(minimum, bool)
            or not math.isfinite(minimum) or minimum <= 0
            or model != expected.get("gpu_model") or count != expected.get("gpu_count")
            or vram_bytes < minimum * 1024**3):
        raise ValueError("GPU hardware does not match the G1 manifest")
    return {"gpu_model": model, "gpu_count": count,
            "vram_gib": vram_bytes / 1024**3}


def _qdrant_credentials(env: Mapping[str, str], base_url: str) -> dict[str, str]:
    """Read scoped keys from ambient env; the receipt must never record them."""
    audit = env.get("RAG_QDRANT_G1_AUDIT_API_KEY", "")
    query = env.get("RAG_QDRANT_G1_QUERY_API_KEY", "")
    host = urlsplit(base_url).hostname
    if not audit and not query and host not in ("localhost", "127.0.0.1", "::1"):
        raise ValueError("unauthenticated Qdrant must run on a loopback URL")
    return {"audit_api_key": audit, "query_api_key": query}


def _verify_locked_files(directory: Path, lock: Mapping[str, object]) -> list[dict[str, object]]:
    """Verify locked model files before any tokenizer or model is loaded."""
    files = lock.get("files")
    if not isinstance(files, list) or not files:
        raise ValueError("model lock has no files")
    expected_paths = {str(item.get("path")) for item in files if isinstance(item, dict)}
    for candidate in directory.rglob("*"):
        if candidate.is_symlink():
            raise ValueError(f"symlink in model directory: {candidate.relative_to(directory)}")
        if candidate.is_file() and candidate.relative_to(directory).parts[0] != ".cache":
            if candidate.relative_to(directory).as_posix() not in expected_paths:
                raise ValueError(f"unlisted model file: {candidate.relative_to(directory)}")
    verified: list[dict[str, object]] = []
    for item in files:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            raise ValueError("invalid locked file entry")
        relative = Path(item["path"])
        path = directory / relative
        if (relative.is_absolute() or not path.resolve().is_relative_to(directory.resolve())
                or path.is_symlink() or not path.is_file()):
            raise ValueError("locked model path is missing or outside its directory")
        size = path.stat().st_size
        if size != item.get("size"):
            raise ValueError(f"locked file size mismatch: {relative}")
        sha = hashlib.sha256()
        blob = hashlib.sha1(f"blob {size}\0".encode("ascii"))
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(8 * 1024 * 1024), b""):
                sha.update(block)
                blob.update(block)
        digest = sha.hexdigest()
        if item.get("sha256") is not None and digest != item["sha256"]:
            raise ValueError(f"locked file sha256 mismatch: {relative}")
        if item.get("sha256") is None and blob.hexdigest() != item.get("git_oid"):
            raise ValueError(f"locked file git blob mismatch: {relative}")
        verified.append({"path": str(relative), "size": size, "sha256": digest})
    return verified


def execute_g1_campaign(
    *,
    base_url: str,
    collection: str,
    source_path: Path,
    expected_source_sha256: str,
    expected_manifest_sha256: str,
    chunker: Callable[[Document], list[Chunk]],
    embed_hybrid: Callable[[str], tuple[list[float], dict[str, float]]],
    reranker: object,
    tokenizer: object,
    generator: Callable[[str, tuple[Chunk, ...]], str],
    cases: Sequence[Mapping[str, object]],
    documents: Mapping[str, Mapping[str, object]],
    evaluation_manifest: Mapping[str, object],
    context_for_case: Callable[[Mapping[str, object]], AuthorizationContext],
    k: int,
    gpu_manifest: Mapping[str, object],
    manifest_path: str,
    manifest_sha256: str,
    code_revision: str,
    dataset_attestation: Mapping[str, str],
    source_attestation: Mapping[str, str],
    protocol_attestation: Mapping[str, str] | None,
    generator_identity: Mapping[str, object],
    retrieval_profile: Mapping[str, object],
    hardware: Mapping[str, object],
    audit_api_key: str = "",
    query_api_key: str = "",
    candidate_limit: int = 20,
    top_k: int = 8,
    max_length: int = 512,
    batch_size: int = 1,
    stage_observer: Callable[[str, str, str, float], None] | None = None,
) -> dict[str, object]:
    """Run the bound audited G1 campaign and assemble its report body (no IO).

    Delegates every security guarantee to `run_bound_audited_g1_campaign_with_records`
    (opening/closing audit, provenance/ACL fail-closed, no forged terminal status)
    and the report integrity to `build_g1_report` (metrics + per-case records +
    provenance, quality_gate_passed=False). A provenance/ACL/harness divergence
    propagates and aborts without a report, exactly as on the bound path.
    """
    started = time.monotonic()
    report, records = run_bound_audited_g1_campaign_with_records(
        base_url=base_url, collection=collection, source_path=source_path,
        expected_source_sha256=expected_source_sha256,
        expected_manifest_sha256=expected_manifest_sha256, chunker=chunker,
        embed_hybrid=embed_hybrid, reranker=reranker, tokenizer=tokenizer,
        generator=generator, cases=cases, documents=documents,
        manifest=evaluation_manifest, context_for_case=context_for_case, k=k,
        audit_api_key=audit_api_key, query_api_key=query_api_key,
        candidate_limit=candidate_limit, top_k=top_k, max_length=max_length,
        batch_size=batch_size, stage_observer=stage_observer,
    )
    campaign_seconds = time.monotonic() - started
    return build_g1_report(
        manifest=gpu_manifest, manifest_path=manifest_path,
        manifest_sha256=manifest_sha256, code_revision=code_revision,
        index_snapshot_sha256=expected_manifest_sha256,
        dataset_attestation=dataset_attestation,
        source_attestation=source_attestation,
        protocol_attestation=protocol_attestation,
        generator_identity=generator_identity, retrieval_profile=retrieval_profile,
        report=report, records=records, hardware=hardware,
        campaign_seconds=campaign_seconds,
    )


def _build_components(manifest: Mapping[str, Any], model_root: Path,
                      *, index_only: bool = False) -> dict[str, object]:
    """Build the REAL GPU components. External only: imports torch/FlagEmbedding.

    Mirrors scripts/run_bge_gpu_smoke.py for the encoder/reranker and
    rag_hermes.generator.OpenAICompatibleGenerator for cited generation.
    """
    import numpy as np  # noqa: WPS433 (heavy, external-only)
    from functools import partial
    os.environ["HF_HUB_ENABLE_HF_TRANSFER"] = "0"
    from huggingface_hub import snapshot_download
    from transformers import AutoTokenizer
    from FlagEmbedding import BGEM3FlagModel
    if not index_only:
        from FlagEmbedding import FlagReranker

    from rag_hermes.abstention_calibration import read_model_lock_snapshots
    from rag_hermes.generator import OpenAICompatibleGenerator
    from rag_hermes.ingestion import chunk_document_tokens

    locks = read_model_lock_snapshots(ROOT, manifest)
    emb_lock = locks["embedding"]["data"]
    rerank_lock = locks["reranker"]["data"]
    if (manifest["chunking"]["tokenizer"] != rerank_lock["repo_id"]
            or manifest["chunking"]["tokenizer_revision"] != rerank_lock["revision"]):
        raise ValueError("chunking tokenizer identity differs from reranker lock")
    model_root.mkdir(parents=True, exist_ok=True)
    emb_dir = Path(snapshot_download(
        repo_id=emb_lock["repo_id"], revision=emb_lock["revision"],
        local_dir=model_root / "bge-m3", local_dir_use_symlinks=False,
        allow_patterns=[item["path"] for item in emb_lock["files"]],
    ))
    rerank_dir = Path(snapshot_download(
        repo_id=rerank_lock["repo_id"], revision=rerank_lock["revision"],
        local_dir=model_root / "bge-reranker-v2-m3", local_dir_use_symlinks=False,
        allow_patterns=[item["path"] for item in rerank_lock["files"]],
    ))
    emb_verified = _verify_locked_files(emb_dir, emb_lock)
    rerank_verified = _verify_locked_files(rerank_dir, rerank_lock)
    chunking = manifest["chunking"]
    tokenizer = AutoTokenizer.from_pretrained(str(rerank_dir), local_files_only=True)
    chunker = partial(
        chunk_document_tokens, tokenizer=tokenizer,
        max_passage_tokens=int(chunking["passage_max_tokens"]),
        overlap_tokens=int(chunking["overlap_tokens"]),
        tokenizer_name=chunking["tokenizer"],
        tokenizer_revision=chunking["tokenizer_revision"],
    )
    embedding = manifest["embedding"]
    embedder = BGEM3FlagModel(str(emb_dir), use_fp16=(embedding["precision"] == "fp16"), device="cuda")

    def embed_hybrid(query: str) -> tuple[list[float], dict[str, float]]:
        output = embedder.encode(
            [query], batch_size=1, max_length=int(embedding["max_length"]),
            return_dense=True, return_sparse=True, return_colbert_vecs=False,
        )
        dense = np.asarray(output["dense_vecs"][0], dtype=np.float32).tolist()
        sparse = {str(key): float(value) for key, value in output["lexical_weights"][0].items()}
        return dense, sparse

    if index_only:
        if (_verify_locked_files(emb_dir, emb_lock) != emb_verified
                or _verify_locked_files(rerank_dir, rerank_lock) != rerank_verified):
            raise ValueError("locked model bytes changed during initialization")
        return {"chunker": chunker, "embed_hybrid": embed_hybrid}
    reranker = FlagReranker(str(rerank_dir), use_fp16=True, device="cuda")
    if (_verify_locked_files(emb_dir, emb_lock) != emb_verified
            or _verify_locked_files(rerank_dir, rerank_lock) != rerank_verified):
        raise ValueError("locked model bytes changed during initialization")
    base_url = os.environ["RAG_GENERATOR_BASE_URL"]
    model = os.environ["RAG_GENERATOR_MODEL"]
    api_key = os.environ.get("RAG_GENERATOR_API_KEY", "")
    generator = OpenAICompatibleGenerator(base_url=base_url, model=model, api_key=api_key)
    return {
        "chunker": chunker, "embed_hybrid": embed_hybrid, "reranker": reranker,
        "tokenizer": tokenizer, "generator": generator,
        "emb_lock": emb_lock, "rerank_lock": rerank_lock,
        "emb_verified": emb_verified, "rerank_verified": rerank_verified,
        "served_model_name": model, "endpoint_host": urlsplit(base_url).hostname,
    }


def _check_protocol_freeze(
    protocol_block: object, protocol_attestation: dict[str, str] | None,
) -> None:
    """protocol_sha256 present EXACTLY when status is FROZEN_*, and must match.

    Pure (no IO). Mirrors scripts/run_closed_book_g0.check_protocol_freeze_consistency.
    While the protocol is a DRAFT this is a no-op (no pin, not frozen).
    """
    block = protocol_block if isinstance(protocol_block, dict) else {}
    pinned = block.get("protocol_sha256")
    status = block.get("evaluation_protocol_status")
    is_frozen = isinstance(status, str) and status.startswith("FROZEN")
    has_pin = isinstance(pinned, str) and pinned != ""
    if has_pin != is_frozen:
        raise ValueError(
            "manifest protocol freeze is inconsistent: protocol_sha256 must be "
            "present exactly when evaluation_protocol_status is FROZEN_*"
        )
    if has_pin:
        if re.fullmatch(r"[0-9a-f]{64}", pinned) is None:
            raise ValueError("manifest protocol_sha256 must be 64 lowercase hex")
        actual = protocol_attestation.get("sha256") if protocol_attestation else None
        if actual != pinned:
            raise ValueError(
                f"frozen protocol_sha256 mismatch: manifest pins {pinned}, "
                f"actual {actual}"
            )


def _load_cases(dataset_payload: bytes) -> list[dict[str, object]]:
    """Parse the evaluation-v2 rows; the scorer validates them against documents."""
    cases: list[dict[str, object]] = []
    for line in dataset_payload.decode("utf-8").splitlines():
        if line.strip():
            cases.append(json.loads(line))
    if not cases:
        raise ValueError("G1 dataset is empty")
    return cases


def _check_human_154_cases(cases: Sequence[Mapping[str, object]]) -> None:
    """Guard the declared human-154 campaign shape before the GPU run."""
    if len(cases) != 154:
        raise ValueError("G1 human-154 requires exactly 154 cases")
    ids = [case.get("case_id") for case in cases]
    if any(type(case_id) is not str or not case_id for case_id in ids) or len(set(ids)) != 154:
        raise ValueError("G1 human-154 requires unique nonempty case_id values")
    simple = sum(case.get("category") == "simple" and case.get("should_abstain") is False
                 for case in cases)
    no_answer = sum(case.get("category") == "no_answer" and case.get("should_abstain") is True
                    for case in cases)
    if simple != 122 or no_answer != 32:
        raise ValueError("G1 human-154 requires 122 simple and 32 no_answer cases")


def _evaluation_manifest(
    cases: Sequence[Mapping[str, object]], corpus_payload: bytes,
) -> dict[str, str]:
    """Bind every case's declared source identity to actual corpus bytes."""
    revisions = {str(case["source_revision"]) for case in cases}
    corpus_shas = {str(case["corpus_manifest_sha"]) for case in cases}
    if len(revisions) != 1 or len(corpus_shas) != 1:
        raise ValueError("dataset mixes source_revision/corpus_manifest_sha values")
    declared = {
        "source_revision": revisions.pop(),
        "corpus_manifest_sha": corpus_shas.pop(),
    }
    actual = corpus_manifest_payload(corpus_payload)
    for field in ("source_revision", "corpus_manifest_sha"):
        if declared[field] != actual[field]:
            raise ValueError(f"G1 {field} disagrees with attested corpus bytes")
    # corpus_manifest_payload extracts the sole revision it can find, but does
    # not reject documents with a missing/unrecognized source_uri revision.
    for line in corpus_payload.decode("utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        source_uri = row.get("source_uri")
        match = _SOURCE_URI_RE.fullmatch(source_uri) if isinstance(source_uri, str) else None
        if (match is None or match.group(1) != declared["source_revision"]
                or ".." in match.group(2).split("/")):
            raise ValueError("G1 source_revision must match every corpus document")
    return declared


def _load_documents(corpus_payload: bytes) -> dict[str, dict[str, object]]:
    """Project the canonical corpus JSONL onto the scorer's documents mapping."""
    documents: dict[str, dict[str, object]] = {}
    for line in corpus_payload.decode("utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        documents[str(row["document_id"])] = {
            "content": row["content"],
            "visibility": row["visibility"],
            "tenant_id": row["tenant_id"],
        }
    if not documents:
        raise ValueError("G1 corpus is empty")
    return documents


def _public_context_factory(
    corpus_payload: bytes,
) -> Callable[[Mapping[str, object]], AuthorizationContext]:
    """One evaluator reader for the all-public human-154 track.

    Fail-closed: a case whose access_scope is not 'public' is rejected rather than
    silently authorized, because this worker only wires the public track.
    """
    tenants: set[str] = set()
    clearance = 0
    for line in corpus_payload.decode("utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        tenants.add(str(row["tenant_id"]))
        clearance = max(clearance, int(row["classification"]))
    if len(tenants) != 1:
        raise ValueError("public track corpus must share one tenant")
    tenant = tenants.pop()
    context = AuthorizationContext(tenant, "evaluator", (), clearance)

    def context_for_case(case: Mapping[str, object]) -> AuthorizationContext:
        if case.get("access_scope") != "public":
            raise ValueError("G1 worker only wires the public human-154 track")
        return context

    return context_for_case


def main() -> None:
    expected_manifest_sha = os.environ.get("RAG_G1_MANIFEST_SHA256")
    if not expected_manifest_sha:
        raise ValueError("G1 run requires an attested manifest SHA-256 (RAG_G1_MANIFEST_SHA256)")
    manifest, manifest_attestation = read_repository_json_snapshot(
        ROOT, MANIFEST, expected_manifest_sha
    )
    manifest_path = os.environ.get("RAG_G1_MANIFEST_PATH", manifest_attestation["path"])
    if (ROOT / manifest_path).resolve() != MANIFEST.resolve():
        raise ValueError("attested manifest path does not match RAG_G1_MANIFEST")

    generator_manifest = manifest.get("generator")
    if not isinstance(generator_manifest, dict):
        raise ValueError("manifest must define a generator object")
    if generator_manifest.get("decoding") != _REQUIRED_DECODING:
        raise ValueError(
            "manifest generator.decoding must be exactly "
            f"{_REQUIRED_DECODING} to match the cited generator"
        )
    retrieval = manifest.get("retrieval")
    hybrid = manifest.get("hybrid")
    reranker_cfg = manifest.get("reranker")
    qdrant = manifest.get("qdrant")
    if (not isinstance(retrieval, dict) or not isinstance(hybrid, dict)
            or not isinstance(reranker_cfg, dict) or not isinstance(qdrant, dict)):
        raise ValueError("manifest retrieval/hybrid/reranker/qdrant blocks are required")
    _check_effective_profile(hybrid, manifest)

    # The audited index snapshot SHA is the ingestion artifact (runbook step 1):
    # it is what the opening/closing audit compares the live collection against.
    expected_index_sha = os.environ.get("RAG_G1_INDEX_SNAPSHOT_SHA256", "")
    if re.fullmatch(r"[0-9a-f]{64}", expected_index_sha) is None:
        raise ValueError(
            "G1 run requires RAG_G1_INDEX_SNAPSHOT_SHA256 (64 hex): the canonical "
            "snapshot SHA of the ingested Qdrant collection (see runbook step 1)"
        )

    code_revision = require_clean_code_revision(
        os.environ.get("RAG_CODE_REVISION"),
        read_clean_repository_revision(ROOT),
        "",
    )

    dataset_rel = manifest["corpus"]["questions"]
    dataset_payload, dataset_attestation = read_repository_snapshot(
        ROOT, ROOT / dataset_rel
    )
    cases = _load_cases(dataset_payload)
    _check_human_154_cases(cases)

    corpus_docs = manifest["corpus"]["documents"]
    if not isinstance(corpus_docs, list) or len(corpus_docs) != 1:
        raise ValueError("G1 manifest corpus.documents must list exactly one source")
    source_path = (ROOT / str(corpus_docs[0])).resolve()
    corpus_payload, source_attestation = read_repository_snapshot(ROOT, source_path)
    evaluation_manifest = _evaluation_manifest(cases, corpus_payload)
    documents = _load_documents(corpus_payload)
    context_for_case = _public_context_factory(corpus_payload)

    protocol_block = manifest.get("protocol")
    protocol_attestation: dict[str, str] | None = None
    if isinstance(protocol_block, dict):
        protocol_rel = protocol_block.get("evaluation_protocol")
        if isinstance(protocol_rel, str) and protocol_rel:
            _payload, protocol_attestation = read_repository_snapshot(
                ROOT, ROOT / protocol_rel
            )
    _check_protocol_freeze(protocol_block, protocol_attestation)

    base_url = os.environ.get("RAG_GENERATOR_BASE_URL")
    model = os.environ.get("RAG_GENERATOR_MODEL")
    if not base_url or not model:
        raise ValueError(
            "G1 run requires RAG_GENERATOR_BASE_URL and RAG_GENERATOR_MODEL "
            "(OpenAI-compatible endpoint served by vLLM)"
        )
    _check_generator_alias(generator_manifest, model)
    _check_generator_url(base_url)
    qdrant_credentials = _qdrant_credentials(os.environ, qdrant["url"])
    validate_audit_tokens(
        audit_key=qdrant_credentials["audit_api_key"],
        query_key=qdrant_credentials["query_api_key"],
        collection=qdrant["collection"],
    )

    # Actual GPU properties, not the values the manifest merely claims.
    import torch  # external GPU worker only
    hardware_block = manifest.get("hardware")
    if not isinstance(hardware_block, dict) or not torch.cuda.is_available():
        raise ValueError("G1 requires a manifest hardware block and a CUDA GPU")
    hardware = _check_gpu_hardware(
        hardware_block, torch.cuda.get_device_name(0), torch.cuda.device_count(),
        torch.cuda.get_device_properties(0).total_memory,
    )
    hardware["python"] = platform.python_version()

    model_root = Path(os.environ.get(
        "RAG_G1_MODEL_ROOT", Path.home() / ".cache/rag-hermes/g1-models",
    ))
    components = _build_components(manifest, _new_model_run_root(model_root))
    _check_question_budget(
        cases, components["tokenizer"], manifest["chunking"]["question_max_tokens"],
    )

    generator_identity = {
        "repo_id": generator_manifest.get("repo_id"),
        "revision": generator_manifest.get("revision"),
        "engine": generator_manifest.get("engine", "vllm"),
        "quantization": generator_manifest.get("quantization"),
        "served_model_name": components["served_model_name"],
        "endpoint_host": components["endpoint_host"],
        "decoding": _REQUIRED_DECODING,
        "embedding_lock": components["emb_lock"],
        "reranker_lock": components["rerank_lock"],
        "embedding_verified_files": components["emb_verified"],
        "reranker_verified_files": components["rerank_verified"],
        "served_checkpoint_verified": False,
    }
    top_k = int(retrieval["top_k"])

    body = execute_g1_campaign(
        base_url=qdrant["url"], collection=qdrant["collection"],
        source_path=source_path, expected_source_sha256=source_attestation["sha256"],
        expected_manifest_sha256=expected_index_sha,
        chunker=components["chunker"], embed_hybrid=components["embed_hybrid"],
        reranker=components["reranker"], tokenizer=components["tokenizer"],
        generator=components["generator"], cases=cases, documents=documents,
        evaluation_manifest=evaluation_manifest, context_for_case=context_for_case,
        k=top_k, gpu_manifest=manifest, manifest_path=manifest_path,
        manifest_sha256=manifest_attestation["sha256"], code_revision=code_revision,
        dataset_attestation=dataset_attestation, source_attestation=source_attestation,
        protocol_attestation=protocol_attestation,
        generator_identity=generator_identity,
        retrieval_profile={
            "stage": retrieval.get("stage", "R3"), "top_k": top_k,
            "reranked": bool(retrieval.get("reranked", True)),
            "dense_candidates": hybrid.get("dense_candidates"),
            "sparse_candidates": hybrid.get("sparse_candidates"),
            "reranker_candidates": hybrid.get("reranker_candidates"),
        },
        hardware=hardware,
        **qdrant_credentials,
        candidate_limit=int(hybrid["reranker_candidates"]), top_k=top_k,
        max_length=int(reranker_cfg["max_length"]),
        batch_size=int(reranker_cfg["batch_size"]),
    )
    publish_gpu_report_atomic(OUTPUT, RESULTS, body)
    print(json.dumps({
        "staging_output": str(OUTPUT),
        "case_count": body["metrics"]["case_count"],
        "recall_at_k": body["metrics"]["recall_at_k"],
        "security_gate_passed": body["metrics"]["security_gate_passed"],
        "backend_error_count": body["metrics"]["backend_error_count"],
        "answered_for_review": body["human_review_sample"]["answered_count"],
    }, indent=2))


if __name__ == "__main__":
    main()
