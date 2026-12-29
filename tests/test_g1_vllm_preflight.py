"""CPU-only preflight: neither vLLM nor a model endpoint is contacted."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scripts.g1_vllm_preflight import build_plan

ROOT = Path(__file__).resolve().parents[1]
G1 = ROOT / "manifests/gpu/g1-human-154.json"


class G1VllmPreflightTests(unittest.TestCase):
    # Valeur arbitraire de test : aucune fraction VRAM n'est approuvée pour G1,
    # et 0.85 (14B/RTX 6000 Ada, G0) ne doit pas servir d'exemple par défaut.
    ARBITRARY = "0.55"

    def test_plan_uses_g1_checkpoint_alias_and_loopback_with_explicit_vram_parameter(self):
        manifest = json.loads(G1.read_text(encoding="utf-8"))
        plan = build_plan(manifest, gpu_memory_utilization=self.ARBITRARY)
        self.assertEqual(plan["argv"], [
            "vllm", "serve", "Qwen/Qwen2.5-7B-Instruct",
            "--revision", "a09a35458c702b33eeacc393d103063234e8bc28",
            "--tokenizer-revision", manifest["generator"]["revision"],
            "--served-model-name", "qwen2.5-7b-instruct",
            "--host", "127.0.0.1", "--port", "8000",
            "--gpu-memory-utilization", self.ARBITRARY,
        ])
        self.assertEqual(plan["expected_models_id"], "qwen2.5-7b-instruct")
        self.assertEqual(plan["minimum_vram_gib_documentary"], 40)
        self.assertEqual(plan["gpu_memory_utilization_requested"], self.ARBITRARY)
        self.assertEqual(plan["client_max_tokens"], 512)
        self.assertEqual(plan["client_timeout_seconds"], 60.0)
        self.assertFalse(plan["checkpoint_verified"])
        self.assertFalse(plan["gpu_budget_applied_verified"])

    def test_the_artifact_itself_declares_the_fraction_unapproved(self):
        """La prose du doc ne voyage pas : le consommateur lit le JSON."""
        manifest = json.loads(G1.read_text(encoding="utf-8"))
        plan = build_plan(manifest, gpu_memory_utilization=self.ARBITRARY)
        self.assertIs(plan["gpu_memory_utilization_approved"], False)

    def test_14b_candidate_is_not_the_g1_model(self):
        manifest = json.loads(G1.read_text(encoding="utf-8"))
        manifest["generator"]["repo_id"] = "Qwen/Qwen2.5-14B-Instruct"
        with self.assertRaisesRegex(ValueError, "G1 generator"):
            build_plan(manifest, gpu_memory_utilization=self.ARBITRARY)

    def test_literal_zero_point_seventy_is_preserved_without_approval(self):
        manifest = json.loads(G1.read_text(encoding="utf-8"))
        plan = build_plan(manifest, gpu_memory_utilization="0.70")
        self.assertEqual(plan["argv"][-1], "0.70")
        self.assertEqual(plan["gpu_memory_utilization_requested"], "0.70")
        self.assertFalse(plan["gpu_budget_applied_verified"])

    def test_bool_or_float_lookalikes_cannot_pass_strict_manifest_contract(self):
        manifest = json.loads(G1.read_text(encoding="utf-8"))
        for field, value in (("gpu_count", True), ("minimum_vram_gib", 40.0)):
            with self.subTest(field=field):
                changed = json.loads(json.dumps(manifest))
                changed["hardware"][field] = value
                with self.assertRaises(ValueError):
                    build_plan(changed, gpu_memory_utilization=self.ARBITRARY)
        changed = json.loads(json.dumps(manifest))
        changed["generator"]["decoding"]["temperature"] = False
        with self.assertRaises(ValueError):
            build_plan(changed, gpu_memory_utilization=self.ARBITRARY)

    def test_an_extra_manifest_key_the_plan_would_silently_drop_is_refused(self):
        """Un argv muet sur --max-model-len contredirait le manifeste épinglé."""
        for section, key, value in (("generator", "max_model_len", 8192),
                                    ("generator", "dtype", "bfloat16"),
                                    ("hardware", "gpu_model_variant", "PCIe")):
            with self.subTest(section=section, key=key):
                changed = json.loads(G1.read_text(encoding="utf-8"))
                changed[section][key] = value
                with self.assertRaises(ValueError):
                    build_plan(changed, gpu_memory_utilization=self.ARBITRARY)

    def test_vram_parameter_must_be_explicit_and_bounded(self):
        manifest = json.loads(G1.read_text(encoding="utf-8"))
        for value in (None, "0", "1", "NaN", "-0.1", "abc"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "utilization"):
                build_plan(manifest, gpu_memory_utilization=value)

    def test_a_non_mapping_manifest_is_a_typed_refusal_not_an_attribute_error(self):
        for payload in ([], None, "g1", 3, [{"job_id": "g1-rag-human-154-intermediate-v2"}]):
            with self.subTest(payload=payload):
                with self.assertRaisesRegex(ValueError, "manifest"):
                    build_plan(payload, gpu_memory_utilization=self.ARBITRARY)

    def test_client_decoding_mismatch_blocks_plan(self):
        manifest = json.loads(G1.read_text(encoding="utf-8"))
        manifest["generator"]["decoding"]["max_tokens"] = 1024
        with self.assertRaisesRegex(ValueError, "client decoding"):
            build_plan(manifest, gpu_memory_utilization=self.ARBITRARY)

    def test_g0_manifest_cannot_be_used_as_g1_even_with_the_same_model(self):
        manifest = json.loads((ROOT / "manifests/gpu/g0-closed-book-human-154.json").read_text(encoding="utf-8"))
        manifest["hardware"] = {"gpu_model": "NVIDIA A40", "gpu_count": 1,
                                "minimum_vram_gib": 40}
        with self.assertRaisesRegex(ValueError, "G1 manifest"):
            build_plan(manifest, gpu_memory_utilization=self.ARBITRARY)

    def test_cli_refuses_cleanly_without_a_traceback(self):
        completed = subprocess.run(
            [sys.executable, "-m", "scripts.g1_vllm_preflight",
             "--gpu-memory-utilization", "1.0"],
            cwd=ROOT, capture_output=True, text=True, timeout=5,
        )
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(completed.stdout, "")
        self.assertNotIn("Traceback", completed.stderr)
        self.assertIn("utilization", completed.stderr)

    def _sandbox_cli(self, manifest_bytes, tmp):
        """Copie isolée : le manifeste est hors de portée des tests du dépôt."""
        sandbox = Path(tmp) / "clone"
        (sandbox / "manifests/gpu").mkdir(parents=True)
        (sandbox / "scripts").mkdir()
        (sandbox / "scripts/g1_vllm_preflight.py").write_bytes(
            (ROOT / "scripts/g1_vllm_preflight.py").read_bytes())
        (sandbox / "manifests/gpu/g1-human-154.json").write_bytes(manifest_bytes)
        return subprocess.run(
            [sys.executable, "-m", "scripts.g1_vllm_preflight",
             "--gpu-memory-utilization", self.ARBITRARY],
            cwd=sandbox, capture_output=True, text=True, timeout=30,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )

    def test_cli_refuses_a_json_array_manifest_without_leaking_a_traceback(self):
        """Un manifeste non-objet ne doit pas remonter d'AttributeError brute."""
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            completed = self._sandbox_cli(b"[]", tmp)
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(completed.stdout, "")
        self.assertNotIn("Traceback", completed.stderr)
        self.assertNotIn("AttributeError", completed.stderr)
        # Marqueur POSITIF : sans lui, un ModuleNotFoundError satisferait
        # les quatre négations ci-dessus et le test passerait à vide.
        self.assertIn("prevol vLLM G1 refuse", completed.stderr)
        self.assertIn("manifest", completed.stderr)

    def test_cli_refuses_a_deeply_nested_manifest_without_leaking_a_traceback(self):
        """`json.loads` lève RecursionError, hors de la famille ValueError."""
        depth = 16000
        payload = ("[" * depth + "]" * depth).encode("ascii")
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            completed = self._sandbox_cli(payload, tmp)
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(completed.stdout, "")
        self.assertNotIn("Traceback", completed.stderr)
        self.assertIn("prevol vLLM G1 refuse", completed.stderr)

    def test_refusal_names_the_offending_manifest_keys(self):
        """Un opérateur ne doit pas avoir à diff-er le manifeste à la main."""
        changed = json.loads(G1.read_text(encoding="utf-8"))
        changed["generator"]["checkpoint_sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "checkpoint_sha256"):
            build_plan(changed, gpu_memory_utilization=self.ARBITRARY)
        changed = json.loads(G1.read_text(encoding="utf-8"))
        del changed["hardware"]["gpu_count"]
        with self.assertRaisesRegex(ValueError, "gpu_count"):
            build_plan(changed, gpu_memory_utilization=self.ARBITRARY)

    def test_cli_prints_plan_without_starting_a_server(self):
        completed = subprocess.run(
            [sys.executable, "-m", "scripts.g1_vllm_preflight",
             "--gpu-memory-utilization", self.ARBITRARY],
            cwd=ROOT, capture_output=True, text=True, timeout=5,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        plan = json.loads(completed.stdout)
        self.assertEqual(plan["argv"][0:3], ["vllm", "serve", "Qwen/Qwen2.5-7B-Instruct"])
        self.assertFalse(plan["checkpoint_verified"])


if __name__ == "__main__":
    unittest.main()
