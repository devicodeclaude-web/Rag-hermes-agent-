#!/usr/bin/env python3
"""Diagnose the first G1 BGE-M3 empty sparse vector; never access Qdrant.

Run on the existing GPU pod from the repository root with its attested
RAG_G1_MANIFEST_SHA256 and RAG_CODE_REVISION environment variables.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Callable, Iterable, cast

from rag_hermes.acl import Chunk
from scripts.index_g1_runpod import ROOT, MANIFEST, preflight
from scripts.run_g1_campaign import _build_components, _new_model_run_root


def first_empty_sparse(chunks: Iterable[Chunk], embed_hybrid: Callable) -> tuple[int, Chunk] | None:
    """Stop at the first passage whose real encoder returns no sparse weights."""
    for index, chunk in enumerate(chunks):
        _, sparse = embed_hybrid(chunk.text)
        if not sparse:
            return index, chunk
    return None


def main() -> None:
    manifest, documents, _ = preflight(
        ROOT, MANIFEST, os.environ["RAG_G1_MANIFEST_SHA256"], os.environ["RAG_CODE_REVISION"]
    )
    model_root = Path(os.environ.get("RAG_G1_MODEL_ROOT", Path.home() / ".cache/rag-hermes/g1-models"))
    components = _build_components(manifest, _new_model_run_root(model_root), index_only=True)
    chunker = cast(Callable, components["chunker"])
    embed_hybrid = cast(Callable, components["embed_hybrid"])
    chunks = [chunk for document in documents for chunk in chunker(document)]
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
