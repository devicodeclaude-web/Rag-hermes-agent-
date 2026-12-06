#!/usr/bin/env python3
"""One-shot G1 human-154 index creation on the GPU pod; no rollback or receipt.

A failure after creation leaves a collection for MANUAL diagnosis. Never retry
against the same collection or delete it automatically. The returned SHA is a
canonical payload manifest, not proof of vector identity or write exclusion.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Callable, Sequence
from urllib.parse import urlsplit

from rag_hermes.abstention_calibration import (
    read_clean_repository_revision, read_repository_json_snapshot,
    read_repository_snapshot, require_clean_code_revision,
)
from rag_hermes.acl import Chunk
from rag_hermes.dataset import load_documents_payload
from rag_hermes.index_integrity import IndexSnapshotReport, audit_qdrant_index, verify_index_snapshot
from rag_hermes.ingestion import Document
from rag_hermes.qdrant_provision import _validated_indexes, provision_collection
from rag_hermes.qdrant_repository import QdrantChunkRepository, _snapshot_document
from rag_hermes.qdrant_rest import QdrantAuditClient, QdrantRestClient
from rag_hermes.qdrant_store import chunk_to_point
from scripts.run_g1_campaign import (
    ROOT, MANIFEST, _build_components, _check_effective_profile,
    _check_human_154_cases, _check_protocol_freeze, _evaluation_manifest,
    _load_cases, _new_model_run_root,
)

SPEC = Path("qdrant/payload-indexes.json")
# Capture the real validator separately from the injectable repository constructor.
_validate_chunk = QdrantChunkRepository._assert_chunk_matches_document


def require_python_312(version: tuple[int, int]) -> None:
    if version != (3, 12):
        raise ValueError("G1 indexing requires Python 3.12")


def preflight(root: Path, manifest_path: Path, manifest_sha: str,
              code_revision: str) -> tuple[dict[str, Any], list[Document], dict[str, Any]]:
    """Verify tracked inputs and checked-out revision before any Qdrant mutation."""
    require_clean_code_revision(code_revision, read_clean_repository_revision(root), "")
    manifest, _ = read_repository_json_snapshot(root, manifest_path, manifest_sha)
    _check_effective_profile(manifest["hybrid"], manifest)
    qdrant = manifest["qdrant"]
    parsed = urlsplit(qdrant["url"])
    if (qdrant.get("version") != "1.19.0" or parsed.scheme != "http"
            or parsed.hostname not in ("127.0.0.1", "localhost", "::1")
            or parsed.port != 6333 or parsed.path not in ("", "/")
            or parsed.username or parsed.password or parsed.query or parsed.fragment
            or type(qdrant.get("collection")) is not str or not qdrant["collection"]
            or qdrant["collection"] != qdrant["collection"].strip()):
        raise ValueError("G1 requires manifest Qdrant 1.19.0 on loopback:6333 and physical collection")
    if manifest["embedding"]["dense_dimension"] != 1024:
        raise ValueError("G1 dense dimension mismatch")
    dataset, _ = read_repository_snapshot(root, root / manifest["corpus"]["questions"])
    cases = _load_cases(dataset)
    _check_human_154_cases(cases)
    sources = manifest["corpus"]["documents"]
    if type(sources) is not list or len(sources) != 1 or type(sources[0]) is not str:
        raise ValueError("G1 corpus must have one tracked source")
    corpus, _ = read_repository_snapshot(root, root / sources[0])
    _evaluation_manifest(cases, corpus)  # all 154 cases bound to source bytes and URI revision
    documents = load_documents_payload(corpus)
    if len(documents) != 461 or len({doc.document_id for doc in documents}) != 461:
        raise ValueError("G1 corpus requires exactly 461 unique documents")
    protocol = manifest["protocol"]
    _, protocol_attestation = read_repository_snapshot(root, root / protocol["evaluation_protocol"])
    _check_protocol_freeze(protocol, protocol_attestation)
    specification, _ = read_repository_json_snapshot(root, root / SPEC)
    _validated_indexes(specification)
    return manifest, documents, specification


def index_documents(*, client: Any, audit_client: Any, collection: str,
                    documents: Sequence[Document], chunker: Callable[[Document], list[Chunk]],
                    embed_hybrid: Callable, vector_size: int,
                    specification: dict[str, Any]) -> IndexSnapshotReport:
    """Precompute canonical payload digest, then create, ingest and audit once."""
    if not documents or len({d.document_id for d in documents}) != len(documents):
        raise ValueError("empty or duplicate document identity")
    batches = [(doc, list(chunker(doc))) for doc in documents]
    if any(not chunks for _, chunks in batches):
        raise ValueError("empty document chunk set")
    # Reuse the repository's exact ACL/provenance/text checks before creating
    # anything. Its ingestion path repeats these checks at write time.
    for doc, batch in batches:
        snapshot = _snapshot_document(doc)
        for chunk in batch:
            _validate_chunk(snapshot, chunk)
    chunks = [chunk for _, batch in batches for chunk in batch]
    # Detect duplicate point IDs and establish the SHA from independent chunks,
    # not from Qdrant's own scroll result. Vectors are placeholders only.
    expected = verify_index_snapshot(chunks, [chunk_to_point(chunk, [1.0]) for chunk in chunks])
    # list_collections checks physical names; exists also catches a name alias.
    if collection in client.list_collections() or client.collection_exists(collection):
        raise ValueError("existing Qdrant collection/alias: refuse mutation and blind rerun")
    # The GPU encoder can return an empty sparse mapping on a later document.
    # Validate its exact output for every chunk BEFORE creating a collection;
    # then replay the same vectors rather than making a second, possibly
    # different, model call after Qdrant has been mutated.
    encoded_chunks: list[tuple[str, list[float], dict[str, float]]] = []
    for doc, batch in batches:
        for chunk in batch:
            encoded = embed_hybrid(chunk.text)
            if not isinstance(encoded, (tuple, list)) or len(encoded) != 2:
                raise ValueError("embed_hybrid must return a (dense, sparse) pair")
            dense, sparse = encoded
            if sparse is None:
                raise ValueError("embed_hybrid must return sparse weights")
            # Validate the exact vectors (empty sparse -> dense-only point), so a
            # malformed vector aborts BEFORE any collection is created.
            if sparse:
                chunk_to_point(chunk, dense, sparse_weights=sparse)
            else:
                chunk_to_point(chunk, dense)
            encoded_chunks.append((chunk.text, list(dense), dict(sparse)))
    next_encoded = 0

    def cached_embed_hybrid(text: str) -> tuple[list[float], dict[str, float]]:
        nonlocal next_encoded
        if next_encoded >= len(encoded_chunks) or text != encoded_chunks[next_encoded][0]:
            raise RuntimeError("G1 cached embedding order disagrees with the verified chunks")
        _, dense, sparse = encoded_chunks[next_encoded]
        next_encoded += 1
        return dense, sparse

    try:
        provision_collection(client, collection=collection, vector_size=vector_size,
                             specification=specification, sparse=True,
                             _require_index_completion=True, _require_absent=True)
        repository = QdrantChunkRepository(client, collection=collection,
                                           embed=lambda _: [], embed_hybrid=cached_embed_hybrid,
                                           vector_size=vector_size)
        for doc, batch in batches:
            outcome = repository.replace_document(doc, batch)
            if outcome.document_id != doc.document_id or outcome.chunk_count != len(batch):
                raise RuntimeError("incomplete document ingest")
        if next_encoded != len(encoded_chunks):
            raise RuntimeError("G1 indexer did not consume every verified embedding")
        observed = audit_qdrant_index(audit_client, collection, chunks,
                                      expected_manifest_sha256=expected.payload_sha256)
        if observed != expected:
            raise RuntimeError("index audit disagrees with canonical manifest")
    except Exception as exc:
        raise RuntimeError("G1 index outcome unconfirmed/partial: manual diagnosis required; no rollback, never blind rerun") from exc
    return observed


def main() -> None:
    require_python_312(sys.version_info[:2])
    manifest_sha = os.environ.get("RAG_G1_MANIFEST_SHA256", "")
    revision = os.environ.get("RAG_CODE_REVISION", "")
    manifest, documents, specification = preflight(ROOT, MANIFEST, manifest_sha, revision)
    # Refuse wrong hardware before downloading models (and before any Qdrant IO).
    import torch  # GPU probe is external-only
    from scripts.run_g1_campaign import _check_gpu_hardware
    if not torch.cuda.is_available():
        raise ValueError("G1 indexing requires CUDA")
    device = torch.cuda.get_device_properties(0)
    _check_gpu_hardware(manifest["hardware"], torch.cuda.get_device_name(0),
                        torch.cuda.device_count(), device.total_memory)
    # Same locked BGE-M3 encoder and reranker tokenizer/chunker as the worker.
    model_root = Path(os.environ.get("RAG_G1_MODEL_ROOT", Path.home() / ".cache/rag-hermes/g1-models"))
    components = _build_components(manifest, _new_model_run_root(model_root), index_only=True)
    qdrant = manifest["qdrant"]
    # Loopback Qdrant may use no API key; never print any key.
    key = os.environ.get("RAG_QDRANT_G1_AUDIT_API_KEY", "")
    client = QdrantRestClient(qdrant["url"], api_key=key)
    auditor = QdrantAuditClient(qdrant["url"], api_key=key)
    report = index_documents(client=client, audit_client=auditor,
        collection=qdrant["collection"], documents=documents,
        chunker=components["chunker"], embed_hybrid=components["embed_hybrid"],
        vector_size=manifest["embedding"]["dense_dimension"], specification=specification)
    print(json.dumps({"RAG_G1_INDEX_SNAPSHOT_SHA256": report.payload_sha256,
                      "point_count": report.point_count, "document_count": len(documents)}, indent=2))


if __name__ == "__main__":
    main()
