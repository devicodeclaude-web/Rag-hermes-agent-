"""Contrat CPU du script de session GPU `scripts/runpod_g1.sh`.

Ces tests ne lancent AUCUN GPU, aucun pod, aucun Qdrant et aucun appel modèle.
Ils vérifient ce qui est vérifiable hors ligne : la syntaxe du script, son refus
fail-closed hors dépôt ou sur une phase inconnue, l'accord entre ses constantes
et les artefacts versionnés (verrou Qdrant, manifeste G1), et l'absence de tout
chemin capable de lancer une campagne G1 complète ou de détruire une collection.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/runpod_g1.sh"
LOCK = ROOT / "qdrant/runtime.lock.json"
MANIFEST = ROOT / "manifests/gpu/g1-human-154.json"


def run_script(*arguments, cwd=None):
    return subprocess.run(
        ["bash", str(SCRIPT), *arguments],
        cwd=str(cwd or ROOT), capture_output=True, text=True,
        env={**os.environ, "RAG_G1_SESSION_NO_NETWORK": "1"},
    )


class ScriptShape(unittest.TestCase):
    def test_the_script_is_tracked_and_syntactically_valid(self):
        tracked = subprocess.run(
            ["git", "ls-files", "--error-unmatch", "scripts/runpod_g1.sh"],
            cwd=str(ROOT), capture_output=True, text=True,
        )
        self.assertEqual(tracked.returncode, 0, tracked.stderr)
        syntax = subprocess.run(["bash", "-n", str(SCRIPT)],
                                capture_output=True, text=True)
        self.assertEqual(syntax.returncode, 0, syntax.stderr)

    def test_it_refuses_an_unknown_phase(self):
        result = run_script("campagne-complete")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("phase", (result.stderr + result.stdout).lower())

    def test_without_a_phase_it_prints_the_phase_list_and_fails(self):
        result = run_script()
        self.assertNotEqual(result.returncode, 0)
        for phase in ("preflight", "qdrant", "deps", "index", "audit", "stop"):
            self.assertIn(phase, result.stderr + result.stdout)

    def test_every_documented_phase_is_actually_dispatched(self):
        body = SCRIPT.read_text(encoding="utf-8")
        for phase in ("preflight", "qdrant", "deps", "index", "audit", "stop"):
            self.assertRegex(
                body, rf"(?m)^\s*{phase}\)", f"phase {phase!r} annoncée mais non branchée",
            )


class FailsClosedOutsideTheRepository(unittest.TestCase):
    def test_preflight_refuses_to_run_outside_a_git_clone(self):
        import tempfile
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR", "/tmp")) as work:
            result = run_script("preflight", cwd=Path(work))
            self.assertNotEqual(result.returncode, 0)


class ConstantsAgreeWithTrackedArtifacts(unittest.TestCase):
    """Un chiffre écrit à la main dans le script est un piège : on le compare."""

    def setUp(self):
        self.body = SCRIPT.read_text(encoding="utf-8")
        self.lock = json.loads(LOCK.read_text(encoding="utf-8"))
        self.manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))

    def test_the_x86_64_qdrant_digest_comes_from_the_runtime_lock(self):
        archives = self.lock["qdrant"]["archives"]
        expected = archives["x86_64-unknown-linux-musl"]
        self.assertRegex(expected["sha256"], r"^[0-9a-f]{64}$")
        self.assertIn(expected["sha256"], self.body)
        self.assertIn(expected["url"], self.body)

    def test_the_lock_keeps_its_aarch64_entry_and_its_version(self):
        qdrant = self.lock["qdrant"]
        self.assertEqual(qdrant["version"], self.manifest["qdrant"]["version"])
        self.assertIn("aarch64-unknown-linux-musl", qdrant["archives"])
        # Compatibilité : les consommateurs existants lisent ces clés à plat.
        self.assertEqual(qdrant["architecture"], "aarch64-unknown-linux-musl")
        self.assertEqual(
            qdrant["archive_sha256"],
            qdrant["archives"]["aarch64-unknown-linux-musl"]["sha256"],
        )

    def test_the_target_collection_and_manifest_are_read_not_retyped(self):
        self.assertIn("manifests/gpu/g1-human-154.json", self.body)
        self.assertNotIn(self.manifest["qdrant"]["collection"], self.body)

    def test_the_declared_vram_split_matches_the_measured_receipt(self):
        """La fraction vLLM annoncée dans la prose du script est celle appliquée."""
        declared = re.findall(r"RAG_G1_VLLM_MEMORY_FRACTION:=([0-9.]+)", self.body)
        self.assertEqual(len(declared), 1, "fraction vLLM absente ou dupliquée")
        quoted = re.findall(r"fraction vLLM par defaut ([0-9.]+)", self.body)
        self.assertEqual(quoted, declared,
                         "la prose du script et la valeur appliquée divergent")
        self.assertLessEqual(float(declared[0]), 0.75)


class HardwarePreflight(unittest.TestCase):
    """Le prévol ne doit pas annoncer OK sans GPU conforme au manifeste."""

    def test_requires_an_observed_gpu_instead_of_printing_a_warning(self):
        from scripts.check_g1_preflight_hardware import check_hardware
        from unittest.mock import patch

        with patch("scripts.check_g1_preflight_hardware.subprocess.run") as probe:
            probe.side_effect = FileNotFoundError("nvidia-smi")
            with self.assertRaisesRegex(ValueError, "nvidia-smi"):
                check_hardware(MANIFEST)
        self.assertIn("scripts/check_g1_preflight_hardware.py", SCRIPT.read_text())

    def test_rejects_wrong_model_low_memory_and_extra_gpu(self):
        from scripts.check_g1_preflight_hardware import check_hardware
        from unittest.mock import patch

        for observation in (
            "NVIDIA L40, 45400\n", "NVIDIA A40, 39000\n",
            "NVIDIA A40, 45400\nNVIDIA A40, 45400\n",
            "NVIDIA A40, not-a-number\n", "",
        ):
            with self.subTest(observation=observation):
                with patch("scripts.check_g1_preflight_hardware.subprocess.run") as probe:
                    probe.return_value.stdout = observation
                    with self.assertRaises(ValueError):
                        check_hardware(MANIFEST)

    def test_accepts_a_single_a40_over_the_manifest_minimum(self):
        from scripts.check_g1_preflight_hardware import check_hardware
        from unittest.mock import patch

        with patch("scripts.check_g1_preflight_hardware.subprocess.run") as probe:
            probe.return_value.stdout = "NVIDIA A40, 45400\n"
            observed = check_hardware(MANIFEST)
        self.assertEqual(observed["gpu_model"], "NVIDIA A40")
        self.assertEqual(observed["gpu_count"], 1)

    def test_no_network_phase_bypasses_the_hardware_gate(self):
        """Simule x86_64/Python 3.12 : la sonde GPU précède le réseau."""
        import shlex
        import sys
        import tempfile

        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as directory:
            bin_dir = Path(directory)
            scripts = {
                "uname": "#!/bin/sh\nprintf 'x86_64\\n'\n",
                "python3.12": (
                    "#!/bin/sh\n"
                    "if [ \"$1\" = '-V' ]; then printf 'Python 3.12.3\\n'; "
                    f"else exec {shlex.quote(sys.executable)} \"$@\"; fi\n"
                ),
                "nvidia-smi": "#!/bin/sh\nexit 1\n",
            }
            for name, body in scripts.items():
                path = bin_dir / name
                path.write_text(body, encoding="utf-8")
                path.chmod(0o755)
            env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}",
                   "RAG_G1_SESSION_NO_NETWORK": "1", "RAG_G1_CONFIRM_INDEX": "oui"}
            for phase in ("qdrant", "deps", "audit", "index"):
                with self.subTest(phase=phase):
                    result = subprocess.run(
                        ["bash", str(SCRIPT), phase], cwd=ROOT, env=env,
                        capture_output=True, text=True,
                    )
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("nvidia-smi", result.stderr)
                    self.assertNotIn("phase reseau desactivee", result.stderr)


class NoDangerousPath(unittest.TestCase):
    def setUp(self):
        self.body = SCRIPT.read_text(encoding="utf-8")

    def test_it_cannot_launch_a_full_g1_campaign(self):
        for forbidden in ("run_g1_campaign_with_receipt", "run_g1_campaign.py"):
            self.assertNotIn(forbidden, self.body,
                             "une campagne G1 complète doit rester hors de ce script")

    def test_it_never_deletes_a_collection_nor_the_clone(self):
        self.assertNotIn("delete_collection", self.body)
        self.assertNotIn("DELETE", self.body)
        self.assertNotRegex(self.body, r"rm -rf\s+[\"']?\$?\{?(ROOT|PWD|REPO)")

    def test_the_index_phase_requires_an_explicit_confirmation(self):
        """La seule phase qui MUTE Qdrant ne doit pas partir sur une faute de frappe."""
        self.assertIn("RAG_G1_CONFIRM_INDEX", self.body)
        result = run_script("index")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("RAG_G1_CONFIRM_INDEX", result.stderr + result.stdout)


if __name__ == "__main__":
    unittest.main()
