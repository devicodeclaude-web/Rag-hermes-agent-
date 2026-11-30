"""CLI entrypoint for the offline reingestion driver.

Everything except the production stack builder is exercised here: trusted
document loading from a private file, receipt reading from a private file,
secrets taken from the environment (never argv, never logged), the orchestration
call, a log-safe summary, and exit codes. The real embedder/tokenizer path is
operator-side (GPU host) and is substituted here by an injected builder.
"""
import io
import json
import os
import stat
import tempfile
import unittest
import uuid
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from rag_hermes.canonical_registry import CanonicalDocumentRegistry
from rag_hermes.ingestion import Document
from rag_hermes.original_ingestion import OriginalIngestionCoordinator
from rag_hermes.qdrant_repository import QdrantChunkRepository
from scripts.migrate_reingest import (
    _read_private_file, load_trusted_documents, main,
)
from tests import test_canonical_intent_writer as intent_writer_tests
from tests.test_operator_generation_receipt import (
    APPROVED_FIXTURE_SHA256, COLLECTION, GENERATION, ORIGIN,
)
from tests.test_original_ingestion_confirmation import IngestionClient


def _doc_record(document_id="doc", content="one two three four", tenant_id="alpha",
                visibility="private", owner_id="alice", classification=1,
                doc_version=1, source_uri="file:///doc", acl_version=1):
    return {
        "document_id": document_id, "content": content, "tenant_id": tenant_id,
        "visibility": visibility, "owner_id": owner_id, "allowed_groups": [],
        "allowed_users": [], "classification": classification,
        "doc_version": doc_version, "source_uri": source_uri,
        "acl_version": acl_version,
    }


class PrivateFileReadTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.parent = Path(temp.name) / "private"
        self.parent.mkdir(mode=0o700)
        self.path = self.parent / "data.bin"
        self.outer = Path(temp.name)

    def test_reads_private_file_bytes(self):
        self.path.write_bytes(b"payload")
        os.chmod(self.path, 0o600)
        self.assertEqual(_read_private_file(self.path, max_bytes=64), b"payload")

    def test_oversized_file_refused(self):
        self.path.write_bytes(b"x" * 100)
        os.chmod(self.path, 0o600)
        with self.assertRaises(ValueError):
            _read_private_file(self.path, max_bytes=16)

    def test_symlinked_file_refused(self):
        real = self.parent / "real.bin"
        real.write_bytes(b"payload")
        os.chmod(real, 0o600)
        link = self.parent / "link.bin"
        link.symlink_to(real)
        with self.assertRaises(ValueError):
            _read_private_file(link, max_bytes=64)

    def test_group_or_world_accessible_file_refused(self):
        self.path.write_bytes(b"payload")
        os.chmod(self.path, 0o644)
        with self.assertRaises(ValueError):
            _read_private_file(self.path, max_bytes=64)

    def test_relative_path_refused(self):
        with self.assertRaises(ValueError):
            _read_private_file(Path("data.bin"), max_bytes=64)

    def test_missing_file_refused(self):
        with self.assertRaises(ValueError):
            _read_private_file(self.parent / "absent.bin", max_bytes=64)


class LoadTrustedDocumentsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.parent = Path(temp.name) / "corpus"
        self.parent.mkdir(mode=0o700)
        self.path = self.parent / "documents.jsonl"

    def write(self, records):
        self.path.write_text("\n".join(json.dumps(r) for r in records) + "\n")
        os.chmod(self.path, 0o600)

    def test_loads_exact_documents_in_order(self):
        self.write([_doc_record("doc"), _doc_record("doc2", content="five six")])
        docs = load_trusted_documents(self.path)
        self.assertEqual([d.document_id for d in docs], ["doc", "doc2"])
        self.assertTrue(all(type(d) is Document for d in docs))
        self.assertEqual(docs[0].allowed_groups, ())
        self.assertEqual(docs[0].classification, 1)

    def test_empty_file_refused(self):
        self.write([])
        with self.assertRaises(ValueError):
            load_trusted_documents(self.path)

    def test_duplicate_document_id_refused(self):
        self.write([_doc_record("doc"), _doc_record("doc")])
        with self.assertRaisesRegex(ValueError, "duplicate"):
            load_trusted_documents(self.path)

    def test_unknown_key_refused(self):
        record = _doc_record("doc")
        record["unexpected"] = "x"
        self.write([record])
        with self.assertRaises(ValueError):
            load_trusted_documents(self.path)

    def test_missing_key_refused(self):
        record = _doc_record("doc")
        del record["owner_id"]
        self.write([record])
        with self.assertRaises(ValueError):
            load_trusted_documents(self.path)

    def test_wrong_scalar_type_refused(self):
        record = _doc_record("doc")
        record["classification"] = "1"  # string, not int
        self.write([record])
        with self.assertRaises(ValueError):
            load_trusted_documents(self.path)

    def test_boolean_for_integer_refused(self):
        record = _doc_record("doc")
        record["classification"] = True  # bool is not an exact int here
        self.write([record])
        with self.assertRaises(ValueError):
            load_trusted_documents(self.path)

    def test_non_string_group_element_refused(self):
        record = _doc_record("doc")
        record["allowed_groups"] = ["ok", 7]
        self.write([record])
        with self.assertRaises(ValueError):
            load_trusted_documents(self.path)


class MainCliTests(unittest.TestCase):
    def setUp(self):
        intent_writer_tests.IntentWriterTests.setUp(self)
        self.client = IngestionClient()
        self.repository = QdrantChunkRepository(
            self.client, collection=COLLECTION, embed=lambda _: [1.0],
            lock_dir=self.root, lock_timeout=0.2,
        )
        self.coordinator = OriginalIngestionCoordinator(
            self.registry, self.repository, chunker=self.chunker)

        corpus_dir = self.root / "corpus"
        corpus_dir.mkdir(mode=0o700)
        self.documents_path = corpus_dir / "documents.jsonl"
        self.documents_path.write_text(
            json.dumps(_doc_record("doc")) + "\n"
            + json.dumps(_doc_record("doc2", content="five six seven eight",
                                     source_uri="file:///doc2")) + "\n")
        os.chmod(self.documents_path, 0o600)

        self.receipt_path = corpus_dir / "receipt.json"
        self.receipt_path.write_bytes(json.dumps({
            "receipt_version": 1, "qdrant_origin": ORIGIN,
            "collection": COLLECTION, "generation_uuid": GENERATION,
        }, sort_keys=True, separators=(",", ":")).encode())
        os.chmod(self.receipt_path, 0o600)

        self.builder_calls = []

        def build_coordinator(**kwargs):
            self.builder_calls.append(kwargs)
            return self.coordinator

        self.build_coordinator = build_coordinator

    def run_main(self, extra_env=None, argv_extra=None):
        env = {"RAG_QDRANT_ADMIN_API_KEY": "fixture-admin",
               "RAG_QDRANT_OPERATOR_RECEIPT_SHA256": APPROVED_FIXTURE_SHA256}
        if extra_env is not None:
            env = {**env, **extra_env}
        argv = ["--url", ORIGIN, "--collection", COLLECTION,
                "--generation-uuid", GENERATION,
                "--documents", str(self.documents_path),
                "--receipt-file", str(self.receipt_path),
                "--lock-dir", str(self.root),
                "--store-dir", str(self.root),
                "--tokenizer-lock", str(self.lock_path),
                "--tokenizer-file", str(self.tokenizer_path)]
        if argv_extra:
            argv += argv_extra
        out = io.StringIO()
        with patch.dict(os.environ, env, clear=False), redirect_stdout(out):
            code = main(argv, build_coordinator=self.build_coordinator)
        return code, out.getvalue()

    def test_happy_path_reingests_and_prints_log_safe_summary(self):
        code, output = self.run_main()
        self.assertEqual(code, 0)
        reader = CanonicalDocumentRegistry(self.root)
        self.assertEqual(reader.source("doc").document_id, "doc")
        self.assertEqual(reader.source("doc2").document_id, "doc2")
        # The summary never leaks document text, URIs, the admin key or the SHA.
        self.assertNotIn("five six seven eight", output)
        self.assertNotIn("file:///doc2", output)
        self.assertNotIn("fixture-admin", output)
        self.assertNotIn(APPROVED_FIXTURE_SHA256, output)
        self.assertIn("\"migrated\": 2", output)

    def test_admin_key_is_passed_to_builder_from_env_not_argv(self):
        self.run_main()
        self.assertEqual(self.builder_calls[-1]["admin_api_key"], "fixture-admin")
        self.assertEqual(self.builder_calls[-1]["url"], ORIGIN)

    def test_missing_receipt_sha_env_fails_without_building_or_writing(self):
        code, output = self.run_main(extra_env={"RAG_QDRANT_OPERATOR_RECEIPT_SHA256": ""})
        self.assertEqual(code, 2)
        self.assertEqual(self.builder_calls, [])
        self.assertFalse(self.registry.path.exists())

    def test_receipt_mismatch_exits_nonzero_without_leaking(self):
        self.receipt_path.write_bytes(b"tampered receipt bytes")
        os.chmod(self.receipt_path, 0o600)
        code, output = self.run_main()
        self.assertEqual(code, 2)
        self.assertNotIn("tampered", output)
        self.assertFalse(self.registry.path.exists())


@unittest.skipUnless(os.environ.get("QDRANT_INTEGRATION_URL"),
                     "Qdrant integration URL absent")
class MainCliIntegrationTests(unittest.TestCase):
    def setUp(self):
        intent_writer_tests.IntentWriterTests.setUp(self)
        from rag_hermes.qdrant_provision import provision_new_generation_collection
        from rag_hermes.qdrant_rest import QdrantRestClient

        self.client = QdrantRestClient(os.environ["QDRANT_INTEGRATION_URL"], timeout=120)
        self.collection = "issue71_cli_" + uuid.uuid4().hex
        spec = json.loads(
            (Path(__file__).resolve().parents[1] / "qdrant/payload-indexes.json").read_text())
        candidate = provision_new_generation_collection(
            self.client, collection=self.collection, vector_size=1, specification=spec)
        self.addCleanup(self._drop)
        self.receipt_bytes = candidate.receipt_bytes
        self.approved = candidate.receipt_sha256
        self.generation_uuid = json.loads(self.receipt_bytes)["generation_uuid"]

        corpus = self.root / "corpus"
        corpus.mkdir(mode=0o700)
        self.documents_path = corpus / "documents.jsonl"
        self.documents_path.write_text(
            json.dumps(_doc_record("doc")) + "\n"
            + json.dumps(_doc_record("doc2", content="five six seven eight",
                                     source_uri="file:///doc2")) + "\n")
        os.chmod(self.documents_path, 0o600)
        self.receipt_path = corpus / "receipt.json"
        self.receipt_path.write_bytes(self.receipt_bytes)
        os.chmod(self.receipt_path, 0o600)

        chunker, repository = self.chunker, QdrantChunkRepository(
            self.client, collection=self.collection, embed=lambda _: [1.0],
            lock_dir=self.root, lock_timeout=5.0)
        registry = self.registry

        def build_coordinator(**kwargs):
            return OriginalIngestionCoordinator(registry, repository, chunker=chunker)

        self.build_coordinator = build_coordinator

    def _drop(self):
        if self.client.collection_exists(self.collection):
            self.client.delete_collection(self.collection)

    def test_cli_drives_reingestion_against_real_qdrant(self):
        argv = ["--url", os.environ["QDRANT_INTEGRATION_URL"],
                "--collection", self.collection,
                "--generation-uuid", self.generation_uuid,
                "--documents", str(self.documents_path),
                "--receipt-file", str(self.receipt_path),
                "--lock-dir", str(self.root), "--store-dir", str(self.root),
                "--tokenizer-lock", str(self.lock_path),
                "--tokenizer-file", str(self.tokenizer_path)]
        env = {"RAG_QDRANT_ADMIN_API_KEY": "",
               "RAG_QDRANT_OPERATOR_RECEIPT_SHA256": self.approved}
        out = io.StringIO()
        with patch.dict(os.environ, env, clear=False), redirect_stdout(out):
            code = main(argv, build_coordinator=self.build_coordinator)
        self.assertEqual(code, 0)
        reader = CanonicalDocumentRegistry(self.root)
        self.assertEqual(reader.source("doc").document_id, "doc")
        self.assertEqual(reader.source("doc2").document_id, "doc2")
        self.assertGreaterEqual(self.client.get_collection(self.collection)["points_count"], 2)


if __name__ == "__main__":
    unittest.main()
