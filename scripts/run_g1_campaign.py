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

import json
import os
import platform
import re
import time
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence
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
from rag_hermes.ingestion import Document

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
        batch_size=batch_size,
    )
    campaign_seconds = time.monotonic() - started
    return build_g1_report(
        manifest=gpu_manifest, manifest_path=manifest_path,
        manifest_sha256=manifest_sha256, code_revision=code_revision,
        dataset_attestation=dataset_attestation,
        source_attestation=source_attestation,
        protocol_attestation=protocol_attestation,
        generator_identity=generator_identity, retrieval_profile=retrieval_profile,
        report=report, records=records, hardware=hardware,
        campaign_seconds=campaign_seconds,
    )


def _build_components(manifest: Mapping[str, Any], model_root: Path) -> dict[str, object]:
    """Build the REAL GPU components. External only: imports torch/FlagEmbedding.

    Mirrors scripts/run_bge_gpu_smoke.py for the encoder/reranker and
    rag_hermes.generator.OpenAICompatibleGenerator for cited generation.
    """
    import numpy as np  # noqa: WPS433 (heavy, external-only)
    from functools import partial
    from huggingface_hub import snapshot_download
    from transformers import AutoTokenizer
    from FlagEmbedding import BGEM3FlagModel, FlagReranker

    from rag_hermes.abstention_calibration import read_model_lock_snapshots
    from rag_hermes.generator import OpenAICompatibleGenerator
    from rag_hermes.ingestion import chunk_document_tokens

    os.environ["HF_HUB_ENABLE_HF_TRANSFER"] = "0"
    locks = read_model_lock_snapshots(ROOT, manifest)
    emb_lock = locks["embedding"]["data"]
    rerank_lock = locks["reranker"]["data"]
    model_root.mkdir(parents=True, exist_ok=True)
    emb_dir = Path(snapshot_download(
        repo_id=emb_lock["repo_id"], revision=emb_lock["revision"],
        local_dir=model_root / "bge-m3", local_dir_use_symlinks=False,
    ))
    rerank_dir = Path(snapshot_download(
        repo_id=rerank_lock["repo_id"], revision=rerank_lock["revision"],
        local_dir=model_root / "bge-reranker-v2-m3", local_dir_use_symlinks=False,
    ))
    chunking = manifest["chunking"]
    tokenizer = AutoTokenizer.from_pretrained(str(rerank_dir), local_files_only=True)
    chunker = partial(
        chunk_document_tokens, tokenizer=tokenizer,
        max_passage_tokens=int(chunking["passage_max_tokens"]),
        overlap_tokens=int(chunking["overlap_tokens"]),
        tokenizer_name=chunking["tokenizer"],
        tokenizer_revision=chunking["tokenizer_revision"],
    )
    embedder = BGEM3FlagModel(str(emb_dir), use_fp16=True, device="cuda")
    embedding = manifest["embedding"]

    def embed_hybrid(query: str) -> tuple[list[float], dict[str, float]]:
        output = embedder.encode(
            [query], batch_size=1, max_length=int(embedding["max_length"]),
            return_dense=True, return_sparse=True, return_colbert_vecs=False,
        )
        dense = np.asarray(output["dense_vecs"][0], dtype=np.float32).tolist()
        sparse = {str(key): float(value) for key, value in output["lexical_weights"][0].items()}
        return dense, sparse

    reranker = FlagReranker(str(rerank_dir), use_fp16=True, device="cuda")
    base_url = os.environ["RAG_GENERATOR_BASE_URL"]
    model = os.environ["RAG_GENERATOR_MODEL"]
    api_key = os.environ.get("RAG_GENERATOR_API_KEY", "")
    generator = OpenAICompatibleGenerator(base_url=base_url, model=model, api_key=api_key)
    return {
        "chunker": chunker, "embed_hybrid": embed_hybrid, "reranker": reranker,
        "tokenizer": tokenizer, "generator": generator,
        "emb_lock": emb_lock, "rerank_lock": rerank_lock,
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


def _evaluation_manifest(cases: Sequence[Mapping[str, object]]) -> dict[str, object]:
    """Reconstruct the eval manifest the scorer checks each case against."""
    revisions = {str(case["source_revision"]) for case in cases}
    corpus_shas = {str(case["corpus_manifest_sha"]) for case in cases}
    if len(revisions) != 1 or len(corpus_shas) != 1:
        raise ValueError("dataset mixes source_revision/corpus_manifest_sha values")
    return {
        "source_revision": revisions.pop(),
        "corpus_manifest_sha": corpus_shas.pop(),
    }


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
    if not all(isinstance(block, dict) for block in (retrieval, hybrid, reranker_cfg, qdrant)):
        raise ValueError("manifest retrieval/hybrid/reranker/qdrant blocks are required")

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
    evaluation_manifest = _evaluation_manifest(cases)

    corpus_docs = manifest["corpus"]["documents"]
    if not isinstance(corpus_docs, list) or len(corpus_docs) != 1:
        raise ValueError("G1 manifest corpus.documents must list exactly one source")
    source_path = (ROOT / str(corpus_docs[0])).resolve()
    corpus_payload, source_attestation = read_repository_snapshot(ROOT, source_path)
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

    components = _build_components(manifest, ROOT / ".cache/models")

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
    }
    top_k = int(retrieval["top_k"])
    hardware_block = manifest.get("hardware")
    hardware = {
        "python": platform.python_version(),
        "gpu_model": hardware_block.get("gpu_model") if isinstance(hardware_block, dict) else None,
        "gpu_count": hardware_block.get("gpu_count") if isinstance(hardware_block, dict) else None,
    }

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
