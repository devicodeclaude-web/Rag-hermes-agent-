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

import yaml

REPO = Path(__file__).resolve().parent.parent
BENCH = REPO / "scripts" / "integration_g1_qdrant_session.py"
WORKFLOW = REPO / ".github" / "workflows" / "qdrant-session-integration.yml"


class IntegrationBenchContract(unittest.TestCase):
    """Le banc doit rester une PREUVE, pas une mise en scène."""

    @classmethod
    def setUpClass(cls):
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
        """Sur cet hôte `/proc/net/tcp` est EACCES : le banc DOIT refuser."""
        fake = Path(tempfile.mkdtemp(dir=os.environ.get("TMPDIR"))) / "qdrant"
        fake.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        fake.chmod(0o755)
        result = subprocess.run(
            [sys.executable, str(BENCH), "--qdrant-binary", str(fake)],
            cwd=REPO, env={**os.environ, "PYTHONPATH": str(REPO)},
            capture_output=True, text=True, timeout=120)
        self.assertNotEqual(result.returncode, 0, "un verdict non prononçable doit échouer")
        combined = result.stdout + result.stderr
        self.assertIn("BLOCKED", combined)
        self.assertNotIn("VERDICT : PASS", combined)

    def test_blocked_and_fail_are_distinct_and_both_nonzero(self):
        self.assertIn('raise SystemExit(f"\\nFAIL', self.source)
        self.assertIn('raise SystemExit(f"\\nBLOCKED', self.source)

    # ---- nettoyage borné ---------------------------------------------------
    def test_cleanup_runs_even_on_failure_and_is_bounded(self):
        functions = {n.name: n for n in ast.walk(self.tree)
                     if isinstance(n, ast.FunctionDef)}
        main = functions["main"]
        tries = [n for n in ast.walk(main) if isinstance(n, ast.Try) and n.finalbody]
        self.assertTrue(tries, "aucun `finally` : le nettoyage sauterait en cas d'échec")
        rendered = ast.unparse(main)
        # Jamais de suppression large : seulement le workdir que le banc a créé.
        self.assertIn("shutil.rmtree(workdir", rendered)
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
