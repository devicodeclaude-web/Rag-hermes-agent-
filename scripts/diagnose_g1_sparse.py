#!/usr/bin/env python3
"""Diagnose the first G1 BGE-M3 empty sparse vector; never access Qdrant.

Run on the existing GPU pod from the repository root with its attested
RAG_G1_MANIFEST_SHA256 and RAG_CODE_REVISION environment variables.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Callable, Iterable, cast

from rag_hermes.acl import Chunk
from rag_hermes.ingestion import Document
from rag_hermes.qdrant_store import chunk_to_point
from scripts.index_g1_runpod import ROOT, MANIFEST, preflight
from scripts.run_g1_campaign import _build_components, _new_model_run_root


def select_probe_chunks(documents: list[Document], chunker: Callable,
                        *, document_index: int | None = None) -> list[Chunk]:
    """Isolate a corpus document by position, without processing the others."""
    if document_index is not None:
        if document_index < 0 or document_index >= len(documents):
            raise ValueError("document index outside corpus")
        return list(chunker(documents[document_index]))
    return [chunk for document in documents for chunk in chunker(document)]


def first_empty_sparse(chunks: Iterable[Chunk], embed_hybrid: Callable) -> tuple[int, Chunk] | None:
    """Stop at the first passage whose real encoder returns no sparse weights."""
    for index, chunk in enumerate(chunks):
        _, sparse = embed_hybrid(chunk.text)
        if not sparse:
            return index, chunk
    return None


_SAFE_SERIALIZER_REASONS = frozenset({
    "vector must be a nonempty list or tuple of numbers",
    "sparse weights must be a nonempty mapping",
    "sparse token id must be a canonical uint32 decimal string",
    "sparse token id is duplicated",
    "sparse weight must be a positive real number",
    "sparse weight is outside float32 range",
    "sparse weight must be finite and positive in float32",
    "sparse weights must contain at least one entry",
})


def repeat_sparse_probe(chunks: Iterable[Chunk], embed_hybrid: Callable, *,
                        repetitions: int, limit: int) -> tuple[int, int, Chunk, str] | None:
    """Replay early passages through the same serializer, without Qdrant writes."""
    if repetitions < 1 or limit < 1:
        raise ValueError("repetitions and limit must be positive")
    sample = list(chunks)[:limit]
    for repetition in range(1, repetitions + 1):
        for index, chunk in enumerate(sample):
            dense, sparse = embed_hybrid(chunk.text)
            if sparse is None:
                return repetition, index, chunk, "sparse_weights_none"
            try:
                chunk_to_point(chunk, dense, sparse_weights=sparse)
            except ValueError as exc:
                reason = str(exc)
                return (repetition, index, chunk,
                        reason if reason in _SAFE_SERIALIZER_REASONS else "unclassified_serializer_value_error")
    return None


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Read-only GPU sparse-vector diagnosis")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--document-index", type=int, default=None,
                        help="Zero-based corpus position; isolate one document (read-only)")
    args = parser.parse_args(argv)
    manifest, documents, _ = preflight(
        ROOT, MANIFEST, os.environ["RAG_G1_MANIFEST_SHA256"], os.environ["RAG_CODE_REVISION"]
    )
    model_root = Path(os.environ.get("RAG_G1_MODEL_ROOT", Path.home() / ".cache/rag-hermes/g1-models"))
    components = _build_components(manifest, _new_model_run_root(model_root), index_only=True)
    chunker = cast(Callable, components["chunker"])
    embed_hybrid = cast(Callable, components["embed_hybrid"])
    chunks = select_probe_chunks(documents, chunker, document_index=args.document_index)
    if args.repeat > 1:
        result = repeat_sparse_probe(chunks, embed_hybrid,
                                     repetitions=args.repeat, limit=args.limit)
        if result is None:
            print(json.dumps({"status": "no_sparse_failure_on_replay", "repetitions": args.repeat,
                              "sample_size": min(args.limit, len(chunks))}, sort_keys=True))
        else:
            repetition, index, chunk, failure_reason = result
            print(json.dumps({"status": "sparse_failure_on_replay", "repetition": repetition,
                              "chunk_index": index, "document_id": chunk.document_id,
                              "chunk_id": chunk.chunk_id, "text_length": len(chunk.text),
                              "failure_reason": failure_reason}, sort_keys=True))
        return
    result = first_empty_sparse(chunks, embed_hybrid)
    if result is None:
        print(json.dumps({"status": "no_empty_sparse", "chunk_count": len(chunks)}, sort_keys=True))
    else:
        index, chunk = result
        print(json.dumps({"status": "empty_sparse", "chunk_index": index,
                          "document_id": chunk.document_id, "chunk_id": chunk.chunk_id,
                          "text_length": len(chunk.text), "start_offset": chunk.start_offset,
                          "end_offset": chunk.end_offset}, sort_keys=True))


if __name__ == "__main__":
    main()
