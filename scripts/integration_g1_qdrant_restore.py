#!/usr/bin/env python3
"""Real x86_64 Qdrant 1.19.0 CPU synthetic snapshot roundtrip (no user data)."""
from __future__ import annotations

import argparse
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from urllib.request import build_opener, ProxyHandler

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from rag_hermes.acl import AuthorizationContext, Chunk
from rag_hermes.index_integrity import verify_index_snapshot
from rag_hermes.qdrant_provision import provision_collection
from rag_hermes.qdrant_rest import _NoRedirectHandler
from rag_hermes.qdrant_store import chunk_to_point
from scripts import g1_qdrant_restore as restore
from scripts import g1_exploratory_restore as exploratory
from scripts import g1_qdrant_session as session

SOURCE = session.Ports(27333, 27334, 27335)
DEST = session.Ports(27343, 27344, 27345)


def require_failure(fn, gate):
    try:
        fn()
    except restore.RestoreBlocked as exc:
        if gate not in str(exc):
            raise AssertionError(f"incorrect gate {exc}; expected {gate}") from exc
        print(f"EXPECTED {gate}: {exc}", flush=True)
    else:
        raise AssertionError(f"missing {gate} refusal")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--qdrant-binary", type=Path, required=True)
    p.add_argument("--archive", type=Path, required=True)
    p.add_argument("--keep-workdir", action="store_true")
    args = p.parse_args()
    if not session._proc_net_tcp_readable():
        raise RuntimeError("BLOCKED: /proc/net/tcp inaccessible; no real integration PASS")
    base = Path(tempfile.mkdtemp(prefix="g1-synthetic-restore-", dir=os.environ.get("RUNNER_TEMP") or None))
    os.chmod(base, 0o700)
    source_dir = base / "source"
    dest_dir = base / "dest"
    started = []
    result = None
    verified = False
    from unittest.mock import patch
    try:
        binary = restore.verify_archive(args.archive, ROOT / "qdrant/runtime.lock.json",
                                        "x86_64-unknown-linux-musl", base / "binary")
        if binary.read_bytes() != args.qdrant_binary.read_bytes():
            raise AssertionError("binary differs from CI archive")
        with patch.dict(session.PORTS, {"main": SOURCE}):
            started.append((source_dir, SOURCE))
            session.start_server(source_dir, "main", binary)
        src = restore.LiveClient(SOURCE.http)
        collection = "synthetic_source"
        spec = json.loads((ROOT / "qdrant/payload-indexes.json").read_text())
        provision_collection(src, collection=collection, vector_size=1024,
                             specification=spec, sparse=True, _require_absent=True,
                             _require_index_completion=True)
        chunks = [Chunk(f"chunk-{i}", f"synthetic-doc-{i // 2}", f"text-{i}",
                        "synthetic-tenant", "private", (), (), "owner", 0, 1,
                        "a" * 64) for i in range(4)]
        vector = [1.0] + [0.0] * 1023
        points = [chunk_to_point(c, vector, sparse_weights={"42": 1.0} if i else None)
                  for i, c in enumerate(chunks)]
        response = src.upsert(collection, points)
        if response.get("status") != "ok":
            raise AssertionError("source upsert unconfirmed")
        source_digest = verify_index_snapshot(chunks, points).payload_sha256
        created = src._request("POST", f"/collections/{collection}/snapshots?wait=true", {})
        snapshot_name = created["result"]["name"]
        if created.get("status") != "ok" or not snapshot_name.endswith(".snapshot"):
            raise AssertionError("snapshot creation unconfirmed")
        snapshot = base / "synthetic.snapshot"
        opener = build_opener(ProxyHandler({}), _NoRedirectHandler())
        with opener.open(f"http://127.0.0.1:{SOURCE.http}/collections/{collection}/snapshots/{snapshot_name}", timeout=60) as response, snapshot.open("xb") as output:
            shutil.copyfileobj(response, output, length=1024 * 1024)
        sha = hashlib.sha256(snapshot.read_bytes()).hexdigest()
        print(f"synthetic native snapshot created: {snapshot.stat().st_size} bytes, sha256={sha}", flush=True)
        with patch.dict(session.PORTS, {"main": DEST}):
            started.append((dest_dir, DEST))
            session.start_server(dest_dir, "main", binary)
            session.verify_server(dest_dir, "main")
        client = restore.LiveClient(DEST.http)
        options = dict(client=client, snapshot=snapshot, checksum=sha,
                       target="synthetic_restored", original=collection,
                       chunks=chunks, expected_digest=source_digest, expected_count=4,
                       expected_documents=2, probe={"dense": vector,
                                                    "sparse": {"indices": [42], "values": [1.0]}},
                       context=AuthorizationContext("synthetic-tenant", "owner", (), 0),
                       forged=AuthorizationContext("other-tenant", "attacker", (), 0))
        require_failure(lambda: restore.restore_snapshot(**(options | {"checksum": "0" * 64})), "G-R1")
        require_failure(lambda: restore.restore_snapshot(**(options | {"priority": "replica"})), "G-R5")
        # Physical collection and alias are refused before any snapshot upload.
        client.create_collection("synthetic_existing", vector_size=1024)
        require_failure(lambda: restore.restore_snapshot(**(options | {"target": "synthetic_existing"})), "G-R4")
        alias = client._request("POST", "/collections/aliases", {"actions": [
            {"create_alias": {"collection_name": "synthetic_existing", "alias_name": "synthetic_alias"}}]})
        if alias.get("status") != "ok":
            raise AssertionError("alias creation unconfirmed")
        require_failure(lambda: restore.restore_snapshot(**(options | {"target": "synthetic_alias"})), "G-R4")
        truncated = base / "truncated.snapshot"
        truncated.write_bytes(snapshot.read_bytes()[:128])
        require_failure(lambda: restore.restore_snapshot(**(options | {
            "target": "synthetic_truncated", "snapshot": truncated,
            "checksum": hashlib.sha256(truncated.read_bytes()).hexdigest()})), "G-R5")
        result = restore.restore_snapshot(**options)
        if result["verdict"] != "PASS" or result["dense_only"] != 1 or len(result["gates"]) != 12:
            raise AssertionError(f"restored report incomplete: {result}")
        # Distinguish inter-tenant isolation (above) from private ownership
        # within the SAME tenant; tenant-only filters must not satisfy this.
        intruder = AuthorizationContext("synthetic-tenant", "intruder", (), 0)
        denied = restore.build_qdrant_filter(intruder)
        for route in ("dense", "sparse", "hybrid"):
            query = options["probe"] if route == "hybrid" else options["probe"][route]
            if client.query_route(options["target"], route, query, denied):
                raise AssertionError(f"same-tenant private ACL leaked on {route}")
        print("SAME-TENANT PRIVATE ACL : REFUSED on dense/sparse/hybrid", flush=True)
        # Third isolated server: exercise the exact E-1 one-shot CLI against the
        # native synthetic snapshot while source/destination remain alive.
        producer_file = base / "synthetic-producer-chunks.json"
        producer_file.write_text(json.dumps([asdict(chunk) for chunk in chunks],
                                            sort_keys=True), encoding="utf-8")
        producer_file.chmod(0o600)
        producer_sha = hashlib.sha256(producer_file.read_bytes()).hexdigest()
        code_sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, check=True,
                                  capture_output=True, text=True).stdout.strip()
        provenance_file = base / "synthetic-producer-provenance.json"
        provenance_file.write_text(json.dumps({
            "verdict": "DERIVED_SYNTHETIC_ONLY", "code_sha": code_sha,
            "historical_g_r11": "BLOCKED", "g1_quality_verified": False,
            "vector_identity_verified": False,
            "manifest_file_sha256": producer_sha,
            "reconstructed_payload_sha256": source_digest,
            "original_ingestion_code_sha": "SYNTHETIC",
            "input_sha256": {"synthetic_snapshot": sha}}, sort_keys=True), encoding="utf-8")
        provenance_file.chmod(0o600)
        receipt_file = base / "synthetic-exploratory-receipt.json"
        e1 = exploratory.main([
            "--snapshot", str(snapshot), "--sha256", sha,
            "--size", str(snapshot.stat().st_size), "--archive", str(args.archive),
            "--workdir", str(base / "exploratory-isolated"),
            "--original", collection, "--target", "synthetic_exploratory_only",
            "--producer-chunks", str(producer_file), "--producer-file-sha256", producer_sha,
            "--producer-provenance", str(provenance_file),
            "--derived-sha256", source_digest, "--code-sha", code_sha,
            "--receipt", str(receipt_file), "--synthetic", "--expected-count", "4",
            "--expected-documents", "2"])
        if (e1["verdict"] != "EXPLORATORY_ONLY" or e1["historical_g_r11"] != "BLOCKED"
                or e1["g1_quality_verified"] is not False or e1["synthetic_only"] is not True
                or e1["points"] != 4 or e1["documents"] != 2 or e1["sparse_points"] != 3
                or e1["dense_only_points"] != 1 or e1["reconstructed_payload_sha256"] != source_digest
                or json.loads(receipt_file.read_text()) != e1):
            raise AssertionError("exploratory receipt incomplete or falsely historical")
        if e1["ports"] != [17333, 17334, 17335] or e1["session_identity"]["pid"] <= 1:
            raise AssertionError("exploratory Qdrant process not independently identified")
        print("SYNTHETIC EXPLORATORY: 4 points, 2 documents, G-R11 BLOCKED", flush=True)
        verified = True

    finally:
        errors = []
        for path, ports in reversed(started):
            try:
                with patch.dict(session.PORTS, {"main": ports}):
                    restore.stop_session(path)
            except Exception as exc:
                errors.append(f"{path}: {exc}")
        if errors:
            raise RuntimeError("BLOCKED uncertain process stop: " + "; ".join(errors))
        # An abnormal outcome preserves the diagnostic storage even if stop
        # succeeded; never erase a possibly partial/uncertain restoration.
        if verified and not args.keep_workdir:
            shutil.rmtree(base)
        else:
            print(f"retained synthetic workdir: {base}", flush=True)
    print("SYNTHETIC RESTORE VERDICT : PASS " + json.dumps(result, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
