#!/usr/bin/env python3
"""Processus Qdrant d'une session G1 : contrôle local des identités et des ports.

Ce module n'affirme pas une intégration Qdrant réelle sur l'hôte CPU. L'identité
ne couvre que le processus Linux local et ses sockets ; un acteur sous le même
compte ou une modification concurrente après contrôle reste hors du contrat.

POLITIQUE D'ENVIRONNEMENT : toute variable héritée `QDRANT_*` est ÉCARTÉE, afin
qu'un stockage ou un mode cluster hérité ne puisse pas détourner l'isolation.
Cela inclut délibérément `QDRANT__SERVICE__API_KEY` et
`QDRANT__SERVICE__READ_ONLY_API_KEY` (le filtre porte sur le préfixe `QDRANT_` :
une variable nommée `READ_ONLY_API_KEY` sans ce préfixe N'EST PAS écartée) : le
serveur de session est donc SANS authentification, borné au loopback. Sur un pod
dont le loopback est partagé par tous les processus, ce n'est pas une barrière
d'isolation. Les noms des clés écartées sont journalisés sur stderr (jamais leur
valeur). Un serveur Qdrant protégé par clé relève d'une autre procédure, cf.
`docs/g1-campaign-runbook-fr.md`.

PREUVES : sur l'hôte de développement (ARM/PRoot, `/proc/net/tcp` EACCES) ce
module n'est exerçable QUE par doubles. Le parcours réel est prouvé ailleurs,
par `scripts/integration_g1_qdrant_session.py` dans le job CI bloquant
`qdrant-session-integration` : démarrage d'un vrai Qdrant 1.19.0, identité
PID/starttime confrontée à `/proc`, détention réelle des sockets, contrats HTTP,
refus d'une collection et d'un alias préexistants, coexistence des deux
instances, arrêt contrôlé, et préservation vérifiée de 154 points synthétiques.
Restent non prouvés sur serveur réel : les injections de panne d'écriture
d'état (doubles uniquement) et toute exécution sur un vrai pod RunPod.
"""
from __future__ import annotations

from typing import NamedTuple
import json
import os
from pathlib import Path
import signal
import shutil
import socket
import stat
import subprocess
import sys
import time
from urllib.parse import quote
from urllib.request import ProxyHandler, build_opener


class Ports(NamedTuple):
    http: int
    grpc: int
    p2p: int


PORTS = {
    "main": Ports(6333, 6334, 6335),
    "audit": Ports(16333, 16334, 16335),
}


def _session_root(workdir: Path, *, create: bool) -> Path:
    workdir = Path(workdir)
    if not workdir.is_absolute():
        raise ValueError("le répertoire de session doit être absolu")
    root = workdir / "rag-g1-session"
    if create and not root.exists() and not root.is_symlink():
        root.mkdir(mode=0o700, parents=True)
    if not root.exists():
        raise ValueError("aucune session Qdrant enregistrée")
    info = root.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("répertoire de session Qdrant non privé ou non détenu")
    return root


def _start_ticks(pid: int) -> str:
    data = Path(f"/proc/{pid}/stat").read_text(encoding="ascii")
    return data[data.rfind(")") + 2:].split()[19]  # champ Linux 22


def _same_process(pid: int, ticks: str, binary: Path) -> bool:
    try:
        proc = Path(f"/proc/{pid}/stat").read_text(encoding="ascii")
        fields = proc[proc.rfind(")") + 2:].split()
        if fields[0] == "Z":  # zombie : le processus ne sert plus rien
            return False
        actual = os.stat(f"/proc/{pid}/exe")
        expected = binary.stat()
        return (fields[19] == ticks and
                (actual.st_dev, actual.st_ino) == (expected.st_dev, expected.st_ino))
    except (OSError, IndexError, ValueError):
        return False


def _owns_listener(pid: int, port: int) -> bool:
    """Lie le port TCP LISTEN au FD du PID, pas à une réponse HTTP préexistante."""
    try:
        sockets = {
            entry.removeprefix("socket:[").removesuffix("]")
            for fd in Path(f"/proc/{pid}/fd").iterdir()
            if (entry := os.readlink(fd)).startswith("socket:[")
        }
        lines = Path("/proc/net/tcp").read_text(encoding="ascii").splitlines()[1:]
        return any(
            fields[3] == "0A" and fields[1].split(":", 1)[0] == "0100007F"
            and int(fields[1].rsplit(":", 1)[1], 16) == port
            and fields[9] in sockets
            for line in lines if (fields := line.split())
        )
    except (OSError, IndexError, ValueError):
        return False


def _get(url: str) -> bytes:
    with build_opener(ProxyHandler({})).open(url, timeout=2) as response:
        if response.status != 200:
            raise ValueError("réponse Qdrant inattendue")
        body = response.read(1_000_001)
    if len(body) > 1_000_000:
        raise ValueError("réponse Qdrant trop grande")
    return body


def _proc_net_tcp_readable() -> bool:
    """`/proc/net/tcp` illisible (hidepid, gVisor) rend l'identité indécidable."""
    try:
        Path("/proc/net/tcp").read_text(encoding="ascii")
        return True
    except OSError:
        return False


def _port_is_held(port: int) -> bool:
    """LISTEN vivant = détenu ; TIME_WAIT seul = libre.

    Sans `SO_REUSEADDR` les deux états refusent `bind()`, et ce module crée
    lui-même des TIME_WAIT en interrogeant `/healthz` (urllib ferme la
    connexion) : un arrêt propre serait alors signalé comme un survivant.
    """
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return True
    return False


def _ports_available(ports: Ports) -> None:
    for port in ports:
        if not isinstance(port, int) or not 1 <= port <= 65535:
            raise ValueError("port Qdrant invalide")
        if _port_is_held(port):
            raise ValueError(f"port {port} occupé : refuser un serveur préexistant")


def _state_path(root: Path, name: str) -> Path:
    if name not in PORTS:
        raise ValueError("nom de serveur Qdrant inconnu")
    return root / f"{name}.json"


def _load_state(root: Path, name: str) -> dict:
    path = _state_path(root, name)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("état de session Qdrant non privé ou non détenu")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("état de session Qdrant invalide")
    return data


def _state_fields_ok(state: object) -> bool:
    """Règles de forme UNIQUES, partagées par `_valid_state` et `_identity`.

    Deux prédicats de validité parallèles dériveraient : celui-ci est la seule
    source. Il ne prouve PAS que le processus décrit existe — c'est le rôle de
    `_identity`, qui y ajoute la confrontation `/proc` et les ports attendus.
    """
    if not isinstance(state, dict):
        return False
    pid, ticks = state.get("pid"), state.get("start_ticks")
    binary, ports = state.get("binary"), state.get("ports")
    return (type(pid) is int and pid > 1 and type(ticks) is str and ticks.isdigit()
            and type(binary) is str and Path(binary).is_absolute()
            and type(ports) is list and len(ports) == 3
            and all(type(port) is int and 1 <= port <= 65535 for port in ports))


def _valid_state(root: Path, name: str) -> bool:
    """Un état de 0 octet, corrompu ou mal formé N'EST PAS une identité.

    `state_path.exists()` seul laissait un fichier tronqué (ENOSPC, crash au
    milieu de l'écriture) verrouiller `start` et faire échouer `stop` à jamais.
    """
    try:
        return _state_fields_ok(_load_state(root, name))
    except (OSError, ValueError, json.JSONDecodeError):
        return False


def _identity(root: Path, name: str, ports: Ports | None = None) -> dict:
    state = _load_state(root, name)
    chosen = ports or PORTS[name]
    # Mêmes règles de forme que `_valid_state`, PUIS la preuve du processus.
    if not _state_fields_ok(state):
        raise ValueError("état de session Qdrant invalide")
    if state["ports"] != list(chosen):
        raise ValueError("ports enregistrés différents de ceux attendus")
    if not _same_process(state["pid"], state["start_ticks"], Path(state["binary"])):
        raise ValueError("identité du processus Qdrant incertaine")
    return state


def _log_tail(log_path: Path, *, lines: int = 20, budget: int = 64 * 1024) -> list[str]:
    """Fin du journal, bornée en octets : un journal géant ne doit pas lever
    `MemoryError` depuis le gestionnaire d'erreur."""
    try:
        with log_path.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            handle.seek(max(0, handle.tell() - budget))
            text = handle.read(budget).decode("utf-8", errors="replace")
    except OSError:
        return ["journal illisible : aucune sortie du serveur récupérable"]
    tail = text.splitlines()[-lines:]
    return tail or ["journal vide : aucune sortie du serveur"]


def start_server(workdir: Path, name: str, binary: Path, *,
                 args: tuple[str, ...] = (), ports: Ports | None = None,
                 timeout: float = 120) -> dict:
    """Démarre UNE instance neuve ; un état/port préexistant interdit la relance."""
    chosen = ports or PORTS[name]
    if name not in PORTS or len(set(chosen)) != 3:
        raise ValueError("ports ou nom Qdrant invalides")
    root = _session_root(workdir, create=True)
    state_path = _state_path(root, name)
    if state_path.exists() or state_path.is_symlink():
        if _valid_state(root, name):
            raise ValueError("état Qdrant préexistant : ne jamais relancer aveuglément")
        raise ValueError(
            f"état Qdrant incomplet ou illisible ({state_path}) : aucune identité "
            "exploitable. NE PAS le supprimer avant d'avoir vérifié qu'aucun "
            "serveur ne tourne (sonder les ports, inspecter /proc) : ce fichier "
            "peut être le seul enregistrement d'un processus encore vivant."
        )
    if not _proc_net_tcp_readable():
        raise ValueError(
            "/proc/net/tcp illisible : la liaison socket↔PID est indécidable "
            "sur cet hôte (hidepid / conteneur durci) ; refuser plutôt "
            "qu'attendre un serveur qu'on ne saura pas identifier"
        )
    _ports_available(chosen)
    binary = Path(binary).resolve(strict=True)
    if not binary.is_file():
        raise ValueError("binaire Qdrant invalide")
    server_dir = root / name
    log_path = root / f"{name}.log"
    dropped = sorted(key for key in os.environ if key.upper().startswith("QDRANT_"))
    if dropped:
        # Noms seulement : une valeur peut être une clé d'API.
        print(f"!! variables QDRANT_* héritées écartées : {', '.join(dropped)}",
              file=sys.stderr)
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith("QDRANT_")}
    env.update({
        "QDRANT__STORAGE__STORAGE_PATH": str(server_dir / "storage"),
        "QDRANT__CLUSTER__ENABLED": "false",
        "QDRANT__SERVICE__HOST": "127.0.0.1",
        "QDRANT__SERVICE__HTTP_PORT": str(chosen.http),
        "QDRANT__SERVICE__GRPC_PORT": str(chosen.grpc),
        "QDRANT__CLUSTER__P2P__PORT": str(chosen.p2p),
        "QDRANT__SERVICE__ENABLE_CORS": "false",
        "QDRANT__SERVICE__ENABLE_SNAPSHOT_URL_RECOVERY": "false",
        "QDRANT__TELEMETRY_DISABLED": "true",
    })
    child = None
    created_dir = False
    created_log = False
    created_state = False
    state_committed = False
    try:
        # mkdir et journal DANS le try : sinon un SIGKILL entre les deux laisse
        # des artefacts qui bloquent toute tentative suivante par [Errno 17].
        # Mais on retient CE QUE CE RUN a créé : le nettoyage ne doit jamais
        # toucher un storage préexistant — ce serait détruire l'index G1.
        try:
            server_dir.mkdir(mode=0o700, exist_ok=False)
        except FileExistsError as exc:
            raise ValueError(
                f"{server_dir} existe deja : un run precedent a laisse un storage "
                "ou des artefacts. Il est CONSERVÉ intact. Inspecter son contenu, "
                f"puis soit le transférer, soit supprimer explicitement à la main "
                f"CE répertoire ET son journal voisin ({log_path}) avant de "
                "relancer cette phase."
            ) from exc
        created_dir = True
        log_fd = os.open(log_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        created_log = True
        try:
            log = os.fdopen(log_fd, "wb")
        except BaseException:
            os.close(log_fd)  # le fd brut n'a pas encore de propriétaire
            raise
        with log:
            child = subprocess.Popen([str(binary), *args], cwd=server_dir,
                                     env=env, stdin=subprocess.DEVNULL,
                                     stdout=log, stderr=subprocess.STDOUT,
                                     start_new_session=True)
        ticks = _start_ticks(child.pid)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if child.poll() is not None or not _same_process(child.pid, ticks, binary):
                raise ValueError("Qdrant a quitté avant disponibilité")
            if (_owns_listener(child.pid, chosen.http)
                    and _owns_listener(child.pid, chosen.grpc)):
                try:
                    if b"healthz check passed" in _get(
                        f"http://127.0.0.1:{chosen.http}/healthz"
                    ):
                        break
                except (OSError, ValueError):
                    pass
            time.sleep(0.2)
        else:
            raise ValueError("Qdrant n'est pas prêt sur ses ports propres")
        state = {"pid": child.pid, "start_ticks": ticks,
                 "binary": str(binary), "ports": list(chosen)}
        # TROIS NIVEAUX À NE JAMAIS CONFONDRE :
        #  1. ÉCRIT EN TAMPON   — `json.dump` a rendu la main. Ne prouve RIEN :
        #     un flush en échec ou une écriture courte laissent un fichier vide
        #     ou tronqué, et l'appelant croirait tenir une identité.
        #  2. RELISIBLE         — relu depuis le disque et identique à l'objet
        #     voulu. Suffit pour piloter `stop` dans CE processus et le suivant.
        #  3. DURABLEMENT SYNC. — `fsync` a réussi sur le FICHIER **et** sur le
        #     répertoire qui le contient. Synchroniser le seul fichier ne suffit
        #     pas : son entrée de répertoire, créée par `O_CREAT|O_EXCL`, peut
        #     être perdue à la coupure, et le fichier serait alors ABSENT.
        # Un `fsync` en échec interdit toute affirmation de durabilité : on peut
        # alors seulement dire « relisible », et on le dit.
        write_error: BaseException | None = None
        fsync_ok = False
        fd = os.open(state_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        created_state = True
        try:
            target = os.fdopen(fd, "w", encoding="utf-8")
        except BaseException:
            os.close(fd)  # sinon le descripteur brut n'a plus de propriétaire
            raise
        try:
            with target:
                json.dump(state, target, sort_keys=True)   # niveau 1
                target.flush()
                os.fsync(target.fileno())
            # L'entrée de répertoire aussi, sinon le niveau 3 est un mensonge.
            dir_fd = os.open(root, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
            fsync_ok = True                                # niveau 3
        except (OSError, ValueError) as exc:
            write_error = exc
        # SEULE AUTORITÉ pour le niveau 2 : ce qui est relisible sur disque.
        readable = _valid_state(root, name) and _load_state(root, name) == state
        state_committed = readable
        if not readable:
            raise ValueError(
                f"identité non relisible sur disque après écriture ({state_path}) : "
                "le serveur ne sera pas laissé sans enregistrement exploitable"
            ) from write_error
        if not fsync_ok:
            # Relisible, mais AUCUNE durabilité affirmable.
            raise ValueError(
                f"identité RELISIBLE mais NON DURABLEMENT SYNCHRONISÉE "
                f"({state_path}) : fsync a échoué ({write_error!r}). Le serveur "
                f"tourne et reste pilotable par `stop`, mais un crash noyau "
                f"pourrait perdre cet enregistrement — vérifier le stockage du pod."
            ) from write_error
        return state
    except BaseException:
        # 1) Le diagnostic D'ABORD : un raise secondaire (PID increvable) ne doit
        #    jamais priver l'opérateur du journal, c'est son seul indice sur pod.
        if created_log and not state_committed:
            if child is not None:
                # Récolter l'enfant avant de lire : tant qu'il n'est pas attendu,
                # ses dernières écritures peuvent ne pas être visibles.
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
            for line in _log_tail(log_path):
                print(f"!! qdrant[{name}] {line}", file=sys.stderr)
        # 2) L'arrêt de l'enfant ensuite, avec son éventuel refus terminal.
        #    SAUF si son identité est déjà enregistrée : le serveur tourne et
        #    `stop` saura l'arrêter proprement ; le tuer ici laisserait un état
        #    valide désignant un PID mort, donc une session bloquée à jamais.
        kill_failure = None
        if child is not None and child.poll() is None and not state_committed:
            # Un enfant non récolté ne peut pas avoir réutilisé son PID. Même si
            # /proc/stat échoue, l'objet Popen référence cet enfant précis.
            child.terminate()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()  # uniquement le processus créé ci-dessus
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    kill_failure = child.pid
        if state_committed:
            print(f"!! qdrant[{name}] le serveur tourne et son identité est "
                  f"ENREGISTRÉE ({state_path}) malgré l'erreur ci-dessous : "
                  f"l'arrêter avec `g1_qdrant_session.py stop`, ne pas le tuer "
                  f"à la main.", file=sys.stderr)
        # 3) Nettoyage borné à CE QUE CE RUN A CRÉÉ. Jamais un storage
        #    préexistant : ce serait détruire l'index G1. Et jamais tant qu'un
        #    processus survit avec ces fichiers ouverts.
        if not state_committed and kill_failure is None:
            # L'état partiel vient de CE run : le laisser bloquerait toute
            # reprise avec « état illisible » sur un enfant déjà récolté.
            if created_state:
                state_path.unlink(missing_ok=True)
            if created_dir:
                shutil.rmtree(server_dir, ignore_errors=True)
            if created_log:
                log_path.unlink(missing_ok=True)
        if kill_failure is not None:
            raise ValueError(
                f"PID {kill_failure} encore actif après SIGKILL : diagnostic manuel ; "
                f"{server_dir} et {log_path} sont CONSERVÉS pour l'inspection"
            )
        raise


def verify_server(workdir: Path, name: str, *, ports: Ports | None = None) -> dict:
    root = _session_root(workdir, create=False)
    state = _identity(root, name, ports)
    chosen = ports or PORTS[name]
    # Même précondition que `start` : sans /proc/net/tcp, la détention des
    # sockets est INDÉCIDABLE. L'omettre ici faisait accuser un serveur sain de
    # « ports non détenus » juste avant l'ingestion irréversible.
    if not _proc_net_tcp_readable():
        raise ValueError(
            "/proc/net/tcp illisible : la détention des ports par le processus "
            "de session ne peut pas être prouvée sur cet hôte. Ce n'est PAS un "
            "vol de port ; c'est une vérification impossible ici."
        )
    if (not _owns_listener(state["pid"], chosen.http)
            or not _owns_listener(state["pid"], chosen.grpc)):
        raise ValueError("ports Qdrant non détenus par le processus de session")
    try:
        if b"healthz check passed" not in _get(f"http://127.0.0.1:{chosen.http}/healthz"):
            raise ValueError("santé Qdrant inattendue")
    except OSError as exc:
        raise ValueError("santé Qdrant indisponible") from exc
    return state


def stop_server(workdir: Path, name: str, *, ports: Ports | None = None) -> None:
    root = _session_root(workdir, create=False)
    state = _identity(root, name, ports)
    pid = state["pid"]
    os.kill(pid, signal.SIGTERM)
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if not _same_process(pid, state["start_ticks"], Path(state["binary"])):
            # Arrêt confirmé : retirer l'état rend `stop` idempotent, comme
            # l'était le `pkill` qu'il remplace.
            _state_path(root, name).unlink(missing_ok=True)
            return
        time.sleep(0.1)
    raise ValueError("processus Qdrant toujours actif : diagnostic manuel, aucun kill large")


def _held_session_ports(root: Path) -> list[int]:
    """Ports encore détenus pour les instances QUE CETTE SESSION a lancées.

    Un serveur lancé puis orphelin (terminal coupé, OOM-killer) ne laisse aucun
    état persisté : la boucle d'arrêt ne le verrait pas et sortirait 0 sur un
    serveur vivant. On sonde donc les ports eux-mêmes — mais UNIQUEMENT ceux des
    instances dont le répertoire existe, sinon un tiers écoutant sur 16335 d'un
    loopback partagé bloquerait l'arrêt en l'accusant d'être « un survivant ».

    LIMITE CONNUE : un orphelin déjà vivant mais pas ENCORE en écoute (Qdrant
    met plusieurs secondes à lier ses ports) n'est pas détecté par cette sonde.
    Le refus l'énonce explicitement ; seule une inspection de processus la
    fermerait, elle-même indécidable sous `hidepid`.
    """
    return [port for name, spec in PORTS.items() if (root / name).exists()
            for port in spec if _port_is_held(port)]


def require_absent_collection(manifest_path: Path, payload: dict) -> str:
    """Une liste invalide ou une collection existante est un refus, non un avertissement."""
    target = json.loads(Path(manifest_path).read_text(encoding="utf-8"))["qdrant"]["collection"]
    try:
        collections = payload["result"]["collections"]
        if type(collections) is not list or any(
            type(item) is not dict or type(item.get("name")) is not str for item in collections
        ):
            raise ValueError("inventaire Qdrant malformé")
    except (KeyError, TypeError) as exc:
        raise ValueError("inventaire Qdrant malformé") from exc
    if target in {item["name"] for item in collections}:
        raise ValueError("collection cible préexistante : inspecter, ne pas indexer")
    return target


def check_collection(workdir: Path, name: str, manifest_path: Path) -> str:
    verify_server(workdir, name)
    port = PORTS[name].http
    payload = json.loads(_get(f"http://127.0.0.1:{port}/collections"))
    target = require_absent_collection(manifest_path, payload)
    # Le nom pourrait être un alias même si absent de la liste des collections.
    exists = json.loads(_get(f"http://127.0.0.1:{port}/collections/{quote(target, safe='')}/exists"))
    if type(exists) is not dict or type(exists.get("result")) is not dict or type(exists["result"].get("exists")) is not bool:
        raise ValueError("présence/alias Qdrant non vérifiable")
    if exists["result"]["exists"]:
        raise ValueError("collection ou alias cible préexistant : ne pas indexer")
    return target


def main(argv: list[str]) -> int:
    try:
        action = argv[1]
        workdir = Path(argv[2])
        if action == "start" and len(argv) == 5:
            name = argv[3]
            state = start_server(workdir, name, Path(argv[4]))
            print(f">> Qdrant {name} démarré, pid={state['pid']}, ports={state['ports']}")
        elif action == "verify" and len(argv) == 4:
            verify_server(workdir, argv[3])
            print(f">> identité Qdrant {argv[3]} et sockets vérifiées")
        elif action == "check-absent" and len(argv) == 5:
            print(f">> collection cible absente : {check_collection(workdir, argv[3], Path(argv[4]))}")
        elif action == "stop" and len(argv) == 3:
            if not (Path(workdir) / "rag-g1-session").exists():
                # Aucune session : succès bénin, comme l'était `pkill` sans cible.
                print(">> aucune session Qdrant enregistrée : rien à arrêter.")
                return 0
            root = _session_root(workdir, create=False)
            failures = []
            try:
                for name in ("audit", "main"):
                    if not _state_path(root, name).exists():
                        continue  # rien à arrêter : chemin de succès bénin
                    if not _valid_state(root, name):
                        failures.append(f"{name} (état illisible)")
                        continue
                    try:
                        stop_server(workdir, name)
                    except (OSError, ValueError, KeyError, TypeError, IndexError):
                        failures.append(name)
                    else:
                        print(f">> Qdrant {name} arrêté (PID de cette session seulement)")
            except BaseException:
                # Ctrl-C est SIGNALÉ puis relancé : « main » n'est pas tenté
                # ensuite. L'avertissement nomme donc ce qui reste à faire.

                print("!! arrêt interrompu : vérifier les deux instances à la main",
                      file=sys.stderr)
                raise
            if failures:
                raise ValueError(f"arrêt incertain : {', '.join(failures)} ; diagnostic manuel")
            # Garde indépendante des fichiers d'état : un orphelin sans état
            # ferait autrement sortir 0 sur un serveur bien vivant.
            still_held = _held_session_ports(root)
            if still_held:
                raise ValueError(
                    f"ports {still_held} encore détenus alors qu'un répertoire de "
                    "session existe : propriétaire INCONNU (survivant de session ou "
                    "service tiers sur ce loopback). Identifier le PID à la main "
                    "avant de supprimer le pod."
                )
            print(">> aucun port de session détenu ; aucun processus Qdrant de session actif.")
            print(">> RÉSERVE : un serveur démarré mais pas ENCORE en écoute échapperait")
            print(">> à cette sonde — recontrôler après quelques secondes avant de conclure.")
            print(">> caches conservés pour transfert/diagnostic ; supprimer le pod après récupération")
        else:
            raise ValueError("usage : start|verify|check-absent|stop WORKDIR [main|audit] [binaire|manifeste]")
        return 0
    except (OSError, ValueError, KeyError, IndexError, TypeError,
            RecursionError, json.JSONDecodeError) as exc:
        print(f"!! session Qdrant refusée : {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
