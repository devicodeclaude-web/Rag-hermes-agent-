"""Offline reingestion driver over the REAL coordinator (fake Qdrant client).

The driver adds only orchestration guards; the canonical/document/Qdrant safety
lives in the coordinator exercised here. The fixture pin is SIMULATED, never
operator custody, exactly as in the confirmation suite.
"""
import json
import os
import unittest
import uuid
from unittest.mock import patch

from rag_hermes.canonical_registry import CanonicalDocumentRegistry
from rag_hermes.ingestion import Document
from rag_hermes.original_ingestion import (
    OriginalIngestionCoordinator, OriginalIngestionUncertain,
)
from rag_hermes.qdrant_repository import QdrantChunkRepository
from rag_hermes.reingest_migration import migrate_documents
from tests import test_canonical_intent_writer as intent_writer_tests
from tests.test_operator_generation_receipt import (
    APPROVED_FIXTURE_SHA256, COLLECTION, GENERATION, ORIGIN,
)
from tests.test_original_ingestion_confirmation import IngestionClient


class ReingestMigrationTests(unittest.TestCase):
    def setUp(self):
        intent_writer_tests.IntentWriterTests.setUp(self)
        self.client = IngestionClient()
        self.repository = QdrantChunkRepository(
            self.client, collection=COLLECTION, embed=lambda _: [1.0],
            lock_dir=self.root, lock_timeout=0.2,
        )
        self.generation = {"qdrant_origin": ORIGIN, "collection": COLLECTION,
                           "generation_uuid": GENERATION,
                           "operator_receipt_sha256": APPROVED_FIXTURE_SHA256}
        self.receipt = json.dumps({
            "receipt_version": 1, "qdrant_origin": ORIGIN,
            "collection": COLLECTION, "generation_uuid": GENERATION,
        }, sort_keys=True, separators=(",", ":")).encode()
        self.writer = OriginalIngestionCoordinator(
            self.registry, self.repository, chunker=self.chunker)

    def second_document(self):
        return Document("doc2", "five six seven eight", "alpha", "private",
                        "alice", (), (), 1, 1, "file:///doc2", 1)

    def migrate(self, documents):
        return migrate_documents(
            self.writer, documents, generation=self.generation,
            receipt_bytes=self.receipt, approved_sha256=APPROVED_FIXTURE_SHA256)

    def test_non_coordinator_object_is_refused(self):
        with self.assertRaisesRegex(ValueError, "coordinator"):
            migrate_documents(
                object(), [self.doc], generation=self.generation,
                receipt_bytes=self.receipt, approved_sha256=APPROVED_FIXTURE_SHA256)
        self.assertEqual(self.client.upserted, [])

    def test_empty_batch_refused_before_any_write(self):
        with self.assertRaisesRegex(ValueError, "no trusted documents"):
            self.migrate([])
        self.assertFalse(self.registry.path.exists())
        self.assertEqual(self.client.upserted, [])

    def test_non_document_entry_refused_before_any_ingest(self):
        with self.assertRaisesRegex(ValueError, "exact Document"):
            self.migrate([self.doc, "not-a-document"])
        self.assertFalse(self.registry.path.exists())
        self.assertEqual(self.client.upserted, [])

    def test_duplicate_entry_refused_before_any_ingest(self):
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.migrate([self.doc, self.doc])
        self.assertFalse(self.registry.path.exists())
        self.assertEqual(self.client.upserted, [])

    def test_already_active_document_refused_without_reingest(self):
        self.registry.register(self.doc)
        before = self.registry.path.read_bytes()
        with self.assertRaisesRegex(ValueError, "already active"):
            self.migrate([self.doc])
        self.assertEqual(self.registry.path.read_bytes(), before)
        self.assertEqual(self.client.upserted, [])

    def test_two_fresh_documents_reingested_and_become_active(self):
        doc2 = self.second_document()
        results = self.migrate([self.doc, doc2])
        self.assertEqual(len(results), 2)
        self.assertEqual(len(self.client.upserted), 2)
        reader = CanonicalDocumentRegistry(self.root)
        self.assertEqual(reader.source("doc"), self.doc)
        self.assertEqual(reader.source("doc2"), doc2)

    def test_uncertain_ingest_stops_batch_and_spares_later_documents(self):
        doc2 = self.second_document()
        real_upsert = self.client.upsert

        def fail_on_second_document(collection, points, **kwargs):
            if any(p.get("payload", {}).get("document_id") == "doc2" for p in points):
                real_upsert(collection, points, **kwargs)
                raise TimeoutError("ambiguous applied operation")
            return real_upsert(collection, points, **kwargs)

        with patch.object(self.client, "upsert", fail_on_second_document):
            with self.assertRaises(OriginalIngestionUncertain):
                self.migrate([self.doc, doc2])
        reader = CanonicalDocumentRegistry(self.root)
        self.assertEqual(reader.source("doc"), self.doc)
        self.assertIsNone(reader.source("doc2"))

    def test_receipt_mismatch_refused_before_any_write(self):
        with self.assertRaises(ValueError):
            migrate_documents(
                self.writer, [self.doc], generation=self.generation,
                receipt_bytes=self.receipt + b" ",
                approved_sha256=APPROVED_FIXTURE_SHA256)
        self.assertFalse(self.registry.path.exists())
        self.assertEqual(self.client.upserted, [])

    def test_batch_with_an_already_active_document_refuses_before_any_write(self):
        # A fresh document ordered BEFORE an already-active one must not be
        # written: the active check belongs to the pre-write validation phase.
        self.registry.register(self.doc)
        doc2 = self.second_document()
        with self.assertRaisesRegex(ValueError, "already active"):
            self.migrate([doc2, self.doc])
        reader = CanonicalDocumentRegistry(self.root)
        self.assertIsNone(reader.source("doc2"))
        self.assertEqual(self.client.upserted, [])

    def test_same_document_id_across_tenants_refused_before_any_write(self):
        # The canonical authority keys by document_id alone, so two tenants
        # sharing a document_id are a duplicate, caught before any write.
        other = Document("doc", "alt content here", "beta", "private", "bob",
                         (), (), 1, 1, "file:///doc-beta", 1)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.migrate([self.doc, other])
        self.assertFalse(self.registry.path.exists())
        self.assertEqual(self.client.upserted, [])


@unittest.skipUnless(os.environ.get("QDRANT_INTEGRATION_URL"),
                     "Qdrant integration URL absent")
class ReingestMigrationIntegrationTests(unittest.TestCase):
    """End-to-end: provision a fresh generation, then drive the migration."""

    def setUp(self):
        # Reuse the locked-chunker + document fixture, then replace the fake
        # Qdrant stack with a real server and a freshly provisioned generation.
        intent_writer_tests.IntentWriterTests.setUp(self)
        import json as _json
        from pathlib import Path
        from rag_hermes.qdrant_provision import provision_new_generation_collection
        from rag_hermes.qdrant_rest import QdrantRestClient

        self.client = QdrantRestClient(os.environ["QDRANT_INTEGRATION_URL"], timeout=120)
        self.collection = "issue71_reingest_" + uuid.uuid4().hex
        spec = _json.loads(
            (Path(__file__).resolve().parents[1] / "qdrant/payload-indexes.json").read_text())
        candidate = provision_new_generation_collection(
            self.client, collection=self.collection, vector_size=1, specification=spec)
        self.addCleanup(self._drop_collection)
        self.receipt_bytes = candidate.receipt_bytes
        self.approved = candidate.receipt_sha256
        receipt = _json.loads(self.receipt_bytes)
        self.generation = {
            "qdrant_origin": receipt["qdrant_origin"], "collection": self.collection,
            "generation_uuid": receipt["generation_uuid"],
            "operator_receipt_sha256": self.approved,
        }
        self.repository = QdrantChunkRepository(
            self.client, collection=self.collection, embed=lambda _: [1.0],
            lock_dir=self.root, lock_timeout=5.0,
        )
        self.writer = OriginalIngestionCoordinator(
            self.registry, self.repository, chunker=self.chunker)

    def _drop_collection(self):
        if self.client.collection_exists(self.collection):
            self.client.delete_collection(self.collection)

    def test_fresh_documents_are_reingested_active_and_reject_a_rerun(self):
        doc2 = Document("doc2", "five six seven eight", "alpha", "private",
                        "alice", (), (), 1, 1, "file:///doc2", 1)
        results = migrate_documents(
            self.writer, [self.doc, doc2], generation=self.generation,
            receipt_bytes=self.receipt_bytes, approved_sha256=self.approved)
        self.assertEqual(len(results), 2)

        reader = CanonicalDocumentRegistry(self.root)
        self.assertEqual(reader.source("doc"), self.doc)
        self.assertEqual(reader.source("doc2"), doc2)
        info = self.client.get_collection(self.collection)
        self.assertGreaterEqual(info["points_count"], 2)

        # A second run is refused as a silent duplicate reimport, with no write.
        with self.assertRaisesRegex(ValueError, "already active"):
            migrate_documents(
                self.writer, [self.doc], generation=self.generation,
                receipt_bytes=self.receipt_bytes, approved_sha256=self.approved)


if __name__ == "__main__":
    unittest.main()
