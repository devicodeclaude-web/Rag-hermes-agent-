#!/usr/bin/env python3
"""One-shot, fail-closed CPU snapshot restoration; never delete or retry a target.

The caller supplies an independent producer's canonical chunks, file SHA-256,
logical index digest and query witnesses. No GPU, corpus, or model is loaded here.
A PASS describes this observed session only; it is not an immutable index receipt.
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
from urllib.parse import quote

from rag_hermes.acl import AuthorizationContext, Chunk, _is_authorized
from rag_hermes.index_integrity import audit_qdrant_index, verify_index_snapshot
from rag_hermes.qdrant_filter import build_qdrant_filter
from rag_hermes.qdrant_preflight import REQUIRED_PAYLOAD_INDEXES
from rag_hermes.qdrant_rest import QdrantAuditClient, QdrantRestClient
from rag_hermes.qdrant_store import chunk_to_point
from scripts import g1_qdrant_session as session

DIGEST = re.compile(r"[0-9a-f]{64}\Z")
NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,254}\Z")


class RestoreBlocked(RuntimeError):
    """Named gate refused; never treat an uncertain outcome as PASS."""


def _gate(number: int, reason: str) -> RestoreBlocked:
    return RestoreBlocked(f"G-R{number} BLOCKED/FAIL : {reason}")


def check_file(snapshot: Path, checksum: str) -> None:
    if type(checksum) is not str or not DIGEST.fullmatch(checksum):
        raise _gate(1, "empreinte SHA-256 textuelle absente ou invalide")
    if not snapshot.is_file() or snapshot.is_symlink():
        raise _gate(1, "fichier snapshot absent ou non régulier")
    digest = hashlib.sha256()
    with snapshot.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    if digest.hexdigest() != checksum:
        raise _gate(1, "empreinte du fichier divergente, aucun appel serveur")


def isolated_environment(storage: Path, ports: tuple[int, int, int]) -> dict[str, str]:
    """The session manager applies precisely this purge + settings at spawn."""
    if (len(ports) != 3 or len(set(ports)) != 3
            or any(type(p) is not int or not 1 <= p <= 65535 for p in ports)
            or not storage.is_absolute()):
        raise _gate(3, "stockage absolu et ports HTTP/gRPC/P2P disjoints requis")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("QDRANT_")}
    env.update({"QDRANT__STORAGE__STORAGE_PATH": str(storage),
                "QDRANT__CLUSTER__ENABLED": "false",
                "QDRANT__SERVICE__HOST": "127.0.0.1",
                "QDRANT__SERVICE__HTTP_PORT": str(ports[0]),
                "QDRANT__SERVICE__GRPC_PORT": str(ports[1]),
                "QDRANT__CLUSTER__P2P__PORT": str(ports[2]),
                "QDRANT__SERVICE__ENABLE_CORS": "false",
                "QDRANT__SERVICE__ENABLE_SNAPSHOT_URL_RECOVERY": "false",
                "QDRANT__TELEMETRY_DISABLED": "true"})
    return env


def verify_archive(archive: Path, lock: Path, architecture: str, destination: Path) -> Path:
    """Verify locked archive AND binary version before any process or HTTP I/O."""
    try:
        spec = json.loads(lock.read_text())["qdrant"]
        entry = spec["archives"][architecture]
        if spec["version"] != "1.19.0" or not DIGEST.fullmatch(entry["sha256"]):
            raise ValueError("invalid lock")
        try:
            check_file(archive, entry["sha256"])
        except RestoreBlocked as exc:
            raise ValueError("archive hash mismatch") from exc
        if destination.exists() or destination.is_symlink():
            raise ValueError("binary destination already exists")
        destination.mkdir(mode=0o700, parents=True)
        with tarfile.open(archive, "r:gz") as tar:
            members = tar.getmembers()
            binaries = [m for m in members if m.name == "qdrant" and m.isfile()]
            if len(binaries) != 1:
                raise ValueError("archive must contain exactly one qdrant binary")
            source = tar.extractfile(binaries[0])
            if source is None:
                raise ValueError("binary inaccessible")
            binary = destination / "qdrant"
            with source, binary.open("xb") as output:
                for block in iter(lambda: source.read(1024 * 1024), b""):
                    output.write(block)
            binary.chmod(0o700)
        version = subprocess.run([str(binary), "--version"], capture_output=True,
                                 text=True, timeout=15, check=True).stdout.strip()
        if not re.search(r"\b1\.19\.0\b", version):
            raise ValueError("binary version not pinned to 1.19.0")
        return binary
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError, tarfile.TarError) as exc:
        raise _gate(2, "archive verrouillée ou version du binaire non vérifiable") from exc


def stop_session(workdir: Path) -> None:
    """Only session-owned PIDs; uncertain main/audit states remain named."""
    try:
        if session.main(["g1_qdrant_session.py", "stop", str(workdir)]) != 0:
            raise _gate(3, "arrêt incertain : main, audit ; inspection manuelle, aucun kill large")
    except (OSError, ValueError) as exc:
        raise _gate(3, "arrêt incertain : main, audit ; inspection manuelle") from exc


def _inventory(client, target: str, chunks: list[Chunk], expected_documents: int) -> list[dict]:
    expected = Counter(c.document_id for c in chunks)
    if len(expected) != expected_documents or not expected or any(n < 1 for n in expected.values()):
        raise _gate(7, "inventaire indépendant du producteur absent/incomplet")
    points = []
    offset = None
    seen = set()
    while True:
        page, cursor = client.scroll_page(target, limit=100, offset=offset)
        if type(page) is not list or len(page) > 100:
            raise _gate(7, "page scroll invalide")
        points.extend(page)
        if len(points) > len(chunks):
            raise _gate(7, "points inattendus")
        if cursor is None:
            break
        if not page or type(cursor) not in (str, int) or cursor in seen:
            raise _gate(7, "pagination interrompue ou cyclique")
        seen.add(cursor)
        offset = cursor
    observed = Counter(p.get("payload", {}).get("document_id") for p in points)
    if observed != expected or len(points) != len(chunks):
        raise _gate(7, "document absent, chunk partiel ou point inattendu")
    # G-R7 compares producer point identities and chunk order, not ACL payload
    # bytes; those have their own named gate G-R10 and full audit G-R11.
    produced = {chunk_to_point(c, [1.0])["id"]: (c.document_id, c.chunk_id)
                for c in chunks}
    observed_ids = [p.get("id") for p in points]
    if len(set(observed_ids)) != len(produced) or set(observed_ids) != set(produced):
        raise _gate(7, "identité de point absente, inattendue ou dupliquée")
    if any((p["payload"].get("document_id"), p["payload"].get("chunk_id"))
           != produced[p["id"]] for p in points):
        raise _gate(7, "chunk d'un document divergent du producteur")
    return points


def _schema(metadata: dict) -> None:
    try:
        dense = metadata["config"]["params"]["vectors"]["dense"]
        sparse = metadata["config"]["params"]["sparse_vectors"]["sparse"]
        if (type(dense["size"]) is not int or dense["size"] != 1024
                or dense["distance"] != "Cosine" or type(sparse) is not dict
                or metadata["status"] != "green" or metadata["optimizer_status"] != "ok"):
            raise ValueError("bad vector schema/health")
    except (TypeError, KeyError, ValueError) as exc:
        raise _gate(8, "dense 1024 Cosine, sparse, green/ok exigés") from exc
    schema = metadata.get("payload_schema")
    if type(schema) is not dict:
        raise _gate(9, "schéma payload absent")
    # The required set is the exact eleven entries in qdrant/payload-indexes.json.
    for field, spec in REQUIRED_PAYLOAD_INDEXES.items():
        item = schema.get(field)
        params = item.get("params") if type(item) is dict else None
        tenant = params.get("is_tenant") if type(params) is dict else None
        if (type(item) is not dict or item.get("data_type") != spec.data_type
                or tenant is True and not spec.is_tenant
                or spec.is_tenant and tenant is not True):
            raise _gate(9, f"index payload {field} absent/divergent (is_tenant inclus)")


def _acl(points: list[dict]) -> None:
    fields = {"tenant_id": str, "visibility": str, "owner_id": str,
              "allowed_group_ids": list, "allowed_user_ids": list,
              "classification": int, "tombstone": bool, "doc_version": int,
              "acl_version": int, "source_sha": str}
    for point in points:
        data = point.get("payload")
        if type(data) is not dict:
            raise _gate(10, "payload ACL absent")
        for field, kind in fields.items():
            value = data.get(field)
            if type(value) is not kind or (kind is list and any(type(x) is not str for x in value)):
                raise _gate(10, f"métadonnée ACL {field} absente ou mal typée")
        if (data["visibility"] not in ("public", "private")
                or data["classification"] < 0 or data["doc_version"] < 1
                or data["acl_version"] < 1 or not DIGEST.fullmatch(data["source_sha"])):
            raise _gate(10, "métadonnées ACL invalides")


def restore_snapshot(*, client, snapshot: Path, checksum: str, target: str,
                     original: str, chunks: list[Chunk], expected_digest: str | None,
                     expected_count: int = 7367, expected_documents: int = 461,
                     probe: dict | None = None, context: AuthorizationContext | None = None,
                     forged: AuthorizationContext | None = None,
                     priority: str = "snapshot") -> dict:
    """One attempt only; any later call requires a fresh distinct target/storage."""
    check_file(snapshot, checksum)                                     # G-R1 before HTTP
    if getattr(client, "version", None) != "1.19.0":
        raise _gate(2, "serveur hors version épinglée 1.19.0")
    if (type(target) is not str or not NAME.fullmatch(target) or target == original
            or not chunks or type(expected_count) is not int or expected_count < 1):
        raise _gate(4, "cible distincte, physique et inventaire producteur requis")
    try:
        names = client.list_collections()
        if type(names) not in (tuple, list) or target in names or client.collection_exists(target):
            raise _gate(4, "collection ou alias cible préexistant ; jamais écraser")
    except RestoreBlocked:
        raise
    except Exception as exc:
        raise _gate(4, "absence de collection/alias non vérifiable") from exc
    if priority != "snapshot":
        raise _gate(5, "priority=snapshot explicite obligatoire ; replica par défaut interdit")
    if probe is None or type(context) is not AuthorizationContext or type(forged) is not AuthorizationContext:
        raise _gate(12, "requêtes témoins et ACL indépendantes requises")
    if type(expected_digest) is not str or not DIGEST.fullmatch(expected_digest):
        raise _gate(11, "UNKNOWN : empreinte logique originale absente")
    try:
        producer_digest = verify_index_snapshot(
            chunks, [chunk_to_point(c, [1.0]) for c in chunks]).payload_sha256
    except (TypeError, ValueError, KeyError) as exc:
        raise _gate(11, "manifeste de chunks producteur invalide") from exc
    if producer_digest != expected_digest:
        raise _gate(11, "empreinte logique contradictoire avant restauration")
    try:
        client.upload_snapshot(target, snapshot, checksum=checksum, priority="snapshot")
    except Exception as exc:
        raise _gate(5, "échec pendant restauration : cible conservée, aucun rejeu ni suppression") from exc
    try:
        count = client.count_exact(target)
    except Exception as exc:
        raise _gate(6, "compte exact non vérifiable après restauration") from exc
    if type(count) is not int or count != expected_count:
        raise _gate(6, f"restauration terminée mais cardinalité fausse ({count!r} != {expected_count})")
    try:
        points = _inventory(client, target, chunks, expected_documents)
    except RestoreBlocked:
        raise
    except Exception as exc:
        raise _gate(7, "inventaire paginé impossible") from exc
    try:
        _schema(client.get_collection(target))
    except RestoreBlocked:
        raise
    except Exception as exc:
        raise _gate(8, "schéma inaccessible") from exc
    _acl(points)
    if type(expected_digest) is not str or not DIGEST.fullmatch(expected_digest):
        raise _gate(11, "UNKNOWN : empreinte logique originale absente")
    try:
        report = audit_qdrant_index(client, target, chunks,
                                    expected_manifest_sha256=expected_digest)
        if report.payload_sha256 != expected_digest:
            raise ValueError("logical digest mismatch")
        ids = [p["id"] for p in points]
        vectors = client.read_vectors(target, ids)
        if len(vectors) != len(ids) or set(p["id"] for p in vectors) != set(ids):
            raise ValueError("vector inventory incomplete")
        dense_only = sum("sparse" not in p["vector"] for p in vectors)
        if any("dense" not in p["vector"] for p in vectors):
            raise ValueError("dense missing")
    except Exception as exc:
        raise _gate(11, "empreinte logique ou inventaire vectoriel non confirmé") from exc
    try:
        allowed = build_qdrant_filter(context)
        denied = build_qdrant_filter(forged)
        if allowed == denied:
            raise ValueError("forged context equals witness")
        for route in ("dense", "sparse", "hybrid"):
            query = probe if route == "hybrid" else probe[route]
            hits = client.query_route(target, route, query, allowed)
            authorized_ids = {chunk_to_point(c, [1.0])["id"] for c in chunks
                              if _is_authorized(c, context)}
            if not hits or not all(p["id"] in authorized_ids for p in hits):
                raise ValueError("empty or unexpected witness")
            if client.query_route(target, route, query, denied):
                raise ValueError("forged ACL leaked")
    except Exception as exc:
        raise _gate(12, "recherche dense/sparse/hybride ou ACL falsifiée non conforme") from exc
    return {"verdict": "PASS", "gates": [f"G-R{i}" for i in range(1, 13)],
            "points": count, "documents": expected_documents, "dense_only": dense_only,
            "logical_sha256": report.payload_sha256,
            "vector_identity_verified": False, "model_quality_verified": False}


class LiveClient(QdrantRestClient):
    """Loopback-only 1.19.0 adapter; uploads stream bytes, never follows redirects."""
    def __init__(self, port: int):
        super().__init__(f"http://127.0.0.1:{port}", timeout=180)
        self.version = json.loads(session._get(self.base_url + "/")).get("version")
        self.reader = QdrantAuditClient(self.base_url, timeout=180)

    def upload_snapshot(self, name: str, snapshot: Path, *, checksum: str, priority: str):
        if priority != "snapshot" or not DIGEST.fullmatch(checksum):
            raise ValueError("priority/checksum missing")
        # Bounded streaming multipart, no URL or redirect-following HTTP client.
        boundary = "g1-synthetic-restore-boundary"
        begin = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"snapshot\"; "
                 f"filename=\"snapshot.snapshot\"\r\nContent-Type: application/octet-stream\r\n\r\n").encode()
        end = f"\r\n--{boundary}--\r\n".encode()
        conn = http.client.HTTPConnection("127.0.0.1", self.base_url.rsplit(":", 1)[1], timeout=300)
        try:
            conn.putrequest("POST", f"/collections/{quote(name, safe='')}/snapshots/upload"
                                    f"?priority=snapshot&checksum={checksum}&wait=true")
            conn.putheader("Content-Type", f"multipart/form-data; boundary={boundary}")
            conn.putheader("Content-Length", str(len(begin) + snapshot.stat().st_size + len(end)))
            conn.endheaders()
            conn.send(begin)
            with snapshot.open("rb") as source:
                for block in iter(lambda: source.read(1024 * 1024), b""):
                    conn.send(block)
            conn.send(end)
            response = conn.getresponse()
            raw = response.read(1024 * 1024)
            if response.status != 200 or len(raw) >= 1024 * 1024:
                raise RuntimeError(f"upload HTTP {response.status}")
            result = json.loads(raw)
            if result.get("status") != "ok" or result.get("result") is not True:
                raise RuntimeError("recovery unconfirmed")
        finally:
            conn.close()

    def count_exact(self, name: str) -> int:
        response = self._request("POST", f"/collections/{quote(name, safe='')}/points/count", {"exact": True})
        if response.get("status") != "ok":
            raise RuntimeError("count status invalid")
        return response["result"]["count"]

    def scroll_page(self, name: str, *, limit=100, offset=None):
        return self.reader.scroll_page(name, limit=limit, offset=offset)

    def read_vectors(self, name: str, ids: list) -> list[dict]:
        return [p for start in range(0, len(ids), 100)
                for p in self.retrieve_points(name, ids[start:start + 100], with_vector=True)]

    def query_route(self, name: str, route: str, vector, query_filter: dict) -> list[dict]:
        # Qdrant 1.19 Query API: RRF fusion with two prefetch branches.
        if route == "hybrid":
            body = {"prefetch": [{"query": vector["dense"], "using": "dense", "filter": query_filter,
                                   "limit": 10},
                                  {"query": vector["sparse"], "using": "sparse",
                                   "filter": query_filter, "limit": 10}],
                    "query": {"fusion": "rrf"}, "filter": query_filter, "limit": 10,
                    "with_payload": True}
            response = self._request("POST", f"/collections/{quote(name, safe='')}/points/query", body)
            if response.get("status") != "ok":
                raise RuntimeError("hybrid status invalid")
            return response["result"]["points"]
        return self._query_named(name, vector, using=route, query_filter=query_filter, limit=10)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", required=True, type=Path)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--lock", type=Path, default=Path("qdrant/runtime.lock.json"))
    parser.add_argument("--architecture", choices=("x86_64-unknown-linux-musl", "aarch64-unknown-linux-musl"), required=True)
    parser.add_argument("--workdir", required=True, type=Path)
    parser.add_argument("--target", required=True)
    parser.add_argument("--original", required=True)
    parser.add_argument("--producer-chunks", required=True, type=Path)
    parser.add_argument("--logical-sha256", required=True)
    parser.add_argument("--probe", required=True, type=Path,
                        help="independent JSON: dense vector, sparse vector, context, forged")
    args = parser.parse_args(argv)
    start_attempted = False
    result = None
    failure = None
    try:
        # R1 and independent manifest must precede starting Qdrant.
        check_file(args.snapshot, args.sha256)
        chunks = [Chunk(**row) for row in json.loads(args.producer_chunks.read_text())]
        witness = json.loads(args.probe.read_text())
        repo = Path(__file__).resolve().parents[1]
        if (not args.workdir.is_absolute() or args.workdir.exists()
                or args.workdir.resolve().is_relative_to(repo)
                or args.target == args.original or not NAME.fullmatch(args.target)):
            raise _gate(3, "workdir neuf hors dépôt, absolu et cible distincte requis")
        binary = verify_archive(args.archive, args.lock, args.architecture,
                                args.workdir / "binary")
        # verify_archive creates the parent; session root/storage remain brand new.
        ports = tuple(session.PORTS["main"])
        isolated_environment(args.workdir / "rag-g1-session/main/storage", ports)
        # start_server may raise AFTER recording a live child (e.g. fsync failed).
        # Attempt ownership-aware stop even when start_server does not return.
        start_attempted = True
        session.start_server(args.workdir, "main", binary)
        session.verify_server(args.workdir, "main")
        result = restore_snapshot(client=LiveClient(ports[0]), snapshot=args.snapshot,
            checksum=args.sha256, target=args.target, original=args.original,
            chunks=chunks, expected_digest=args.logical_sha256,
            probe={"dense": witness["dense"], "sparse": witness["sparse"]},
            context=AuthorizationContext(**witness["context"]),
            forged=AuthorizationContext(**witness["forged"]))
    except Exception as exc:
        failure = exc
    finally:
        if start_attempted:
            try:
                stop_session(args.workdir)
            except Exception as exc:
                failure = exc
    if failure is not None:
        print(f"BLOCKED/FAIL : {type(failure).__name__}: {failure}", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
