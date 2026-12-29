"""CPU-only guardrails for the two Qdrant session processes (never real Qdrant)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest

from scripts import g1_qdrant_session as session

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "manifests/gpu/g1-human-154.json"
SCRIPT = ROOT / "scripts/runpod_g1.sh"


class QdrantSessionSafety(unittest.TestCase):

    @staticmethod
    def _proc_readable():
        """`/proc/net/tcp` est EACCES sur cet hôte Android/PRoot.

        Le vrai chemin de démarrage y est donc INEXÉCUTABLE : chaque test qui
        appelle `start_server` doit neutraliser la précondition, ce qui rend
        visible dans la suite que ce parcours n'est jamais exercé pour de vrai.
        """
        from unittest.mock import patch
        return patch.object(session, "_proc_net_tcp_readable", return_value=True)

    def test_the_session_module_is_git_tracked_like_the_shell_script(self):
        """Non suivi, `require_clean_tree` ferait échouer toutes les phases du pod."""
        for path in ("scripts/g1_qdrant_session.py", "tests/test_g1_qdrant_session.py"):
            with self.subTest(path=path):
                tracked = subprocess.run(
                    ["git", "ls-files", "--error-unmatch", path],
                    cwd=str(ROOT), capture_output=True, text=True,
                )
                self.assertEqual(tracked.returncode, 0, tracked.stderr)

    def test_stop_still_prints_the_billing_reminder_when_the_session_refuses(self):
        """`set -e` ne doit pas avaler l'instruction la plus coûteuse du script."""
        body = SCRIPT.read_text(encoding="utf-8")
        stop = body[body.index("phase_stop()"):body.index("\nmain()")]
        reminder = stop.index("continue de facturer")
        # Chercher le NOM du module, pas une syntaxe d'appel exacte : le chemin
        # est absolu depuis le correctif d'indépendance au répertoire courant.
        call = stop.index("g1_qdrant_session.py")
        self.assertLess(reminder, call,
                        "le rappel de facturation doit précéder l'appel qui peut échouer")
        self.assertIn("stop", stop[call:call + 120])

    def test_stop_does_not_depend_on_the_current_working_directory(self):
        """`phase_stop` saute `require_clone`, donc son `cd` : chemins absolus."""
        body = SCRIPT.read_text(encoding="utf-8")
        stop = body[body.index("phase_stop()"):body.index("\nmain()")]
        self.assertIn("rev-parse --show-toplevel", stop)
        self.assertNotIn("PYTHONPATH=. ", stop)

    def test_main_and_audit_have_separate_http_grpc_and_p2p_ports(self):
        all_ports = (*session.PORTS["main"], *session.PORTS["audit"])
        self.assertEqual(len(all_ports), len(set(all_ports)))
        self.assertEqual(session.PORTS["main"].http, 6333)
        self.assertEqual(session.PORTS["audit"].http, 16333)

    def test_stale_health_response_cannot_authorize_another_process(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            with socket.socket() as occupied:
                occupied.bind(("127.0.0.1", 0))
                occupied.listen()
                port = occupied.getsockname()[1]
                spec = session.Ports(port, port + 1, port + 2)
                with self._proc_readable(), \
                     self.assertRaisesRegex(ValueError, "occupé|occupied|port"):
                    session.start_server(Path(tmp), "main", Path(sys.executable),
                                         ports=spec, timeout=0.5)
            self.assertFalse((Path(tmp) / "rag-g1-session" / "main.json").exists())

    def test_own_process_is_identified_stopped_without_touching_foreign_process_or_cache(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            root = Path(tmp)
            code = root / "fake_server.py"
            code.write_text(
                "import http.server, json, os, socket\n"
                "port=int(os.environ['QDRANT__SERVICE__HTTP_PORT'])\n"
                "grpc=int(os.environ['QDRANT__SERVICE__GRPC_PORT'])\n"
                "g=socket.socket();g.bind(('127.0.0.1',grpc));g.listen()\n"
                "class H(http.server.BaseHTTPRequestHandler):\n"
                " def log_message(self,*a): pass\n"
                " def do_GET(self):\n"
                "  body=(b'healthz check passed' if self.path=='/healthz' else "
                "json.dumps({'result':{'collections':[]}}).encode())\n"
                "  self.send_response(200);self.end_headers();self.wfile.write(body)\n"
                "http.server.HTTPServer(('127.0.0.1',port),H).serve_forever()\n",
                encoding="utf-8",
            )
            foreign = subprocess.Popen([sys.executable, "-c", "import time;time.sleep(30)"])
            cache = root / "home/.cache/rag-hermes/g1-models/g1-other-session"
            cache.mkdir(parents=True)
            (cache / "keep").write_text("leave intact", encoding="utf-8")
            ports = self._free_ports()
            try:
                # /proc/net/tcp est masqué dans cet hôte Android/PRoot : la
                # liaison socket↔PID est testée séparément avec un proc simulé.
                from unittest.mock import patch
                with patch.object(session, "_owns_listener", return_value=True), \
                     self._proc_readable():
                    state = session.start_server(root, "main", Path(sys.executable),
                                                 args=(str(code),), ports=ports, timeout=5)
                    self.assertEqual(state["pid"] > 0, True)
                    session.verify_server(root, "main", ports=ports)
                    session.stop_server(root, "main", ports=ports)
                    os.waitpid(state["pid"], 0)  # enfant du processus de test
                    # L'arrêt confirmé doit retirer l'état : `stop` idempotent.
                    self.assertFalse((root / "rag-g1-session/main.json").exists())
                self.assertIsNone(foreign.poll())
                self.assertTrue((cache / "keep").is_file())
            finally:
                if foreign.poll() is None:
                    foreign.terminate()
                    foreign.wait(timeout=5)
                if (root / "rag-g1-session/main.json").exists():
                    # Teardown only the process this test itself started.
                    pid = json.loads((root / "rag-g1-session/main.json").read_text())["pid"]
                    try:
                        os.kill(pid, 15)
                    except ProcessLookupError:
                        pass

    def test_listener_must_belong_to_the_recorded_pid_not_only_be_open(self):
        from unittest.mock import patch

        net = ("sl local_address rem_address st tx_queue tr tm uid timeout inode\n"
               f"0: 0100007F:{6333:04X} 00000000:0000 0A 0:0 00:0 0 0 0 1234 1 0\n")
        with patch.object(Path, "iterdir", return_value=[Path("/proc/42/fd/9")]), \
             patch.object(Path, "read_text", return_value=net), \
             patch.object(os, "readlink", return_value="socket:[1234]"):
            self.assertTrue(session._owns_listener(42, 6333))
            self.assertFalse(session._owns_listener(42, 16333))
        wildcard = net.replace("0100007F", "00000000")
        with patch.object(Path, "iterdir", return_value=[Path("/proc/42/fd/9")]), \
             patch.object(Path, "read_text", return_value=wildcard), \
             patch.object(os, "readlink", return_value="socket:[1234]"):
            self.assertFalse(session._owns_listener(42, 6333))
        with patch.object(Path, "iterdir", return_value=[Path("/proc/42/fd/9")]), \
             patch.object(Path, "read_text", return_value=net), \
             patch.object(os, "readlink", return_value="socket:[8888]"):
            self.assertFalse(session._owns_listener(42, 6333))

    def test_inherited_qdrant_storage_and_cluster_settings_cannot_override_isolation(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            root = Path(tmp)
            seen = {}
            class Child:
                pid = 123456
                def poll(self): return 0
                def wait(self, timeout=None): return 0
            def spawn(*args, **kwargs):
                seen.update(kwargs["env"])
                return Child()
            with patch.dict(os.environ, {
                "QDRANT__STORAGE__STORAGE_PATH": "/preexisting/storage",
                "QDRANT__STORAGE__SNAPSHOTS_PATH": "/preexisting/snapshots",
                "QDRANT__CLUSTER__ENABLED": "true",
            }), patch.object(session.subprocess, "Popen", side_effect=spawn), \
                 self._proc_readable(), \
                 patch.object(session, "_start_ticks", side_effect=OSError("proc missing")):
                with self.assertRaises(OSError):
                    session.start_server(root, "main", Path(sys.executable),
                                         ports=self._free_ports())
            self.assertEqual(seen["QDRANT__STORAGE__STORAGE_PATH"],
                             str(root / "rag-g1-session/main/storage"))
            self.assertNotIn("QDRANT__STORAGE__SNAPSHOTS_PATH", seen)
            self.assertEqual(seen["QDRANT__CLUSTER__ENABLED"], "false")

    def test_post_spawn_identity_error_terminates_only_the_spawned_child(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            child = subprocess.Popen([sys.executable, "-c", "import time;time.sleep(30)"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                with patch.object(session.subprocess, "Popen", return_value=child), \
                     self._proc_readable(), \
                     patch.object(session, "_start_ticks", side_effect=OSError("proc missing")):
                    with self.assertRaises(OSError):
                        session.start_server(Path(tmp), "main", Path(sys.executable),
                                             ports=self._free_ports())
                self.assertIsNotNone(child.poll())
            finally:
                if child.poll() is None: child.kill()
                child.wait(timeout=5)

    @staticmethod
    def _listening_server_source() -> str:
        """Faux Qdrant qui LIE réellement ses ports et répond `/healthz`.

        Nécessaire pour atteindre l'écriture de l'état : un enfant qui n'écoute
        pas échoue dans la boucle de disponibilité bien avant.
        """
        return (
            "import http.server, json, os, socket\n"
            "port=int(os.environ['QDRANT__SERVICE__HTTP_PORT'])\n"
            "grpc=int(os.environ['QDRANT__SERVICE__GRPC_PORT'])\n"
            "g=socket.socket();g.bind(('127.0.0.1',grpc));g.listen()\n"
            "class H(http.server.BaseHTTPRequestHandler):\n"
            " def log_message(self,*a): pass\n"
            " def do_GET(self):\n"
            "  body=(b'healthz check passed' if self.path=='/healthz' else "
            "json.dumps({'result':{'collections':[]}}).encode())\n"
            "  self.send_response(200);self.end_headers();self.wfile.write(body)\n"
            "http.server.HTTPServer(('127.0.0.1',port),H).serve_forever()\n"
        )

    @staticmethod
    def _breaking_state_write(kind: str, damaged: dict | None = None):
        """Casse UNIQUEMENT l'écriture de l'état (mode 'w'), pas le journal.

        `damaged` est renseigné par la sonde : un test d'écriture partielle qui
        ne vérifie pas que l'écriture a RÉELLEMENT été abîmée peut passer sur
        une mutation sans effet (chaîne plus courte que la troncature).
        """
        from unittest.mock import patch
        real = os.fdopen

        def only_state(fd, *a, **kw):
            handle = real(fd, *a, **kw)
            if a and a[0] == "w":
                if kind == "partial":
                    original = handle.write

                    def short_write(text):
                        if damaged is not None and len(text) > 1:
                            damaged["truncated"] = True
                        return original(text[:1])
                    handle.write = short_write
                elif kind == "flush":
                    def boom():
                        raise OSError(5, "I/O error on flush")
                    handle.flush = boom
            return handle
        return patch.object(session.os, "fdopen", only_state)

    @staticmethod
    def _spy_on_spawn():
        """Capture le PID réellement engendré, pour prouver sa disparition."""
        from unittest.mock import patch
        seen = {}
        real = session.subprocess.Popen

        def spy(*a, **kw):
            child = real(*a, **kw)
            seen["pid"] = child.pid
            return child
        return patch.object(session.subprocess, "Popen", spy), seen

    def _assert_child_is_gone(self, pid: int) -> None:
        """Le nettoyage doit faire disparaître le PROCESSUS, pas que les fichiers.

        Un fichier effacé pendant qu'un serveur survit est le pire des deux
        mondes : plus aucune trace de ce qu'il faut arrêter.
        """
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                os.waitpid(pid, os.WNOHANG)
            except ChildProcessError:
                pass
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            except PermissionError:
                return
            time.sleep(0.2)
        # Diagnostic utile avant d'échouer : /proc/<pid>/stat s'il existe.
        try:
            stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")[:120]
        except OSError:
            stat = "(illisible)"
        self.fail(f"le processus enfant {pid} survit au nettoyage : {stat}")

    def test_a_buffered_write_is_never_taken_for_a_durable_identity(self):
        """`json.dump` n'écrit que dans le tampon : le disque fait seul foi.

        Sans relecture, un `flush` en échec ou une écriture courte laissaient
        `start_server` RETOURNER UN SUCCÈS avec un état illisible : le serveur
        tournait et `stop` ne pouvait plus jamais l'arrêter.
        """
        from unittest.mock import patch
        for kind in ("partial", "flush"):
            with self.subTest(kind=kind), \
                 tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
                root = Path(tmp)
                code = root / "server.py"
                code.write_text(self._listening_server_source(), encoding="utf-8")
                spy, seen = self._spy_on_spawn()
                damaged: dict = {}
                with self._proc_readable(), spy, \
                     patch.object(session, "_owns_listener", return_value=True), \
                     self._breaking_state_write(kind, damaged):
                    with self.assertRaisesRegex(ValueError, "non relisible sur disque"):
                        session.start_server(root, "main", Path(sys.executable),
                                             args=(str(code),),
                                             ports=self._free_ports(), timeout=15)
                if kind == "partial":
                    # Sans cette garde, une mutation SANS EFFET passerait pour
                    # une écriture abîmée et le test serait vide de sens.
                    self.assertTrue(damaged.get("truncated"),
                                    "l'écriture n'a pas réellement été tronquée")
                sess = root / "rag-g1-session"
                # Aucun état trompeur, aucun répertoire bloquant : reprise possible.
                self.assertFalse((sess / "main.json").exists())
                self.assertFalse((sess / "main").exists())
                self.assertFalse((sess / "main.log").exists())
                # Et surtout : le serveur engendré doit avoir DISPARU.
                self.assertIn("pid", seen, "aucun processus engendré : test vide")
                self._assert_child_is_gone(seen["pid"])

    def test_a_partial_state_write_does_not_wedge_the_session(self):
        """P1 : un état de 0 octet écrit par CE run doit être nettoyé par lui."""
        from unittest.mock import patch
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            root = Path(tmp)
            code = root / "server.py"
            code.write_text(self._listening_server_source(), encoding="utf-8")
            with self._proc_readable(), \
                 patch.object(session, "_owns_listener", return_value=True), \
                 patch.object(session.json, "dump",
                              side_effect=OSError(28, "No space left on device")):
                with self.assertRaisesRegex(ValueError, "non relisible sur disque"):
                    session.start_server(root, "main", Path(sys.executable),
                                         args=(str(code),),
                                         ports=self._free_ports(), timeout=15)
            sess = root / "rag-g1-session"
            self.assertFalse((sess / "main.json").exists(),
                             "l'état partiel de ce run bloque toute reprise")
            self.assertFalse((sess / "main").exists())
            self.assertFalse((sess / "main.log").exists())

    def test_a_committed_identity_is_never_killed_behind_its_own_state(self):
        """P1 : après écriture de l'état, l'enfant décrit ne doit pas être tué."""
        from unittest.mock import patch
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            root = Path(tmp)
            code = root / "server.py"
            code.write_text(self._listening_server_source(), encoding="utf-8")
            with self._proc_readable(), \
                 patch.object(session, "_owns_listener", return_value=True), \
                 patch.object(session.os, "fsync",
                              side_effect=OSError(5, "I/O error")):
                with self.assertRaisesRegex(ValueError, "NON DURABLEMENT SYNCHRONIS"):
                    session.start_server(root, "main", Path(sys.executable),
                                         args=(str(code),),
                                         ports=self._free_ports(), timeout=15)
            state_path = root / "rag-g1-session" / "main.json"
            self.assertTrue(state_path.exists(), "l'identité écrite a disparu")
            state = json.loads(state_path.read_text(encoding="utf-8"))
            try:
                # L'état ne doit pas MENTIR : le PID décrit doit être vivant.
                self.assertTrue(
                    session._same_process(state["pid"], state["start_ticks"],
                                          Path(state["binary"])),
                    "l'état survit en désignant un PID que ce run a tué")
            finally:
                try:
                    os.kill(state["pid"], signal.SIGKILL)
                    os.waitpid(state["pid"], 0)
                except (ProcessLookupError, ChildProcessError, OSError):
                    pass

    def test_a_refusal_never_deletes_a_storage_this_run_did_not_create(self):
        """P0 : `index -> stop -> qdrant` ne doit JAMAIS effacer l'index G1."""
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            root = Path(tmp)
            sess = root / "rag-g1-session"
            sess.mkdir(mode=0o700)
            storage = sess / "main" / "storage"
            storage.mkdir(parents=True)
            payload = storage / "collection-g1"
            payload.write_text("154 points indexés", encoding="utf-8")
            with self._proc_readable():
                with self.assertRaisesRegex(ValueError, "existe deja|préexistant|conserv"):
                    session.start_server(root, "main", Path(sys.executable),
                                         ports=self._free_ports(), timeout=2)
            self.assertTrue(payload.is_file(), "le storage préexistant a été détruit")
            self.assertEqual(payload.read_text(encoding="utf-8"), "154 points indexés")

    def test_the_refusal_names_the_directory_and_an_explicit_remedy(self):
        """Un `[Errno 17]` nu laisse l'opérateur sans action sur un pod payant."""
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            root = Path(tmp)
            (root / "rag-g1-session").mkdir(mode=0o700)
            (root / "rag-g1-session" / "main").mkdir(mode=0o700)
            with self._proc_readable():
                with self.assertRaises(ValueError) as caught:
                    session.start_server(root, "main", Path(sys.executable),
                                         ports=self._free_ports(), timeout=2)
            message = str(caught.exception)
            self.assertIn("rag-g1-session/main", message)
            self.assertNotIn("Errno 17", message)

    def test_port_probe_tells_a_live_listener_from_a_time_wait_ghost(self):
        """Un TIME_WAIT laissé par NOTRE propre healthz n'est pas un survivant."""
        import time
        srv = socket.socket()
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", 0))
        srv.listen()
        port = srv.getsockname()[1]
        client = socket.create_connection(("127.0.0.1", port))
        accepted, _ = srv.accept()
        try:
            self.assertTrue(session._port_is_held(port), "LISTEN vivant doit être détenu")
        finally:
            accepted.close()
            client.close()
            srv.close()
        time.sleep(0.3)
        self.assertFalse(session._port_is_held(port),
                         "TIME_WAIT seul ne doit PAS compter comme serveur survivant")

    def test_a_failed_spawn_reports_its_own_cause_not_a_bad_file_descriptor(self):
        """Mauvais chemin de binaire = panne la plus probable sur le pod."""
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            missing = Path(tmp) / "qdrant-bin" / "qdrant"
            missing.parent.mkdir()
            missing.write_text("", encoding="utf-8")
            missing.chmod(0o644)  # non exécutable -> Popen lève PermissionError
            with self._proc_readable(), self.assertRaises(OSError) as caught:
                session.start_server(Path(tmp), "main", missing, ports=self._free_ports())
            self.assertNotIn("Bad file descriptor", str(caught.exception))
            self.assertNotEqual(getattr(caught.exception, "errno", None), 9)

    def test_a_failed_start_surfaces_the_server_log_before_discarding_it(self):
        """Le script remplacé faisait `tail -n 20` : ne pas régresser là-dessus."""
        import io
        import contextlib
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            root = Path(tmp)
            # Le binaire DOIT être le vrai exécutable : `/proc/<pid>/exe` d'un
            # script shell pointe vers l'interpréteur, pas vers le script, et
            # `_same_process` refuserait avant toute écriture.
            code = root / "fatal.py"
            code.write_text(
                "import sys\n"
                "print('FATAL: storage lock held by another instance')\n"
                "sys.stdout.flush()\n"
                "raise SystemExit(1)\n",
                encoding="utf-8")
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr), self._proc_readable():
                with self.assertRaises(ValueError):
                    session.start_server(root, "main", Path(sys.executable),
                                         args=(str(code),), ports=self._free_ports(),
                                         timeout=10)
            self.assertIn("storage lock held", stderr.getvalue())
            self.assertFalse((root / "rag-g1-session/main.log").exists())

    def test_stop_is_idempotent_and_succeeds_when_no_session_exists(self):
        """L'arrêt remplacé (`pkill`) était idempotent : ne pas régresser."""
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            root = Path(tmp) / "rag-g1-session"
            root.mkdir(mode=0o700)
            self.assertEqual(session.main(["session", "stop", tmp]), 0)
            self.assertEqual(session.main(["session", "stop", tmp]), 0)

    def test_unreadable_proc_net_tcp_is_a_distinct_immediate_refusal(self):
        """Sinon : 120 s d'attente puis « pas prêt sur ses ports propres », faux."""
        from unittest.mock import patch
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            with patch.object(session, "_proc_net_tcp_readable", return_value=False):
                with self.assertRaisesRegex(ValueError, "/proc/net/tcp"):
                    session.start_server(Path(tmp), "main", Path(sys.executable),
                                         ports=self._free_ports(), timeout=5)

    def test_a_truncated_state_file_does_not_wedge_start_and_stop_forever(self):
        """Un état de 0 octet n'est pas une identité : il ne doit pas verrouiller."""
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            root = Path(tmp) / "rag-g1-session"
            root.mkdir(mode=0o700)
            (root / "main.json").write_text("", encoding="utf-8")
            self.assertEqual(session.main(["session", "stop", tmp]), 1)
            with self._proc_readable(), \
                 self.assertRaisesRegex(ValueError, "incomplet|invalide"):
                session.start_server(Path(tmp), "main", Path(sys.executable),
                                     ports=self._free_ports(), timeout=1)

    def test_stop_refuses_while_a_session_port_is_still_held(self):
        """Un serveur démarré sans état persisté ne doit pas passer inaperçu."""
        from unittest.mock import patch
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            root = Path(tmp) / "rag-g1-session"
            root.mkdir(mode=0o700)
            # Scénario de l'orphelin : le répertoire d'instance existe (ce run
            # l'a créé) mais aucun état n'a été persisté avant le SIGKILL.
            (root / "main").mkdir(mode=0o700)
            # Ports ÉPHÉMÈRES : la CI fait tourner un vrai Qdrant sur 6333, et un
            # test qui se déroberait par skipTest est un ÉCHEC DUR
            # (`rag_hermes/integration_gate.py`). Aucune dépendance au port réel.
            spec = self._free_ports()
            with socket.socket() as held:
                held.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                held.bind(("127.0.0.1", spec.http))
                held.listen()
                with patch.dict(session.PORTS, {"main": spec}):
                    self.assertEqual(session.main(["session", "stop", tmp]), 1)

    def test_stop_ignores_a_foreign_listener_on_an_instance_never_started(self):
        """Un tiers sur le loopback partagé ne doit pas bloquer l'arrêt."""
        from unittest.mock import patch
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            root = Path(tmp) / "rag-g1-session"
            root.mkdir(mode=0o700)
            # Aucune instance « audit » lancée : ses ports ne nous regardent pas.
            spec = self._free_ports()
            with socket.socket() as foreign:
                foreign.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                foreign.bind(("127.0.0.1", spec.p2p))
                foreign.listen()
                with patch.dict(session.PORTS, {"audit": spec}):
                    self.assertEqual(session.main(["session", "stop", tmp]), 0)

    def test_a_failed_start_does_not_wedge_the_session_directory(self):
        """Errno 17 opaque : une seconde tentative doit rester possible."""
        from unittest.mock import patch
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            root = Path(tmp)
            ports = self._free_ports()
            with self._proc_readable(), \
                 patch.object(session, "_start_ticks", side_effect=OSError("proc illisible")):
                with self.assertRaises(OSError):
                    session.start_server(root, "main", Path(sys.executable), ports=ports)
            self.assertFalse((root / "rag-g1-session/main").exists())
            self.assertFalse((root / "rag-g1-session/main.log").exists())
            # Deuxième tentative : elle doit échouer sur SA cause, pas sur Errno 17.
            with self._proc_readable(), \
                 patch.object(session, "_start_ticks", side_effect=OSError("proc illisible")):
                with self.assertRaisesRegex(OSError, "proc illisible"):
                    session.start_server(root, "main", Path(sys.executable), ports=ports)

    def test_stop_attempts_main_even_if_audit_identity_is_stale(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            root = Path(tmp) / "rag-g1-session"
            root.mkdir(mode=0o700)
            # États VALIDES en forme : l'échec doit venir de stop_server, pas
            # du contrôle de forme, sinon le test ne prouve pas l'agrégation.
            for name in ("audit", "main"):
                payload = {"pid": 424242, "start_ticks": "1",
                           "binary": sys.executable, "ports": list(session.PORTS[name])}
                (root / f"{name}.json").write_text(json.dumps(payload), encoding="utf-8")
                (root / f"{name}.json").chmod(0o600)  # _load_state exige un état privé
            calls = []
            def stop(workdir, name):
                calls.append(name)
                if name == "audit":
                    raise ValueError("identité incertaine")
            with patch.object(session, "stop_server", side_effect=stop):
                self.assertEqual(session.main(["session", "stop", tmp]), 1)
            self.assertEqual(calls, ["audit", "main"])

    def test_session_disables_qdrant_cors_and_telemetry(self):
        """Le serveur G1 local ne doit pas élargir CORS ni émettre sa télémétrie."""
        import inspect
        body = inspect.getsource(session.start_server)
        self.assertIn('"QDRANT__SERVICE__ENABLE_CORS": "false"', body)
        self.assertIn('"QDRANT__TELEMETRY_DISABLED": "true"', body)
        self.assertIn('"QDRANT__SERVICE__ENABLE_SNAPSHOT_URL_RECOVERY": "false"', body)

    def test_present_collection_refused_instead_of_printing_a_warning(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            target = json.loads(MANIFEST.read_text())["qdrant"]["collection"]
            with self.assertRaisesRegex(ValueError, "collection"):
                session.require_absent_collection(
                    MANIFEST, {"result": {"collections": [{"name": target}]}},
                )
            session.require_absent_collection(MANIFEST, {"result": {"collections": []}})
            with self.assertRaises(ValueError):
                session.require_absent_collection(MANIFEST, {"result": {}})

    def test_script_does_not_use_broad_pkill_or_wildcard_cache_deletion(self):
        body = SCRIPT.read_text(encoding="utf-8")
        self.assertNotIn("pkill -f", body)
        self.assertNotIn('g1-"*', body)
        self.assertIn("scripts/g1_qdrant_session.py", body)

    @staticmethod
    def _free_ports():
        # Reserve three distinct ephemeral candidates, then release them before
        # launching the fake server. The child must prove it owns both listeners.
        sockets = [socket.socket() for _ in range(3)]
        try:
            for handle in sockets:
                handle.bind(("127.0.0.1", 0))
            ports = [handle.getsockname()[1] for handle in sockets]
        finally:
            for handle in sockets:
                handle.close()
        return session.Ports(*ports)


if __name__ == "__main__":
    unittest.main()
