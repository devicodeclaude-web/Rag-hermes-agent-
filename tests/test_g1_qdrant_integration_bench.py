"""Invariants du banc d'intégration Qdrant réelle.

Ces tests sont des contrôles CPU SUR LE BANC, pas des preuves d'intégration :
ils garantissent que le banc ne peut pas mentir (pas de double, pas de donnée
G1, BLOCKED et non PASS sans /proc, job CI bloquant).
"""
from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
import unittest

REPO = Path(__file__).resolve().parent.parent
BENCH = REPO / "scripts" / "integration_g1_qdrant_session.py"
WORKFLOW = REPO / ".github" / "workflows" / "qdrant-session-integration.yml"


class IntegrationBenchContract(unittest.TestCase):
    """Le banc doit rester une PREUVE, pas une mise en scène."""

    @classmethod
    def setUpClass(cls):
        # Import PARESSEUX : PyYAML n'est dans aucun `.in`, seulement dans les
        # verrous GPU/serverless. Un import module n'est pas tolerable ici, il
        # ferait echouer le CHARGEMENT et les 13 autres invariants ne
        # tourneraient plus du tout (convention : tests/test_ci_strict.py).
        import yaml
        cls.source = BENCH.read_text(encoding="utf-8")
        cls.tree = ast.parse(cls.source)
        cls.workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
        cls.job = cls.workflow["jobs"]["qdrant-session-integration"]

    # ---- aucun double sur le chemin nominal --------------------------------
    def test_the_bench_never_patches_an_identity_or_http_control(self):
        """`patch` n'est toléré QUE pour substituer les numéros de ports."""
        forbidden = {"_owns_listener", "_same_process", "_get", "_proc_net_tcp_readable",
                     "verify_server", "check_collection", "_identity", "_load_state"}
        for node in ast.walk(self.tree):
            if not isinstance(node, ast.Call):
                continue
            target = ast.unparse(node.func)
            if "patch" not in target:
                continue
            rendered = ast.unparse(node)
            for name in forbidden:
                self.assertNotIn(
                    name, rendered,
                    f"le banc neutralise {name} : ce ne serait plus une preuve réelle")

    def test_the_only_patch_is_the_port_substitution(self):
        patched = [ast.unparse(n) for n in ast.walk(self.tree)
                   if isinstance(n, ast.Call) and "patch" in ast.unparse(n.func)]
        self.assertEqual(len(patched), 1, f"un seul patch attendu, vu : {patched}")
        self.assertIn("session.PORTS", patched[0])
        self.assertIn("MAIN", patched[0])
        self.assertIn("AUDIT", patched[0])

    # ---- aucune donnée réelle ---------------------------------------------
    def test_the_bench_touches_no_real_g1_artifact(self):
        """Scanner le CODE, pas la prose : une docstring peut nommer un chemin
        précisément pour déclarer qu'on ne l'utilise jamais."""
        docstrings = set()
        for node in ast.walk(self.tree):
            if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef,
                                 ast.ClassDef)):
                doc = ast.get_docstring(node, clean=False)
                if doc:
                    docstrings.add(doc)
        literals = [n.value for n in ast.walk(self.tree)
                    if isinstance(n, ast.Constant) and isinstance(n.value, str)
                    and n.value not in docstrings]
        for forbidden in ("manifests/gpu/", "data/results/", "data/review",
                          "hermes_g1_rag_human_154", "bge-m3", "BAAI/"):
            offending = [text for text in literals if forbidden in text]
            self.assertEqual(offending, [],
                             f"le banc utilise un artefact réel : {forbidden}")

    def test_the_synthetic_set_matches_the_decided_shape(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("bench", BENCH)
        bench = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bench)
        self.assertEqual(bench.POINTS, 154)
        self.assertEqual(bench.DIM, 1024)
        # Déterminisme : même index -> même vecteur, normalisé pour Cosine.
        first = bench.synthetic_vector(42)
        self.assertEqual(first, bench.synthetic_vector(42))
        self.assertNotEqual(first, bench.synthetic_vector(43))
        self.assertEqual(len(first), 1024)
        norm = sum(v * v for v in first) ** 0.5
        self.assertAlmostEqual(norm, 1.0, places=6)
        # Les 154 identifiants sont connus et distincts.
        points = bench.synthetic_points()
        self.assertEqual(len(points), 154)
        self.assertEqual(sorted(p["id"] for p in points), list(range(154)))
        self.assertEqual(points[42]["payload"]["doc_id"], "synthetic-doc-042")

    def test_the_bench_ports_collide_with_no_ci_instance(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("bench2", BENCH)
        bench = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bench)
        used = [*bench.MAIN, *bench.AUDIT, *bench.WITNESS]
        self.assertEqual(len(used), len(set(used)), "ports dupliqués dans le banc")
        # 6333/6334 et 6336/6337 sont les instances du job de verrous.
        for reserved in (6333, 6334, 6335, 6336, 6337, 16333, 16334, 16335):
            self.assertNotIn(reserved, used,
                             f"le banc réutiliserait le port {reserved}")

    # ---- BLOCKED, jamais PASS ---------------------------------------------
    def test_an_unreadable_proc_yields_blocked_and_a_nonzero_exit(self):
        """L'illisibilité est SIMULÉE : ce test doit valoir sur tout hôte.

        Version précédente : elle supposait `/proc/net/tcp` EACCES, vrai sur
        l'hôte ARM/PRoot et FAUX sur un runner Linux normal. En CI le banc
        franchissait donc la précondition et brûlait 60 s dans la suite
        unitaire avant d'échouer — `lock-install` est resté rouge quatre
        commits durant à cause de cette inversion.
        """
        import importlib.util
        from unittest.mock import patch
        spec = importlib.util.spec_from_file_location("bench_blocked", BENCH)
        bench = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bench)
        fake = Path(tempfile.mkdtemp(dir=os.environ.get("TMPDIR"))) / "qdrant"
        fake.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        fake.chmod(0o755)
        session_module = sys.modules["scripts.g1_qdrant_session"]
        with patch.object(session_module, "_proc_net_tcp_readable", return_value=False):
            with self.assertRaises(SystemExit) as caught:
                bench.check_preconditions(fake)
        self.assertIn("BLOCKED", str(caught.exception))
        self.assertIn("/proc/net/tcp", str(caught.exception))
        # Un SystemExit porteur d'un message sort avec un code NON NUL.
        self.assertNotEqual(caught.exception.code, 0)

    def test_a_missing_binary_is_blocked_on_every_host(self):
        """Précondition indépendante de l'hôte : exécutable en CI comme ici."""
        result = subprocess.run(
            [sys.executable, str(BENCH), "--qdrant-binary", "/nonexistent/qdrant"],
            cwd=REPO, env={**os.environ, "PYTHONPATH": str(REPO)},
            capture_output=True, text=True, timeout=60)
        self.assertNotEqual(result.returncode, 0)
        combined = result.stdout + result.stderr
        self.assertIn("BLOCKED", combined)
        self.assertNotIn("VERDICT : PASS", combined)

    def test_the_bench_never_reaches_the_nominal_path_from_a_unit_test(self):
        """Aucun test unitaire ne doit lancer un vrai serveur : en CI, le
        parcours nominal appartient au job d'intégration, pas à la suite.

        C'est exactement la faute qui a laissé `lock-install` rouge : le banc
        franchissait la précondition sur un runner Linux et brûlait 60 s dans
        la suite unitaire.
        """
        # Compter par l'AST les appels qui lancent REELLEMENT le banc : une
        # recherche textuelle dans son propre fichier se compte elle-meme.
        own_tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
        launches = []
        for node in ast.walk(own_tree):
            if not isinstance(node, ast.Call):
                continue
            rendered = ast.unparse(node)
            if "subprocess.run" in ast.unparse(node.func) and "BENCH" in rendered:
                launches.append(rendered)
        self.assertEqual(len(launches), 1,
                         f"un seul appel au banc est toléré depuis la suite : {launches}")
        self.assertIn("/nonexistent/qdrant", launches[0],
                      "le seul appel toléré est celui qui refuse un binaire absent")

    def test_blocked_and_fail_are_distinct_and_both_nonzero(self):
        self.assertIn('raise SystemExit(f"\\nFAIL', self.source)
        self.assertIn('raise SystemExit(f"\\nBLOCKED', self.source)

    # ---- nettoyage borné ---------------------------------------------------
    def test_cleanup_runs_even_on_failure_and_is_bounded(self):
        functions = {n.name: n for n in ast.walk(self.tree)
                     if isinstance(n, ast.FunctionDef)}
        main = functions["main"]
        # Le `finally` qui compte est celui du try EXTERNE : un try interne
        # (celui du relecteur hors module) satisfaisait l'assertion précédente
        # alors même que le nettoyage global aurait pu sauter.
        outer = [node for node in main.body if isinstance(node, ast.Try)]
        self.assertEqual(len(outer), 1, "un seul try externe attendu dans main")
        self.assertTrue(outer[0].finalbody,
                        "le try EXTERNE n'a pas de `finally` : le nettoyage sauterait")
        final = ast.unparse(ast.Module(body=outer[0].finalbody, type_ignores=[]))
        self.assertIn("shutil.rmtree(workdir", final,
                      "le workdir n'est pas supprimé dans le finally externe")
        self.assertIn("stop_server", final, "les instances ne sont pas arrêtées")
        self.assertIn("witness", final, "le témoin n'est pas arrêté")
        rendered = ast.unparse(main)
        self.assertNotIn("pkill", rendered)
        self.assertEqual(rendered.count("shutil.rmtree"), 1)

    # ---- job CI bloquant ---------------------------------------------------
    def test_the_ci_job_is_blocking_with_no_continue_on_error(self):
        self.assertIsNone(self.job.get("continue-on-error"))
        for step in self.job["steps"]:
            self.assertFalse(step.get("continue-on-error"),
                             f"étape non bloquante : {step.get('name')}")

    def test_the_ci_job_runs_on_pull_request(self):
        triggers = self.workflow.get(True) or self.workflow.get("on")
        self.assertIn("pull_request", triggers)

    def test_the_ci_job_pins_the_same_qdrant_hash_as_the_lock_job(self):
        import yaml
        lock = yaml.safe_load(
            (REPO / ".github/workflows/lock-install-x86_64-py312.yml").read_text(
                encoding="utf-8"))
        lock_env = lock["jobs"]["lock-install"]["env"]
        self.assertEqual(self.job["env"]["QDRANT_VERSION"], lock_env["QDRANT_VERSION"])
        self.assertEqual(self.job["env"]["QDRANT_ARCHIVE_SHA256"],
                         lock_env["QDRANT_ARCHIVE_SHA256"])

    def test_the_ci_job_requires_the_textual_proof_of_all_ten_properties(self):
        assertion = next(s for s in self.job["steps"]
                         if s.get("name") == "Assert the verdict is a real PASS")
        script = assertion["run"]
        self.assertIn("VERDICT : PASS", script)
        for number in range(1, 11):
            self.assertIn(f'"{number}. ', script,
                          f"la propriété {number} n'est pas exigée textuellement")

    def test_the_ci_job_starts_its_own_qdrant(self):
        """Les services d'un autre job ne sont pas disponibles ici."""
        names = [s.get("name", "") for s in self.job["steps"]]
        self.assertTrue(any("Install hash-verified Qdrant" in n for n in names))
        joined = "\n".join(s.get("run", "") for s in self.job["steps"])
        self.assertIn("sha256sum -c -", joined)

    def test_the_bench_is_git_tracked(self):
        for path in (BENCH, WORKFLOW):
            tracked = subprocess.run(["git", "ls-files", "--error-unmatch", str(path)],
                                     cwd=REPO, capture_output=True, text=True)
            self.assertEqual(tracked.returncode, 0,
                             f"{path} non suivi par git : la CI ne le verrait pas")


if __name__ == "__main__":
    unittest.main()
