#!/usr/bin/env python3
"""Banc d'INTÉGRATION RÉELLE du gestionnaire de session Qdrant (CPU, x86_64).

Ce banc n'est PAS un test unitaire : il lance un vrai binaire Qdrant et exerce
`scripts/g1_qdrant_session.py` sans AUCUN double. `_owns_listener`,
`_same_process` et les appels HTTP sont ceux de production.

INVARIANTS DE CE BANC
  * Aucune donnée G1 réelle : 154 points SYNTHÉTIQUES déterministes, dim 1024.
  * Aucun chargement de BGE-M3, aucun GPU, aucun réseau sortant.
  * Ports dédiés 26333/26334/26335 (main) et 26343/26344/26345 (audit), choisis
    hors des instances de la CI (6333/6334 et 6336/6337).
  * Une instance TÉMOIN tierce est lancée à part et doit survivre intacte.
  * Nettoyage borné aux ressources créées ici, y compris en cas d'échec.
  * Si `/proc/net/tcp` est illisible, le verdict est BLOCKED, jamais PASS :
    l'identité socket↔PID serait alors invérifiable.

Il valide l'INFRASTRUCTURE, pas la qualité sémantique d'un modèle.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import math
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from scripts import g1_qdrant_session as session  # noqa: E402

MAIN = session.Ports(26333, 26334, 26335)
AUDIT = session.Ports(26343, 26344, 26345)
WITNESS = session.Ports(26353, 26354, 26355)

POINTS = 154
DIM = 1024
COLLECTION = "integration_synthetic_154"
ALIAS = "integration_synthetic_alias"


def log(step: str, detail: str = "") -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {step}" + (f" : {detail}" if detail else ""),
          flush=True)


def fail(reason: str) -> None:
    raise SystemExit(f"\nFAIL : {reason}")


def blocked(reason: str) -> None:
    raise SystemExit(f"\nBLOCKED : {reason}")


# --------------------------------------------------------------------------
# Jeu synthétique déterministe
# --------------------------------------------------------------------------
def synthetic_vector(index: int) -> list[float]:
    """Vecteur reproductible dérivé d'un SHA-256, normalisé L2 (métrique Cosine).

    Déterministe entre exécutions et entre machines : le même index donne
    toujours le même vecteur, donc les résultats de recherche sont prévisibles.
    """
    raw = b""
    counter = 0
    while len(raw) < DIM * 4:
        raw += hashlib.sha256(f"g1-synthetic-{index}-{counter}".encode()).digest()
        counter += 1
    values = [struct.unpack("<i", raw[i * 4:(i + 1) * 4])[0] / 2**31
              for i in range(DIM)]
    norm = math.sqrt(sum(v * v for v in values)) or 1.0
    return [v / norm for v in values]


def synthetic_points() -> list[dict]:
    return [
        {
            "id": index,
            "vector": synthetic_vector(index),
            "payload": {
                "doc_id": f"synthetic-doc-{index:03d}",
                "partition": "alpha" if index % 2 == 0 else "beta",
                "checksum": hashlib.sha256(f"payload-{index}".encode()).hexdigest()[:16],
            },
        }
        for index in range(POINTS)
    ]


# --------------------------------------------------------------------------
# HTTP direct (indépendant du module testé, pour comparer les CONTENUS)
# --------------------------------------------------------------------------
def http(method: str, url: str, body: dict | None = None, timeout: int = 30) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, method=method,
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
        payload = response.read()
    return json.loads(payload) if payload else {}


def wait_http(url: str, timeout: int = 60) -> None:
    deadline = time.monotonic() + timeout
    last = ""
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=5) as response:  # noqa: S310
                if response.status == 200:
                    return
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            last = repr(exc)
        time.sleep(0.5)
    fail(f"{url} jamais disponible en {timeout}s ({last})")


# --------------------------------------------------------------------------
# Contrôles
# --------------------------------------------------------------------------
def check_preconditions(binary: Path) -> None:
    log("0. préconditions")
    if not binary.is_file() or not os.access(binary, os.X_OK):
        blocked(f"binaire Qdrant absent ou non exécutable : {binary}")
    if not session._proc_net_tcp_readable():
        blocked("/proc/net/tcp illisible : la liaison socket↔PID serait "
                "invérifiable, donc aucun PASS ne peut être prononcé")
    if not Path("/proc/self/stat").is_file():
        blocked("/proc/<pid>/stat absent : identité PID/starttime invérifiable")
    for spec in (MAIN, AUDIT, WITNESS):
        for port in spec:
            with socket.socket() as probe:
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                try:
                    probe.bind(("127.0.0.1", port))
                except OSError as exc:
                    blocked(f"port {port} déjà occupé sur ce runner : {exc}")
    log("   OK", "/proc lisible, binaire présent, 9 ports libres")


def start_witness(binary: Path, root: Path) -> subprocess.Popen:
    """Instance TÉMOIN tierce, hors session : elle ne doit jamais être touchée."""
    log("10a. démarrage de l'instance témoin tierce", f"http={WITNESS.http}")
    home = root / "witness"
    home.mkdir(parents=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("QDRANT")}
    env.update({
        "QDRANT__SERVICE__HTTP_PORT": str(WITNESS.http),
        "QDRANT__SERVICE__GRPC_PORT": str(WITNESS.grpc),
        "QDRANT__CLUSTER__P2P__PORT": str(WITNESS.p2p),
        "QDRANT__STORAGE__STORAGE_PATH": str(home / "storage"),
        "QDRANT__TELEMETRY_DISABLED": "true",
    })
    child = subprocess.Popen([str(binary)], cwd=home, env=env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    wait_http(f"http://127.0.0.1:{WITNESS.http}/healthz")
    http("PUT", f"http://127.0.0.1:{WITNESS.http}/collections/witness_keep",
         {"vectors": {"size": 4, "distance": "Cosine"}})
    http("PUT", f"http://127.0.0.1:{WITNESS.http}/collections/witness_keep/points?wait=true",
         {"points": [{"id": 1, "vector": [0.5, 0.5, 0.5, 0.5],
                      "payload": {"tag": "must-survive"}}]})
    log("   témoin prêt", f"PID {child.pid}, collection witness_keep (1 point)")
    return child


def write_synthetic_manifest(workdir: Path, collection: str, stem: str) -> Path:
    """Manifeste JETABLE pointant une collection synthétique.

    `check_collection` lit la collection cible dans un manifeste. On n'utilise
    JAMAIS le manifeste G1 réel ici : aucune donnée G1 n'entre dans ce banc.
    Le `stem` est obligatoire : deux manifestes écrits sous le même nom se
    détruiraient l'un l'autre.
    """
    path = workdir / f"{stem}.json"
    if path.exists():
        fail(f"manifeste synthétique déjà présent : {path}")
    path.write_text(json.dumps({
        "job_id": "integration-cpu-synthetic",
        "qdrant": {"collection": collection, "distance": "Cosine", "size": DIM},
        "note": "manifeste synthetique jetable du banc d'integration CPU",
    }, indent=2), encoding="utf-8")
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qdrant-binary", required=True, type=Path)
    parser.add_argument("--keep-workdir", action="store_true")
    args = parser.parse_args()

    binary = args.qdrant_binary.resolve()
    check_preconditions(binary)

    workdir = Path(tempfile.mkdtemp(prefix="g1-qdrant-integration-",
                                    dir=os.environ.get("RUNNER_TEMP") or None))
    os.chmod(workdir, 0o700)
    log("banc démarré", f"workdir privé {workdir}")
    witness: subprocess.Popen | None = None
    started: list[str] = []
    verdicts: list[str] = []
    manifest = write_synthetic_manifest(workdir, COLLECTION, "synthetic-manifest")
    alias_manifest = write_synthetic_manifest(workdir, ALIAS,
                                              "synthetic-manifest-alias")

    # Les ports de PRODUCTION (6333/16333) ne sont pas utilisables sur un
    # runner partage : on substitue les NUMEROS, rien d'autre. Tous les
    # controles d'identite, de socket et HTTP restent ceux de production.
    from unittest.mock import patch
    port_override = patch.dict(session.PORTS, {"main": MAIN, "audit": AUDIT})
    port_override.start()

    try:
        witness = start_witness(binary, workdir)
        witness_before = http(
            "POST", f"http://127.0.0.1:{WITNESS.http}/collections/witness_keep/points/scroll",
            {"limit": 10, "with_payload": True, "with_vector": True})

        # ---------------------------------------------------------------
        # 1. Démarrage du VRAI processus Qdrant par le module testé
        # ---------------------------------------------------------------
        log("1. démarrage Qdrant « main » via start_server (sans aucun double)")
        state = session.start_server(workdir, "main", binary, ports=MAIN, timeout=120)
        started.append("main")
        log("   état retourné", json.dumps(state, sort_keys=True))
        verdicts.append("1. démarrage réel : OK")

        # ---------------------------------------------------------------
        # 2. Identité PID + starttime, confrontée à /proc
        # ---------------------------------------------------------------
        log("2. identité PID et starttime")
        pid = state["pid"]
        proc_stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
        ticks_from_proc = proc_stat.rsplit(")", 1)[1].split()[19]
        if ticks_from_proc != state["start_ticks"]:
            fail(f"starttime divergent : /proc={ticks_from_proc} état={state['start_ticks']}")
        exe = os.readlink(f"/proc/{pid}/exe")
        if Path(exe).resolve() != binary:
            fail(f"/proc/{pid}/exe = {exe}, attendu {binary}")
        if not session._same_process(pid, state["start_ticks"], binary):
            fail("_same_process refuse le serveur qu'il vient de démarrer")
        log("   OK", f"PID {pid}, starttime {ticks_from_proc}, exe {exe}")
        verdicts.append("2. identité PID/starttime : OK")

        # ---------------------------------------------------------------
        # 3. Liaison socket -> PID, réellement lue dans /proc/net/tcp
        # ---------------------------------------------------------------
        log("3. liaison socket/PID (aucun stub de _owns_listener)")
        for label, port in (("HTTP", MAIN.http), ("gRPC", MAIN.grpc)):
            if not session._owns_listener(pid, port):
                fail(f"_owns_listener nie que le PID {pid} détienne le port {label} {port}")
            log(f"   {label} {port}", "détenu par le PID de session")
        # Contre-épreuve : le PID du témoin ne doit PAS détenir nos ports.
        if witness and session._owns_listener(witness.pid, MAIN.http):
            fail("_owns_listener attribue le port de session au PID du témoin")
        log("   contre-épreuve", "le témoin ne détient pas les ports de session")
        verdicts.append("3. liaison socket/PID : OK (et contre-épreuve négative)")

        # ---------------------------------------------------------------
        # 4 + 5. Ports HTTP/gRPC et contrats HTTP
        # ---------------------------------------------------------------
        log("4-5. ports et contrats HTTP")
        session.verify_server(workdir, "main", ports=MAIN)
        with socket.create_connection(("127.0.0.1", MAIN.grpc), timeout=5):
            pass
        inventory = http("GET", f"http://127.0.0.1:{MAIN.http}/collections")
        if "result" not in inventory or "collections" not in inventory["result"]:
            fail(f"inventaire /collections inattendu : {inventory}")
        absent = session.check_collection(workdir, "main", manifest)
        if absent != COLLECTION:
            fail(f"check_collection renvoie {absent!r}")
        log("   OK", f"verify_server, gRPC accepte une connexion, "
                     f"{len(inventory['result']['collections'])} collection(s)")
        verdicts.append("4. ports HTTP/gRPC : OK")
        verdicts.append("5. contrats healthz + inventaire : OK")

        # ---------------------------------------------------------------
        # 6. Refus d'une collection ET d'un alias préexistants
        # ---------------------------------------------------------------
        log("6. refus d'une collection puis d'un alias préexistants")
        http("PUT", f"http://127.0.0.1:{MAIN.http}/collections/{COLLECTION}",
             {"vectors": {"size": DIM, "distance": "Cosine"}})
        try:
            session.check_collection(workdir, "main", manifest)
        except ValueError as exc:
            # Exiger la BONNE raison : un `check_collection` cassé qui lèverait
            # pour un motif sans rapport scorerait « OK » autrement.
            if "préexistante" not in str(exc) and "préexistant" not in str(exc):
                fail(f"refus de collection pour un motif inattendu : {exc}")
            log("   refus collection", str(exc)[:110])
        else:
            fail("une collection préexistante n'a PAS été refusée")
        http("POST", f"http://127.0.0.1:{MAIN.http}/collections/aliases",
             {"actions": [{"create_alias": {"collection_name": COLLECTION,
                                            "alias_name": ALIAS}}]})
        aliases = http("GET", f"http://127.0.0.1:{MAIN.http}/aliases")
        names = [a["alias_name"] for a in aliases.get("result", {}).get("aliases", [])]
        if ALIAS not in names:
            fail(f"alias non créé par le banc : {names}")
        try:
            session.check_collection(workdir, "main", alias_manifest)
        except ValueError as exc:
            if "alias" not in str(exc):
                fail(f"refus d'alias pour un motif inattendu : {exc}")
            log("   refus alias", str(exc)[:110])
        else:
            # Pas de dégradation silencieuse : un alias non refusé laisserait
            # l'indexeur écrire dans une collection existante par un autre nom.
            fail("un ALIAS préexistant n'a PAS été refusé")
        verdicts.append("6. refus collection ET alias préexistants : OK")

        # ---------------------------------------------------------------
        # Ingestion des 154 points synthétiques
        # ---------------------------------------------------------------
        log("ingestion", f"{POINTS} points synthétiques dim {DIM}")
        points = synthetic_points()
        for start in range(0, POINTS, 50):
            http("PUT", f"http://127.0.0.1:{MAIN.http}/collections/{COLLECTION}/points?wait=true",
                 {"points": points[start:start + 50]})
        count = http("POST", f"http://127.0.0.1:{MAIN.http}/collections/{COLLECTION}/points/count",
                     {"exact": True})
        if count["result"]["count"] != POINTS:
            fail(f"cardinalité {count['result']['count']} != {POINTS}")
        probe = http("POST", f"http://127.0.0.1:{MAIN.http}/collections/{COLLECTION}/points/search",
                     {"vector": synthetic_vector(42), "limit": 3,
                      "with_payload": True})
        hits = probe["result"]
        if hits[0]["id"] != 42:
            fail(f"recherche déterministe : attendu id 42, obtenu {hits[0]['id']}")
        if hits[0]["score"] < 0.999:
            fail(f"score d'auto-similarité {hits[0]['score']} < 0.999")
        if hits[0]["payload"]["doc_id"] != "synthetic-doc-042":
            fail(f"payload inattendu : {hits[0]['payload']}")
        log("   OK", f"154 points, recherche id=42 score={hits[0]['score']:.6f}")
        verdicts.append("ingestion + recherche déterministe vérifiée : OK")

        # ---------------------------------------------------------------
        # 7. Coexistence main et audit
        # ---------------------------------------------------------------
        log("7. coexistence des instances main et audit")
        audit_state = session.start_server(workdir, "audit", binary, ports=AUDIT,
                                           timeout=120)
        started.append("audit")
        if audit_state["pid"] == state["pid"]:
            fail("audit et main partagent le même PID")
        session.verify_server(workdir, "main", ports=MAIN)
        session.verify_server(workdir, "audit", ports=AUDIT)
        audit_inventory = http("GET", f"http://127.0.0.1:{AUDIT.http}/collections")
        audit_names = [c["name"] for c in audit_inventory["result"]["collections"]]
        if COLLECTION in audit_names:
            fail("l'instance audit voit la collection de main : stockages non isolés")
        log("   OK", f"main PID {state['pid']} / audit PID {audit_state['pid']}, "
                     f"stockages disjoints")
        verdicts.append("7. coexistence main+audit, stockages disjoints : OK")

        # ---------------------------------------------------------------
        # 8. Arrêt contrôlé
        # ---------------------------------------------------------------
        log("8. arrêt contrôlé des deux instances")
        session.stop_server(workdir, "audit", ports=AUDIT)
        started.remove("audit")
        session.stop_server(workdir, "main", ports=MAIN)
        started.remove("main")
        for label, dead_pid, dead_ticks in (
                ("main", state["pid"], state["start_ticks"]),
                ("audit", audit_state["pid"], audit_state["start_ticks"])):
            # Qdrant est un ENFANT de ce banc : une fois mort il reste ZOMBIE
            # jusqu'à récolte, et `os.kill(pid, 0)` réussit encore sur un
            # zombie. On récolte donc avant de conclure, et on accepte l'état
            # zombie comme une mort effective — c'est exactement ce que
            # `_same_process` fait en rejetant `Z`.
            with contextlib.suppress(ChildProcessError, OSError):
                os.waitpid(dead_pid, os.WNOHANG)
            if session._same_process(dead_pid, dead_ticks, binary):
                fail(f"{label} : le PID {dead_pid} est encore le serveur après stop")
            alive_state = ""
            try:
                raw = Path(f"/proc/{dead_pid}/stat").read_text(encoding="utf-8")
                alive_state = raw.rsplit(")", 1)[1].split()[0]
            except OSError:
                alive_state = "(disparu)"
            if alive_state not in ("Z", "(disparu)"):
                fail(f"{label} : PID {dead_pid} toujours vivant après stop "
                     f"(état /proc = {alive_state!r})")
            if (workdir / "rag-g1-session" / f"{label}.json").exists():
                fail(f"{label} : état non retiré après un arrêt confirmé")
            log(f"   {label}", f"PID {dead_pid} éteint (état /proc {alive_state!r}), "
                               f"état retiré")
        log("   OK", "les deux PID ont disparu, états retirés")
        verdicts.append("8. arrêt contrôlé, PID disparus : OK")

        # ---------------------------------------------------------------
        # 9. Préservation des données après arrêt, puis tentative de redémarrage
        # ---------------------------------------------------------------
        log("9. préservation des 154 points après arrêt et refus de redémarrage")
        storage = workdir / "rag-g1-session" / "main" / "storage"
        if not storage.is_dir():
            fail(f"storage disparu après arrêt : {storage}")
        try:
            session.start_server(workdir, "main", binary, ports=MAIN, timeout=30)
            started.append("main")
            fail("un redémarrage sur un répertoire préexistant a été ACCEPTÉ")
        except ValueError as exc:
            if "CONSERV" not in str(exc):
                fail(f"refus de redémarrage inattendu : {exc}")
            log("   refus attendu", str(exc)[:110])
        if not storage.is_dir():
            fail("le refus de redémarrage a DÉTRUIT le storage")
        # Preuve par le CONTENU : relancer sur le même storage via un Qdrant
        # lancé directement, hors module, et recompter les points.
        log("   relecture du storage par un Qdrant lancé hors module")
        env = {k: v for k, v in os.environ.items() if not k.startswith("QDRANT")}
        env.update({
            "QDRANT__SERVICE__HTTP_PORT": str(MAIN.http),
            "QDRANT__SERVICE__GRPC_PORT": str(MAIN.grpc),
            "QDRANT__CLUSTER__P2P__PORT": str(MAIN.p2p),
            "QDRANT__STORAGE__STORAGE_PATH": str(storage),
            "QDRANT__TELEMETRY_DISABLED": "true",
        })
        reread = subprocess.Popen([str(binary)], cwd=workdir, env=env,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            wait_http(f"http://127.0.0.1:{MAIN.http}/healthz")
            again = http("POST",
                         f"http://127.0.0.1:{MAIN.http}/collections/{COLLECTION}/points/count",
                         {"exact": True})
            if again["result"]["count"] != POINTS:
                fail(f"après arrêt : {again['result']['count']} points au lieu de {POINTS}")
            sample = http("POST",
                          f"http://127.0.0.1:{MAIN.http}/collections/{COLLECTION}/points/scroll",
                          {"limit": POINTS, "with_payload": True, "with_vector": True})
            recovered = {p["id"]: p for p in sample["result"]["points"]}
            if len(recovered) != POINTS:
                fail(f"scroll ne rend que {len(recovered)} points")
            for index in (0, 42, 77, 153):
                got = recovered[index]
                if got["payload"]["doc_id"] != f"synthetic-doc-{index:03d}":
                    fail(f"payload altéré pour {index} : {got['payload']}")
                expected = synthetic_vector(index)
                drift = max(abs(a - b) for a, b in zip(got["vector"], expected))
                if drift > 1e-6:
                    fail(f"vecteur {index} altéré : écart max {drift}")
            log("   OK", f"{POINTS} points, payloads et vecteurs identiques "
                         f"(écart max < 1e-6)")
            verdicts.append("9. 154 points, payloads et vecteurs préservés : OK")
        finally:
            reread.terminate()
            with contextlib.suppress(subprocess.TimeoutExpired):
                reread.wait(timeout=15)
            if reread.poll() is None:
                # Sans ce repli, un Qdrant bloqué survivrait en détenant
                # MAIN.http — fuite réelle, notamment sous --keep-workdir.
                reread.kill()
                with contextlib.suppress(subprocess.TimeoutExpired):
                    reread.wait(timeout=15)

        # ---------------------------------------------------------------
        # 10. Aucune interférence avec l'instance témoin
        # ---------------------------------------------------------------
        log("10. intégrité de l'instance témoin tierce")
        if witness.poll() is not None:
            fail(f"l'instance témoin est morte (code {witness.returncode})")
        witness_after = http(
            "POST", f"http://127.0.0.1:{WITNESS.http}/collections/witness_keep/points/scroll",
            {"limit": 10, "with_payload": True, "with_vector": True})
        # Comparer le CONTENU, pas l'enveloppe : Qdrant renvoie un champ `time`
        # qui varie a chaque appel et ferait echouer une egalite stricte.
        if witness_after["result"] != witness_before["result"]:
            fail(f"le contenu de l'instance témoin a changé :\n"
                 f"  avant = {json.dumps(witness_before['result'], sort_keys=True)}\n"
                 f"  après = {json.dumps(witness_after['result'], sort_keys=True)}")
        witness_count = http(
            "POST", f"http://127.0.0.1:{WITNESS.http}/collections/witness_keep/points/count",
            {"exact": True})
        if witness_count["result"]["count"] != 1:
            fail(f"le témoin ne contient plus 1 point : {witness_count['result']}")
        witness_collections = http("GET", f"http://127.0.0.1:{WITNESS.http}/collections")
        names = sorted(c["name"] for c in witness_collections["result"]["collections"])
        if names != ["witness_keep"]:
            fail(f"les collections du témoin ont changé : {names}")
        log("   OK", f"témoin PID {witness.pid} vivant, witness_keep inchangée")
        verdicts.append("10. aucune interférence avec le témoin : OK")

        print("\n" + "=" * 70)
        print("VERDICT : PASS — intégration Qdrant RÉELLE, sans aucun double")
        print("=" * 70)
        for line in verdicts:
            print(f"  {line}")
        print(f"\nBinaire : {binary}")
        print(f"Version : {http('GET', f'http://127.0.0.1:{WITNESS.http}/')}")
        return 0

    finally:
        log("nettoyage", "borné aux ressources créées par ce banc")
        port_override.stop()
        for name, spec in (("audit", AUDIT), ("main", MAIN)):
            if name in started:
                with contextlib.suppress(Exception):
                    session.stop_server(workdir, name, ports=spec)
        if witness is not None and witness.poll() is None:
            witness.terminate()
            with contextlib.suppress(subprocess.TimeoutExpired):
                witness.wait(timeout=15)
            if witness.poll() is None:
                witness.kill()
        if args.keep_workdir:
            log("   workdir conservé", str(workdir))
        else:
            shutil.rmtree(workdir, ignore_errors=True)
            log("   workdir supprimé", str(workdir))


if __name__ == "__main__":
    raise SystemExit(main())
