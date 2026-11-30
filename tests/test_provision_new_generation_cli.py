"""A candidate exported on this host is NOT independent operator custody."""
from __future__ import annotations

from contextlib import redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
import uuid
from unittest.mock import patch

from scripts.provision_new_generation import export_new_generation_candidate, main
from rag_hermes.qdrant_provision import QdrantProvisionError
from rag_hermes.qdrant_rest import QdrantRestClient
from tests.test_operator_generation_provisioning import GenerationClient
from tests.test_qdrant_provision import SPECIFICATION


class NewGenerationCliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.parent = Path(self.temp.name) / "private"
        self.parent.mkdir(mode=0o700)
        self.output = self.parent / "candidate.json"
        self.client = GenerationClient()

    def export(self, output=None):
        return export_new_generation_candidate(
            self.client, collection="physical", vector_size=4,
            specification=SPECIFICATION, output_path=output or self.output,
        )

    def test_new_collection_exports_exact_candidate_bytes_in_private_file(self):
        digest = self.export()
        content = self.output.read_bytes()
        self.assertEqual(hashlib.sha256(content).hexdigest(), digest)
        self.assertEqual(json.loads(content)["generation_uuid"], self.client.generation)
        self.assertEqual(self.output.stat().st_mode & 0o777, 0o600)
        self.assertEqual(sum(c[0] == "create_collection" for c in self.client.calls), 1)

    def test_existing_output_refused_before_any_network_and_not_overwritten(self):
        self.output.write_bytes(b"original")
        with self.assertRaises(ValueError):
            self.export()
        self.assertEqual(self.output.read_bytes(), b"original")
        self.assertEqual(self.client.calls, [])

    def test_public_or_symlink_directory_refused_before_network(self):
        self.parent.chmod(0o755)
        with self.assertRaises(ValueError):
            self.export()
        self.assertEqual(self.client.calls, [])
        self.parent.chmod(0o700)
        link = Path(self.temp.name) / "link"
        link.symlink_to(self.parent, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.export(link / "candidate.json")
        self.assertEqual(self.client.calls, [])

    def test_repo_output_refused_even_if_directory_is_private(self):
        repo = Path(__file__).resolve().parents[1]
        with self.assertRaises(ValueError):
            self.export(repo / "candidate.json")
        self.assertEqual(self.client.calls, [])

    def test_symlinked_ancestor_refused_before_network(self):
        ancestor = Path(self.temp.name) / "ancestor-link"
        ancestor.symlink_to(self.parent, target_is_directory=True)
        nested = self.parent / "nested"
        nested.mkdir(mode=0o700)
        with self.assertRaises(ValueError):
            self.export(ancestor / "nested" / "candidate.json")
        self.assertEqual(self.client.calls, [])

    def test_failed_provision_does_not_export_or_retry_existing_collection(self):
        self.client.create_result = False  # server may still have created it
        with self.assertRaises(Exception):
            self.export()
        self.assertTrue(self.client.exists)
        self.assertFalse(self.output.exists())
        self.assertEqual(sum(c[0] == "create_collection" for c in self.client.calls), 1)

    def test_output_created_during_provision_is_not_overwritten(self):
        create = self.client.create_collection
        def race(*args, **kwargs):
            result = create(*args, **kwargs)
            self.output.write_bytes(b"concurrent file")
            return result
        self.client.create_collection = race
        with self.assertRaisesRegex(RuntimeError, "inspect before retry"):
            self.export()
        self.assertEqual(self.output.read_bytes(), b"concurrent file")
        self.assertEqual(sum(c[0] == "create_collection" for c in self.client.calls), 1)

    def test_failed_durability_after_creation_leaves_candidate_uncertain(self):
        with patch("scripts.provision_new_generation.os.fsync", side_effect=OSError("disk failure")):
            with self.assertRaisesRegex(RuntimeError, "export uncertain"):
                self.export()
        self.assertTrue(self.output.exists())
        self.assertEqual(sum(c[0] == "create_collection" for c in self.client.calls), 1)

    def test_script_reads_admin_key_from_environment_not_argv(self):
        with patch("scripts.provision_new_generation.QdrantRestClient", return_value=self.client) as factory:
            with patch("scripts.provision_new_generation._read_spec", return_value=SPECIFICATION):
                with patch.dict(os.environ, {"RAG_QDRANT_ADMIN_API_KEY": "fixture-admin"}):
                    output = io.StringIO()
                    with redirect_stdout(output):
                        self.assertEqual(main([
                            "--url", "https://qdrant.example", "--collection", "physical",
                            "--vector-size", "4", "--candidate-output", str(self.output),
                        ]), 0)
        factory.assert_called_once_with("https://qdrant.example", timeout=120, api_key="fixture-admin")
        self.assertTrue(self.output.exists())
        self.assertNotIn("fixture-admin", output.getvalue())
        self.assertNotIn("generation_uuid", output.getvalue())

    @unittest.skipUnless(os.environ.get("QDRANT_INTEGRATION_URL"), "Qdrant integration URL absent")
    def test_real_qdrant_new_generation_and_existing_collection_refusal(self):
        client = QdrantRestClient(os.environ["QDRANT_INTEGRATION_URL"], timeout=120)
        collection = "issue71_candidate_" + uuid.uuid4().hex
        spec = json.loads((Path(__file__).resolve().parents[1] / "qdrant/payload-indexes.json").read_text())
        try:
            digest = export_new_generation_candidate(
                client, collection=collection, vector_size=4,
                specification=spec, output_path=self.output,
            )
            receipt = json.loads(self.output.read_bytes())
            self.assertEqual(hashlib.sha256(self.output.read_bytes()).hexdigest(), digest)
            self.assertEqual(receipt["collection"], collection)
            self.assertEqual(
                client.get_collection(collection)["config"]["metadata"]["hermes_generation_uuid"],
                receipt["generation_uuid"],
            )
            with self.assertRaises(QdrantProvisionError):
                export_new_generation_candidate(
                    client, collection=collection, vector_size=4,
                    specification=spec, output_path=self.parent / "second.json",
                )
            self.assertFalse((self.parent / "second.json").exists())
        finally:
            if client.collection_exists(collection):
                client.delete_collection(collection)


if __name__ == "__main__":
    unittest.main()