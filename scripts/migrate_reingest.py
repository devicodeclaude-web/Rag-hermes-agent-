#!/usr/bin/env python3
"""Opt-in offline reingestion CLI; not wired to any service or endpoint.

Drives :func:`rag_hermes.reingest_migration.migrate_documents` over a batch of
operator-trusted documents into a freshly provisioned generation. It owns only
I/O and secret handling: trusted documents and the generation receipt are read
from private files (``O_NOFOLLOW``, owner-only, bounded), the admin API key and
the approved receipt SHA-256 come from the ENVIRONMENT (never argv, never
logged), and the printed summary is log-safe (counts and opaque intent
pointers, never document text, URIs, the key or the SHA).

Trust obligations stay with the operator: the documents file IS the trusted
corpus (its authenticity is not established here, and it must be independent of
the index — never rebuilt from Qdrant), and the receipt + its approved SHA must
come from custody outside this host. The production stack builder wires the
pinned embedder/tokenizer and runs where the model is available; it is injected
in tests so the CLI logic is exercised without a GPU.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import stat
import sys
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from rag_hermes.ingestion import Document
from rag_hermes.reingest_migration import migrate_documents

_RECEIPT_MAX_BYTES = 4096
_DOCUMENTS_MAX_BYTES = 64 * 1024 * 1024

# Exact Document field schema the trusted corpus file must provide. `state` is
# intentionally excluded: a reingested original is always active.
_STR_FIELDS = ("document_id", "content", "tenant_id", "visibility",
               "owner_id", "source_uri")
_INT_FIELDS = ("classification", "doc_version", "acl_version")
_LIST_FIELDS = ("allowed_groups", "allowed_users")
_DOCUMENT_KEYS = frozenset(_STR_FIELDS + _INT_FIELDS + _LIST_FIELDS)


def _read_private_file(path: Path, *, max_bytes: int) -> bytes:
    """Read an owner-only regular file with no symlink in the final component.

    Each parent from ``/`` is opened ``O_PATH|O_NOFOLLOW`` and trust-checked
    (owner root/euid, not other-writable unless sticky); the file itself is
    opened through that directory FD with ``O_NOFOLLOW`` and must be a regular
    file owned by the current user with no group/other permission bits.
    """
    path = Path(path)
    if (not path.is_absolute() or not path.name or len(path.name) > 255
            or any(ord(c) < 32 or 127 <= ord(c) <= 159 for c in str(path))):
        raise ValueError("absolute path with a safe filename required")
    parts = path.parent.parts[1:]
    if not parts or any(part in ("", ".", "..") for part in parts):
        raise ValueError("private parent directory required")
    dir_fd = os.open("/", os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        for index, part in enumerate(parts):
            child = os.open(part, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                            dir_fd=dir_fd)
            try:
                info = os.fstat(child)
                mode = stat.S_IMODE(info.st_mode)
                trusted = (info.st_uid in (0, os.geteuid())
                           and (not mode & 0o022
                                or (mode & stat.S_ISVTX and info.st_uid in (0, os.geteuid()))))
                if not trusted:
                    raise ValueError("an ancestor directory is not trusted")
            except BaseException:
                os.close(child)
                raise
            os.close(dir_fd)
            dir_fd = child
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=dir_fd)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                    or stat.S_IMODE(info.st_mode) & 0o077):
                raise ValueError("file must be a private regular file owned by you")
            data = os.read(fd, max_bytes + 1)
            if len(data) > max_bytes:
                raise ValueError("file exceeds the allowed size")
            return data
        finally:
            os.close(fd)
    except OSError:
        raise ValueError("private input file is unavailable") from None
    finally:
        os.close(dir_fd)


def load_trusted_documents(path: str | Path) -> list[Document]:
    """Parse operator-trusted documents from a private JSONL file, type-exact."""
    raw = _read_private_file(Path(path), max_bytes=_DOCUMENTS_MAX_BYTES)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError("documents file must be UTF-8") from None
    documents: list[Document] = []
    seen: set[str] = set()
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError:
            raise ValueError("documents file has a malformed JSON line") from None
        if type(record) is not dict or set(record) != _DOCUMENT_KEYS:
            raise ValueError("each document line needs the exact field set")
        for field in _STR_FIELDS:
            if type(record[field]) is not str:
                raise ValueError(f"document field {field!r} must be a string")
        for field in _INT_FIELDS:
            # bool is a subclass of int; reject it explicitly.
            if type(record[field]) is not int:
                raise ValueError(f"document field {field!r} must be an integer")
        groups_users = {}
        for field in _LIST_FIELDS:
            value = record[field]
            if type(value) is not list or any(type(item) is not str for item in value):
                raise ValueError(f"document field {field!r} must be a list of strings")
            groups_users[field] = tuple(value)
        if record["document_id"] in seen:
            raise ValueError("duplicate document_id in trusted documents file")
        seen.add(record["document_id"])
        documents.append(Document(
            document_id=record["document_id"], content=record["content"],
            tenant_id=record["tenant_id"], visibility=record["visibility"],
            owner_id=record["owner_id"], allowed_groups=groups_users["allowed_groups"],
            allowed_users=groups_users["allowed_users"],
            classification=record["classification"], doc_version=record["doc_version"],
            source_uri=record["source_uri"], acl_version=record["acl_version"],
        ))
    if not documents:
        raise ValueError("trusted documents file is empty")
    return documents


def build_production_coordinator(
    *, url: str, collection: str, admin_api_key: str, lock_dir: str,
    store_dir: str, tokenizer_lock: str, tokenizer_file: str,
    max_passage_tokens: int, overlap_tokens: int,
) -> Any:
    """Assemble the pinned embedder/tokenizer stack (operator-side, GPU host).

    Thin glue over already-tested components. The dense embedder loads the
    pinned BGE-M3 checkpoint lazily on first use; the chunker verifies the
    tokenizer bytes against the approved digest. Not exercised on a GPU-less
    host — tests inject a substitute builder.
    """
    from rag_hermes.canonical_registry import CanonicalDocumentRegistry
    from rag_hermes.embedding import LockedBgeM3Embedder
    from rag_hermes.original_ingestion import OriginalIngestionCoordinator
    from rag_hermes.qdrant_repository import QdrantChunkRepository
    from rag_hermes.qdrant_rest import QdrantRestClient
    from rag_hermes.token_chunking_profile import LockedTokenChunker

    client = QdrantRestClient(url, timeout=120, api_key=admin_api_key)
    embedder = LockedBgeM3Embedder(lock_path=tokenizer_lock)
    repository = QdrantChunkRepository(
        client, collection=collection, embed=embedder, lock_dir=lock_dir)
    registry = CanonicalDocumentRegistry(Path(store_dir))
    chunker = LockedTokenChunker(
        lock_path=tokenizer_lock, tokenizer_path=tokenizer_file,
        max_passage_tokens=max_passage_tokens, overlap_tokens=overlap_tokens)
    return OriginalIngestionCoordinator(registry, repository, chunker=chunker)


def main(
    argv: list[str] | None = None, *,
    build_coordinator: Callable[..., Any] = build_production_coordinator,
) -> int:
    parser = argparse.ArgumentParser(
        description="Réingestion opt-in hors-ligne vers une génération neuve (jamais une activation)",
        epilog="Secrets lus de l'environnement, jamais d'un argument : "
               "RAG_QDRANT_OPERATOR_RECEIPT_SHA256 (SHA-256 approuvé, requis) et "
               "RAG_QDRANT_ADMIN_API_KEY (clé admin Qdrant ; vide = Qdrant NON "
               "authentifié / local uniquement — un cluster authentifié échouera "
               "fermé à l'écriture).")
    parser.add_argument("--url", required=True)
    parser.add_argument("--collection", required=True)
    parser.add_argument("--generation-uuid", required=True)
    parser.add_argument("--documents", required=True,
                        help="fichier JSONL privé de documents de confiance, indépendant de l'index")
    parser.add_argument("--receipt-file", required=True,
                        help="fichier privé du reçu de génération (octets exacts)")
    parser.add_argument("--lock-dir", required=True, help="répertoire des verrous documentaires")
    parser.add_argument("--store-dir", required=True, help="répertoire du registre canonique")
    parser.add_argument("--tokenizer-lock", required=True)
    parser.add_argument("--tokenizer-file", required=True)
    parser.add_argument("--max-passage-tokens", type=int, default=384)
    parser.add_argument("--overlap-tokens", type=int, default=64)
    args = parser.parse_args(argv)

    try:
        # Secrets come from the environment, never argv (process list) or logs.
        admin_api_key = os.environ.get("RAG_QDRANT_ADMIN_API_KEY", "")
        approved_sha256 = os.environ.get("RAG_QDRANT_OPERATOR_RECEIPT_SHA256", "")
        if not approved_sha256:
            raise ValueError("RAG_QDRANT_OPERATOR_RECEIPT_SHA256 must be set")

        documents = load_trusted_documents(args.documents)
        receipt_bytes = _read_private_file(Path(args.receipt_file), max_bytes=_RECEIPT_MAX_BYTES)
        generation = {
            "qdrant_origin": args.url, "collection": args.collection,
            "generation_uuid": args.generation_uuid,
            "operator_receipt_sha256": approved_sha256,
        }
        coordinator = build_coordinator(
            url=args.url, collection=args.collection, admin_api_key=admin_api_key,
            lock_dir=args.lock_dir, store_dir=args.store_dir,
            tokenizer_lock=args.tokenizer_lock, tokenizer_file=args.tokenizer_file,
            max_passage_tokens=args.max_passage_tokens, overlap_tokens=args.overlap_tokens,
        )
        results = migrate_documents(
            coordinator, documents, generation=generation,
            receipt_bytes=receipt_bytes, approved_sha256=approved_sha256,
        )
    except Exception:
        # Never surface a credential, remote body, receipt bytes or document
        # text through an error message or traceback.
        print("Migration incertaine ou refusée : inspecter l'état canonique et "
              "Qdrant ; ne pas relancer aveuglement.", file=sys.stderr)
        return 2

    print(json.dumps({
        "status": "reingested_into_fresh_generation",
        "collection": args.collection,
        "migrated": len(results),
        "intents": [
            {"intent_record_index": r.intent_record_index,
             "intent_line_sha256": r.intent_line_sha256}
            for r in results
        ],
        "next": "reconcile all ids/ACL on the new index and obtain operator "
                "sign-off before any cutover",
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
