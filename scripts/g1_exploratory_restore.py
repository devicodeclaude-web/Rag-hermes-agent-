"""One-shot exploratory Qdrant snapshot roundtrip, never historical G-R11.

No automatic retry, deletion, or rollback. The REAL snapshot is never used in CI.
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import fields
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import stat
import sys
from rag_hermes.acl import Chunk
from rag_hermes.index_integrity import verify_index_snapshot
from rag_hermes.qdrant_store import chunk_to_point
from scripts import g1_qdrant_restore as restore
from scripts import g1_qdrant_session as session
from scripts.g1_exploratory_cpu import qualify_observed
from scripts.g1_reconstruct_cpu import (check_code_revision, ORIGINAL_CODE_SHA,
                                         SOURCE_PATHS, MODEL_FILES)


def verify_historical_source_hashes(sources: object, repo: Path) -> dict[str, str]:
    """Recompute SHA-256 from the pinned original Git blobs, not report syntax."""
    if type(sources) is not dict or set(sources) != set(SOURCE_PATHS):
        raise ValueError("historical source inventory incomplete")
    for path in SOURCE_PATHS:
        try:
            raw = subprocess.run(["git", "-C", str(repo), "show",
                                  f"{ORIGINAL_CODE_SHA}:{path}"],
                                 capture_output=True, check=True).stdout
        except subprocess.CalledProcessError as exc:
            raise ValueError("historical source revision unavailable") from exc
        if sources[path] != hashlib.sha256(raw).hexdigest():
            raise ValueError(f"historical source hash mismatch: {path}")
        if _sha256_file(repo / path) != sources[path]:
            raise ValueError(f"current ingestion source diverges: {path}")
    return sources


def verify_model_file_hashes(model_files: object, model_dir: Path,
                             repo: Path) -> dict[str, str]:
    """Bind every reported model-file hash to bytes; check locked Git blobs."""
    from scripts.g1_reconstruct_cpu import LOCK_SHA
    if (type(model_files) is not dict or set(model_files) != set(MODEL_FILES)
            or not model_dir.is_absolute() or model_dir.is_symlink()):
        raise ValueError("local model file inventory incomplete")
    lock_path = repo / "manifests/locks/bge-reranker-v2-m3.lock.json"
    if _sha256_file(lock_path) != LOCK_SHA:
        raise ValueError("reranker lock changed")
    entries = {item["path"]: item for item in json.loads(lock_path.read_bytes())["files"]}
    for name in MODEL_FILES:
        path = model_dir / name
        if (not path.is_file() or path.is_symlink() or type(model_files[name]) is not str
                or not restore.DIGEST.fullmatch(model_files[name])):
            raise ValueError(f"model file missing/invalid: {name}")
        if _sha256_file(path) != model_files[name]:
            raise ValueError(f"model file hash mismatch: {name}")
        entry = entries.get(name)
        if entry is not None:
            if entry.get("sha256") is not None and model_files[name] != entry["sha256"]:
                raise ValueError(f"locked model file hash mismatch: {name}")
            if entry.get("sha256") is None and entry.get("git_oid"):
                data = path.read_bytes()
                blob = b"blob " + str(len(data)).encode("ascii") + b"\x00" + data
                if hashlib.sha1(blob).hexdigest() != entry["git_oid"]:
                    raise ValueError(f"locked model Git blob mismatch: {name}")
    return model_files


def require_private_input(path: Path, repo: Path) -> None:
    """A 0600 regular file under a 0700 owned directory outside the repo."""
    if (not path.is_absolute() or path.is_symlink() or path.resolve().is_relative_to(repo)
            or not path.parent.is_dir() or path.parent.is_symlink()):
        raise ValueError("private producer input path invalid")
    info = path.stat()
    parent = path.parent.stat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o077 or not stat.S_ISDIR(parent.st_mode)
            or parent.st_uid != os.getuid() or parent.st_mode & 0o077):
        raise ValueError("private producer input permissions/ownership invalid")


def collect_inventory(client, target: str, *, expected_count: int) -> dict:
    """Fetch every payload/vector and bound inconsistent pagination fail-closed."""
    if type(expected_count) is not int or expected_count < 1:
        raise ValueError("positive independent point count required")
    if getattr(client, "version", None) != "1.19.0":
        raise ValueError("Qdrant 1.19.0 required")
    count_before = client.count_exact(target)
    if type(count_before) is not int or count_before != expected_count:
        raise ValueError("initial exact count mismatch")
    points = []
    point_ids: set[str] = set()
    cursors: set[int | str] = set()
    offset = None
    while True:
        page, cursor = client.scroll_page(target, limit=100, offset=offset)
        if type(page) is not list or not page or len(page) > 100:
            raise ValueError("missing/oversized scroll page")
        for entry in page:
            if type(entry) is not dict or type(entry.get("id")) is not str:
                raise ValueError("malformed scroll identity")
            if entry["id"] in point_ids:
                raise ValueError("duplicate paginated point identity")
            point_ids.add(entry["id"])
        points.extend(page)
        if len(points) > expected_count:
            raise ValueError("scroll exceeds expected count")
        if cursor is None:
            break
        if type(cursor) not in (str, int) or cursor in cursors:
            raise ValueError("cyclic or malformed scroll cursor")
        cursors.add(cursor)
        offset = cursor
    if len(points) != expected_count:
        raise ValueError("incomplete terminal scroll")
    metadata = client.get_collection(target)
    vectors = []
    for first in range(0, len(points), 100):
        ids = [point["id"] for point in points[first:first + 100]]
        batch = client.read_vectors(target, ids)
        if type(batch) is not list or len(batch) != len(ids):
            raise ValueError("vector batch incomplete")
        if len({point.get("id") for point in batch if type(point) is dict}) != len(ids) or set(ids) != {point.get("id") for point in batch if type(point) is dict}:
            raise ValueError("vector batch IDs mismatch")
        vectors.extend(batch)
    count_after = client.count_exact(target)
    if type(count_after) is not int or count_after != expected_count:
        raise ValueError("final exact count mismatch")
    return {"points": points, "vectors": vectors, "metadata": metadata,
            "exact_count": count_after}


def exploratory_upload_and_verify(*, client, snapshot: Path, checksum: str,
                                  target: str, original: str, chunks: list[Chunk],
                                  derived_sha256: str, expected_count: int,
                                  expected_documents: int) -> dict:
    """One upload only; an uncertain result keeps its target/storage for diagnosis."""
    restore.check_file(snapshot, checksum)
    if (getattr(client, "version", None) != "1.19.0" or type(target) is not str
            or not restore.NAME.fullmatch(target) or target == original
            or type(original) is not str or not restore.NAME.fullmatch(original)):
        raise ValueError("pinned Qdrant and distinct physical collection required")
    if (type(chunks) is not list or type(expected_count) is not int
            or type(expected_documents) is not int or expected_count < 1
            or expected_documents < 1 or len(chunks) != expected_count
            or len({chunk.document_id for chunk in chunks}) != expected_documents
            or type(derived_sha256) is not str
            or not restore.DIGEST.fullmatch(derived_sha256)):
        raise ValueError("independent producer manifest incomplete")
    candidate = verify_index_snapshot(chunks,
        [chunk_to_point(c, [1.0]) for c in chunks]).payload_sha256
    if candidate != derived_sha256:
        raise ValueError("reconstructed digest differs before any upload")
    names = client.list_collections()
    if type(names) not in (list, tuple) or target in names or client.collection_exists(target):
        raise ValueError("physical collection or alias already exists")
    # Explicit snapshot priority is critical: Qdrant's default 'replica' can
    # return ok with an empty collection. Never call this twice on uncertainty.
    client.upload_snapshot(target, snapshot, checksum=checksum, priority="snapshot")
    observed = collect_inventory(client, target, expected_count=expected_count)
    result = qualify_observed(chunks=chunks, observed_points=observed["points"],
        vectors=observed["vectors"], metadata=observed["metadata"],
        exact_count=observed["exact_count"], expected_count=expected_count,
        expected_documents=expected_documents)
    if result["reconstructed_payload_sha256"] != derived_sha256:
        raise ValueError("observed reconstructed digest mismatch")
    return {**result, "snapshot_file_sha256": checksum, "qdrant_version": client.version,
            "point_count_by_document": dict(sorted(Counter(
                point["payload"]["document_id"] for point in observed["points"]).items())),
            "original_collection": original, "exploratory_target": target}


EXPLORATORY_PORTS = session.Ports(17333, 17334, 17335)


def run_session(workdir: Path, binary: Path, run, *, ports: session.Ports = EXPLORATORY_PORTS) -> dict:
    """New storage/ports only; stop exactly the owned process before any verdict."""
    repo = Path(__file__).resolve().parents[1]
    if (not workdir.is_absolute() or workdir.exists() or workdir.is_symlink()
            or workdir.resolve().is_relative_to(repo) or not workdir.parent.is_dir()
            or workdir.parent.stat().st_mode & 0o077
            or type(ports) is not session.Ports or ports != EXPLORATORY_PORTS):
        raise ValueError("fresh private workdir and fixed exploratory ports required")
    attempted = False
    failure = None
    result = None
    try:
        attempted = True
        session.start_server(workdir, "main", binary, ports=ports)
        identity = session.verify_server(workdir, "main", ports=ports)
        client = restore.LiveClient(ports.http)
        result = run(client)
        if type(result) is not dict or result.get("verdict") != "EXPLORATORY_ONLY":
            raise ValueError("exploratory result not confirmed")
        result = {**result, "session_identity": identity, "ports": list(ports),
                  "storage": str(workdir / "rag-g1-session/main/storage")}
    except Exception as exc:
        failure = exc
    finally:
        if attempted:
            try:
                session.stop_server(workdir, "main", ports=ports)
            except Exception as exc:
                failure = exc
    if failure is not None:
        raise failure
    return result


def main(argv: list[str] | None = None) -> dict:
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("snapshot", "archive", "workdir", "producer-chunks", "producer-provenance", "receipt"):
        parser.add_argument("--" + flag, required=True, type=Path)
    for flag in ("sha256", "target", "original", "producer-file-sha256", "derived-sha256", "code-sha"):
        parser.add_argument("--" + flag, required=True)
    parser.add_argument("--size", required=True, type=int)
    parser.add_argument("--tokenizer-dir", type=Path, help="required for non-synthetic E-1")
    parser.add_argument("--synthetic", action="store_true")
    parser.add_argument("--expected-count", type=int, default=7367)
    parser.add_argument("--expected-documents", type=int, default=461)
    args = parser.parse_args(argv)
    repo = Path(__file__).resolve().parents[1]
    check_code_revision(repo, args.code_sha)
    restore.check_file(args.snapshot, args.sha256)
    if args.snapshot.stat().st_size != args.size or args.size <= 0:
        raise ValueError("snapshot size differs from independently recorded size")
    if (not args.synthetic and (args.expected_count != 7367 or args.expected_documents != 461
            or args.size != 116102144
            or args.snapshot.name != "hermes_g1_rag_human_154_v2-5168452870501056-2026-12-29-18-25-37.snapshot"
            or args.sha256 != "2a5c9e9f8b0e5ac6cd3c08086b0a7d4bc716d8a00d33ba1cc192bebb9fe3e22c")):
        raise ValueError("G1 original file/shape differs from owner attestation")
    if (not args.producer_chunks.is_file() or args.producer_chunks.is_symlink()
            or type(args.producer_file_sha256) is not str
            or not restore.DIGEST.fullmatch(args.producer_file_sha256)):
        raise ValueError("private producer manifest missing or unpinned")
    require_private_input(args.producer_chunks, repo)
    manifest_bytes = args.producer_chunks.read_bytes()
    if hashlib.sha256(manifest_bytes).hexdigest() != args.producer_file_sha256:
        raise ValueError("private producer manifest SHA mismatch")
    raw_rows = json.loads(manifest_bytes)
    required_fields = {field.name for field in fields(Chunk)}
    if type(raw_rows) is not list or any(type(row) is not dict or set(row) != required_fields
            or type(row["allowed_groups"]) is not list or type(row["allowed_users"]) is not list
            for row in raw_rows):
        raise ValueError("producer chunks must contain complete typed rows")
    chunks = [Chunk(**{**row, "allowed_groups": tuple(row["allowed_groups"]),
                       "allowed_users": tuple(row["allowed_users"])}) for row in raw_rows]
    if (type(args.derived_sha256) is not str or not restore.DIGEST.fullmatch(args.derived_sha256)
            or len(chunks) != args.expected_count
            or len({chunk.document_id for chunk in chunks}) != args.expected_documents):
        raise ValueError("incomplete derived producer identity")
    derived = verify_index_snapshot(chunks,
        [chunk_to_point(c, [1.0]) for c in chunks]).payload_sha256
    if derived != args.derived_sha256:
        raise ValueError("derived digest differs from independent input")
    if (not args.producer_provenance.is_file() or args.producer_provenance.is_symlink()
            or args.producer_provenance.resolve().is_relative_to(repo)
            or args.producer_provenance.parent.stat().st_mode & 0o077):
        raise ValueError("private producer provenance report missing")
    require_private_input(args.producer_provenance, repo)
    provenance_bytes = args.producer_provenance.read_bytes()
    provenance_file_sha = hashlib.sha256(provenance_bytes).hexdigest()
    provenance = json.loads(provenance_bytes)
    common_provenance_fields = {"verdict", "code_sha", "historical_g_r11",
                                "g1_quality_verified", "vector_identity_verified",
                                "manifest_file_sha256", "reconstructed_payload_sha256",
                                "original_ingestion_code_sha", "input_sha256"}
    expected_provenance_fields = common_provenance_fields | (
        set() if args.synthetic else {"source_sha256", "model_file_sha256",
                                      "python", "tokenizers", "transformers",
                                      "documents", "points"})
    if type(provenance) is not dict or set(provenance) != expected_provenance_fields:
        raise ValueError("unexpected producer provenance fields")
    if (provenance.get("code_sha") != args.code_sha
            or provenance.get("manifest_file_sha256") != args.producer_file_sha256
            or provenance.get("reconstructed_payload_sha256") != derived
            or provenance.get("historical_g_r11") != "BLOCKED"
            or provenance.get("g1_quality_verified") is not False
            or provenance.get("vector_identity_verified") is not False
            or provenance.get("verdict") != ("DERIVED_SYNTHETIC_ONLY" if args.synthetic
                                             else "DERIVED_CANDIDATE_ONLY")):
        raise ValueError("derived producer provenance is incomplete or contradictory")
    if args.synthetic:
        if (provenance.get("original_ingestion_code_sha") != "SYNTHETIC"
                or type(provenance.get("input_sha256")) is not dict
                or provenance["input_sha256"] != {"synthetic_snapshot": args.sha256}):
            raise ValueError("synthetic provenance incomplete")
    else:
        from scripts.g1_reconstruct_cpu import (ORIGINAL_CODE_SHA, MANIFEST_SHA,
                                                 CORPUS_SHA, LOCK_SHA, SOURCE_PATHS)
        inputs = provenance.get("input_sha256")
        sources = provenance.get("source_sha256")
        model_files = provenance.get("model_file_sha256")
        if (provenance.get("historical_g_r11") != "BLOCKED"
                or provenance.get("original_ingestion_code_sha") != ORIGINAL_CODE_SHA
                or inputs != {"manifest": MANIFEST_SHA, "corpus": CORPUS_SHA,
                              "reranker_lock": LOCK_SHA}
                or type(sources) is not dict or set(sources) != set(SOURCE_PATHS)
                or type(model_files) is not dict
                or model_files.get("tokenizer.json") != "69564b696052886ed0ac63fa393e928384e0f8caada38c1f4864a9bfbf379c15"):
            raise ValueError("original producer inputs/code not attested by CPU replay")
        verify_historical_source_hashes(sources, repo)
        if args.tokenizer_dir is None:
            raise ValueError("local pinned tokenizer directory required for E-1")
        verify_model_file_hashes(model_files, args.tokenizer_dir, repo)
    if (args.target == args.original or not restore.NAME.fullmatch(args.target)
            or not restore.NAME.fullmatch(args.original)
            or not args.workdir.is_absolute() or args.workdir.exists()
            or args.workdir.is_symlink() or args.workdir.resolve().is_relative_to(repo)
            or not args.workdir.parent.is_dir() or args.workdir.parent.stat().st_mode & 0o077
            or not args.receipt.is_absolute() or args.receipt.exists()
            or args.receipt.is_symlink() or not args.receipt.parent.is_dir()
            or args.receipt.parent.stat().st_mode & 0o077
            or args.receipt.resolve().is_relative_to(repo)
            or args.producer_chunks.resolve().is_relative_to(repo)
            or args.snapshot.resolve().is_relative_to(repo)):
        raise ValueError("fresh isolated storage, private receipt and distinct names required")
    if not args.archive.is_file() or args.archive.is_symlink():
        raise ValueError("Qdrant archive missing or symlink")
    binary = restore.verify_archive(args.archive, repo / "qdrant/runtime.lock.json",
                                    "x86_64-unknown-linux-musl",
                                    args.workdir.parent / (args.workdir.name + "-binary"))
    observed = run_session(args.workdir, binary, lambda client: exploratory_upload_and_verify(
        client=client, snapshot=args.snapshot, checksum=args.sha256, target=args.target,
        original=args.original, chunks=chunks, derived_sha256=args.derived_sha256,
        expected_count=args.expected_count, expected_documents=args.expected_documents))
    require_private_input(args.producer_provenance, repo)
    require_private_input(args.producer_chunks, repo)
    if (_sha256_file(args.producer_provenance) != provenance_file_sha
            or _sha256_file(args.producer_chunks) != args.producer_file_sha256):
        raise ValueError("private producer inputs changed during isolated session")
    restore.check_file(args.snapshot, args.sha256)
    if (observed.get("verdict") != "EXPLORATORY_ONLY"
            or observed.get("historical_g_r11") != "BLOCKED"
            or observed.get("g1_quality_verified") is not False
            or observed.get("vector_identity_verified") is not False
            or observed.get("reconstructed_payload_sha256") != derived
            or observed.get("snapshot_file_sha256") != args.sha256
            or observed.get("qdrant_version") != "1.19.0"):
        raise ValueError("unconfirmed post-upload qualification; no receipt emitted")
    receipt = {**observed, "schema": "g1_exploratory_receipt.v1",
               "synthetic_only": args.synthetic, "code_sha": args.code_sha,
               "producer_manifest_file_sha256": args.producer_file_sha256,
               "producer_provenance_file_sha256": provenance_file_sha,
               "producer_provenance": provenance,
               "snapshot_file_sha256": args.sha256,
               "qdrant_archive_sha256": _sha256_file(args.archive),
               "qdrant_binary_sha256": _sha256_file(binary),
               "expected_points": args.expected_count,
               "expected_documents": args.expected_documents,
               "original_collection": args.original, "exploratory_target": args.target,
               "provenance_historical": "UNPROVEN",
               "generated_at_utc": datetime.now(timezone.utc).isoformat()}
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(args.receipt, flags, 0o600), "w", encoding="utf-8") as handle:
        json.dump(receipt, handle, sort_keys=True, indent=2)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    return receipt


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


if __name__ == "__main__":
    try:
        report = main()
    except Exception as exc:
        print(f"BLOCKED: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
    print(json.dumps({"verdict": report["verdict"], "historical_g_r11": "BLOCKED",
                      "g1_quality_verified": False}, sort_keys=True))
