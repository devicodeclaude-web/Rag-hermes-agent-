"""CPU replay of the locked producer chunking only; never an index receipt."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict
import argparse
import hashlib
import importlib.metadata as metadata
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

from rag_hermes.ingestion import Document, chunk_document_tokens
from rag_hermes.dataset import load_documents_payload
from rag_hermes.token_chunking_profile import LockedTokenChunker, _TokenizerAdapter
from rag_hermes.index_integrity import verify_index_snapshot
from rag_hermes.qdrant_store import chunk_to_point


def replay_chunks(documents: Sequence[Document], tokenizer_a: Any, tokenizer_b: Any,
                  *, max_tokens: int, overlap: int, tokenizer_name: str,
                  revision: str) -> tuple[list, str]:
    """Compare two tokenizer paths and derive a payload-only candidate digest."""
    def run(tokenizer: Any) -> list:
        return [chunk for document in documents for chunk in chunk_document_tokens(
            document, tokenizer, max_passage_tokens=max_tokens,
            overlap_tokens=overlap, tokenizer_name=tokenizer_name,
            tokenizer_revision=revision)]
    chunks_a = run(tokenizer_a)
    chunks_b = run(tokenizer_b)
    if chunks_a != chunks_b:
        raise ValueError("tokenizer replay diverges")
    report = verify_index_snapshot(chunks_a, [chunk_to_point(c, [1.0]) for c in chunks_a])
    return chunks_a, report.payload_sha256


def check_code_revision(root: Path, expected_sha: str) -> str:
    """Require exact tracked code and a clean tree, not a mutable branch name."""
    if re.fullmatch(r"[0-9a-f]{40}", expected_sha) is None:
        raise ValueError("code SHA must be complete lowercase hex")
    try:
        actual = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"],
                                check=True, capture_output=True, text=True).stdout.strip()
        if actual != expected_sha:
            raise ValueError("code SHA differs from expected revision")
        dirty = subprocess.run(["git", "-C", str(root), "status", "--porcelain", "--untracked-files=normal"],
                               check=True, capture_output=True, text=True).stdout.strip()
        if dirty:
            raise ValueError("code worktree is dirty")
        return actual
    except subprocess.CalledProcessError as exc:
        raise ValueError("code revision cannot be verified") from exc


def write_private_manifest(chunks: list, destination: Path, *, repo_root: Path) -> None:
    """Never write sensitive chunk texts into Git or replace an existing file."""
    path = destination.resolve()
    root = repo_root.resolve()
    if path.is_relative_to(root) or not destination.is_absolute() or not destination.parent.is_dir():
        raise ValueError("manifest destination must be an existing private directory outside the repo")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(destination, flags, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as output:
        json.dump([asdict(c) for c in chunks], output, ensure_ascii=False,
                  sort_keys=True, separators=(",", ":"))
        output.write("\n")
        output.flush()
        os.fsync(output.fileno())


ORIGINAL_CODE_SHA = "880be24cb7285e4a4c9c244c7d8783a711d22d9e"
MANIFEST_SHA = "68df1a8b766134182d6901d4ce949ebc8d4990829533ba2c59fb8f7cedc07f29"
CORPUS_SHA = "af0631abbffaab14b180abc4531497665a6104d6685328d6abbe53a565c53866"
LOCK_SHA = "3b2736e22ebfe9fe173903e1b436561c85ef68e6b9a13eb913ddbd41edc584d6"
SOURCE_PATHS = ("scripts/index_g1_runpod.py", "scripts/run_g1_campaign.py",
                "rag_hermes/ingestion.py", "rag_hermes/index_integrity.py",
                "rag_hermes/qdrant_store.py", "rag_hermes/acl.py", "rag_hermes/dataset.py")
MODEL_FILES = ("tokenizer.json", "tokenizer_config.json", "config.json",
               "special_tokens_map.json", "sentencepiece.bpe.model")


def _hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def validate_document_count(documents: Sequence[Document]) -> None:
    if len(documents) != 461 or len({doc.document_id for doc in documents}) != 461:
        raise ValueError("requires exactly 461 unique documents")


def main(argv: list[str] | None = None) -> dict:
    """Produce a private DERIVED manifest, not an original producer receipt."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--tokenizer-dir", required=True, type=Path)
    parser.add_argument("--code-sha", required=True)
    parser.add_argument("--manifest-out", required=True, type=Path)
    args = parser.parse_args(argv)
    root = args.root.resolve()
    code_sha = check_code_revision(root, args.code_sha)
    output = args.manifest_out
    if (not output.is_absolute() or output.resolve().is_relative_to(root)
            or not output.parent.is_dir() or output.exists() or output.is_symlink()
            or output.parent.stat().st_mode & 0o077):
        raise ValueError("private output requires a new file under a 0700 directory outside repository")
    paths = {"manifest": root / "manifests/gpu/g1-human-154.json",
             "corpus": root / "data/generated/hermes_public_documents-human-154.jsonl",
             "reranker_lock": root / "manifests/locks/bge-reranker-v2-m3.lock.json"}
    source_hashes = {}
    for path in SOURCE_PATHS:
        raw = subprocess.run(["git", "-C", str(root), "show", f"{ORIGINAL_CODE_SHA}:{path}"],
                             capture_output=True, check=True).stdout
        original_sha = hashlib.sha256(raw).hexdigest()
        if _hash(root / path) != original_sha:
            raise ValueError(f"ingestion source diverges from original commit: {path}")
        source_hashes[path] = original_sha
    if (_hash(paths["manifest"]) != MANIFEST_SHA or _hash(paths["corpus"]) != CORPUS_SHA
            or _hash(paths["reranker_lock"]) != LOCK_SHA):
        raise ValueError("pinned corpus/manifest/tokenizer lock mismatch")
    if metadata.version("tokenizers") != "0.22.2" or metadata.version("transformers") != "4.57.6":
        raise ValueError("locked CPU tokenizer package versions required")
    from transformers import AutoTokenizer
    from tokenizers import Tokenizer
    model_paths = {name: args.tokenizer_dir / name for name in MODEL_FILES}
    if not all(path.is_file() and not path.is_symlink() for path in model_paths.values()):
        raise ValueError("local tokenizer files incomplete or linked")
    model_hashes = {name: _hash(path) for name, path in model_paths.items()}
    lock = json.loads(paths["reranker_lock"].read_text())
    expected_tok_sha = next(item["sha256"] for item in lock["files"] if item["path"] == "tokenizer.json")
    if model_hashes["tokenizer.json"] != expected_tok_sha:
        raise ValueError("tokenizer bytes differ from original lock")
    profile = LockedTokenChunker(lock_path=paths["reranker_lock"],
                                 tokenizer_path=model_paths["tokenizer.json"],
                                 max_passage_tokens=384, overlap_tokens=64)
    if profile.verified_profile_snapshot is None:
        raise ValueError("tokenizer profile not verified")
    hf = AutoTokenizer.from_pretrained(str(args.tokenizer_dir), local_files_only=True,
                                       use_fast=True, trust_remote_code=False)
    if not hf.is_fast:
        raise ValueError("fast tokenizer required")
    raw_adapter = _TokenizerAdapter(Tokenizer.from_str(
        model_paths["tokenizer.json"].read_text(encoding="utf-8")))
    documents = load_documents_payload(paths["corpus"].read_bytes())
    validate_document_count(documents)
    chunks, digest = replay_chunks(documents, hf, raw_adapter, max_tokens=384,
                                   overlap=64, tokenizer_name=profile.name,
                                   revision=profile.revision)
    if (len(chunks) != 7367 or len({chunk.chunk_id for chunk in chunks}) != 7367
            or len({chunk.document_id for chunk in chunks}) != 461):
        raise ValueError("chunk count or unique IDs diverge")
    write_private_manifest(chunks, output, repo_root=root)
    report = {"verdict": "DERIVED_CANDIDATE_ONLY", "historical_g_r11": "BLOCKED",
              "code_sha": code_sha, "original_ingestion_code_sha": ORIGINAL_CODE_SHA,
              "input_sha256": {name: _hash(path) for name, path in paths.items()},
              "source_sha256": source_hashes, "model_file_sha256": model_hashes,
              "python": sys.version.split()[0], "tokenizers": metadata.version("tokenizers"),
              "transformers": metadata.version("transformers"),
              "documents": len(documents), "points": len(chunks),
              "manifest_file_sha256": _hash(output),
              "reconstructed_payload_sha256": digest,
              "vector_identity_verified": False, "g1_quality_verified": False}
    return report


if __name__ == "__main__":
    try:
        print(json.dumps(main(), ensure_ascii=False, sort_keys=True, indent=2))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"BLOCKED: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1) from None
