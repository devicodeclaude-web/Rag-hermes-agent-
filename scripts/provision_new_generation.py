#!/usr/bin/env python3
"""Opt-in NEW Qdrant collection and local candidate export (NOT approval).

Never use this to bless an existing collection. The operator must separately
archive the exact file bytes and approve their digest in independent custody
OUTSIDE this host at provision time. A failure may leave a created collection:
do not reconstruct a candidate from its current metadata or retry blindly.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import stat
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from rag_hermes.qdrant_provision import provision_new_generation_collection
from rag_hermes.qdrant_rest import QdrantRestClient


def _open_candidate_parent(output_path: Path) -> int:
    """Reject a public/repository destination BEFORE any Qdrant operation."""
    if (not output_path.is_absolute() or not output_path.name
            or len(output_path.name) > 128
            or any(ord(c) < 32 or 127 <= ord(c) <= 159 for c in str(output_path))):
        raise ValueError("absolute candidate path with a safe filename required")
    if output_path.resolve(strict=False).is_relative_to(ROOT):
        raise ValueError("candidate must not be stored in the repository")
    parts = output_path.parent.parts[1:]
    if not parts or any(part in ("", ".", "..") for part in parts):
        raise ValueError("private candidate subdirectory required")
    fd = os.open("/", os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        for index, part in enumerate(parts):
            flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
            flags |= os.O_RDONLY if index == len(parts) - 1 else os.O_PATH
            child = os.open(part, flags, dir_fd=fd)
            try:
                info = os.fstat(child)
                mode = stat.S_IMODE(info.st_mode)
                if index == len(parts) - 1:
                    trusted = info.st_uid == os.geteuid() and not mode & 0o077
                else:
                    trusted = (
                        info.st_uid in (0, os.geteuid())
                        and (not mode & 0o022 or
                             (mode & stat.S_ISVTX and info.st_uid in (0, os.geteuid())))
                    )
                if not trusted:
                    raise ValueError("candidate directory or ancestor is not trusted")
            except BaseException:
                os.close(child)
                raise
            os.close(fd)
            fd = child
        try:
            os.stat(output_path.name, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            return fd
        raise ValueError("candidate output already exists; never overwrite it")
    except BaseException as exc:
        os.close(fd)
        if isinstance(exc, OSError):
            raise ValueError("preexisting private candidate directory required") from None
        raise


def export_new_generation_candidate(
    client: Any, *, collection: str, vector_size: int,
    specification: dict[str, Any], output_path: str | Path,
    sparse: bool = False,
) -> str:
    """Return SHA-256 of EXACT local bytes; never assert independent custody."""
    destination = Path(output_path)
    dir_fd = _open_candidate_parent(destination)
    try:
        candidate = provision_new_generation_collection(
            client, collection=collection, vector_size=vector_size,
            specification=specification, sparse=sparse,
        )
        # All writes are anchored to the prevalidated directory FD. O_EXCL
        # refuses a symlink/file planted while Qdrant was provisioning.
        try:
            fd = os.open(
                destination.name,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
                0o600, dir_fd=dir_fd,
            )
        except OSError:
            raise RuntimeError("collection may exist; candidate output unavailable; inspect before retry") from None
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                    or stat.S_IMODE(info.st_mode) & 0o077):
                raise RuntimeError("candidate output is not a private regular file")
            data = candidate.receipt_bytes
            with os.fdopen(fd, "wb", closefd=False) as handle:
                handle.write(data)
                handle.flush()
                os.fsync(fd)
            os.fsync(dir_fd)
        except Exception:
            # It may already contain the exact bytes. Do not delete, overwrite
            # or claim approval; investigate the output and collection state.
            raise RuntimeError("candidate export uncertain; inspect before retry") from None
        finally:
            os.close(fd)
        return candidate.receipt_sha256
    finally:
        os.close(dir_fd)


def _read_spec(path: str) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Nouvelle collection Qdrant : candidat de reçu, jamais approbation")
    parser.add_argument("--url", required=True)
    parser.add_argument("--collection", required=True)
    parser.add_argument("--vector-size", type=int, required=True)
    parser.add_argument("--index-spec", default="qdrant/payload-indexes.json")
    parser.add_argument("--candidate-output", required=True, help="fichier neuf hors dépôt dans un répertoire privé existant")
    parser.add_argument("--sparse", action="store_true")
    args = parser.parse_args(argv)
    spec = _read_spec(args.index_spec)
    client = QdrantRestClient(
        args.url, timeout=120, api_key=os.environ.get("RAG_QDRANT_ADMIN_API_KEY", ""),
    )
    digest = export_new_generation_candidate(
        client, collection=args.collection, vector_size=args.vector_size,
        specification=spec, output_path=args.candidate_output, sparse=args.sparse,
    )
    print(json.dumps({
        "status": "candidate_only_not_approved",
        "collection": args.collection,
        "candidate_output": args.candidate_output,
        "candidate_sha256": digest,
        "next": "archive exact bytes and approve digest outside this host before ingestion",
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        # Never print a credential, remote error body or apparent receipt.
        print("Provisionnement/export incertain : inspecter la collection et le fichier ; ne pas relancer aveuglement.", file=sys.stderr)
        raise SystemExit(2) from None