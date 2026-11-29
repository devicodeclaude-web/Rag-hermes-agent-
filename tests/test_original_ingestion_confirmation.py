"""Opt-in original ingestion only; fixture pin is SIMULATED, not operator custody."""
import json
import threading
import unittest
from unittest.mock import patch

from rag_hermes.canonical_registry import CanonicalDocumentRegistry
from rag_hermes.qdrant_repository import QdrantChunkRepository
from tests import test_canonical_intent_writer as intent_writer_tests
from tests.test_operator_generation_receipt import (
    APPROVED_FIXTURE_SHA256, COLLECTION, GENERATION, ORIGIN,
)
from tests.test_qdrant_repository import FakeQdrantClient


class IngestionClient(FakeQdrantClient):
    base_url = ORIGIN

    def __init__(self):
        super().__init__()
        self.generation = GENERATION
        self.healthy = True
        self.generation_reads = 0

    def list_collections(self):
        return (COLLECTION,)

    def get_collection(self, collection):
        self.generation_reads += 1
        return {"status": "green" if self.healthy else "red", "optimizer_status": "ok",
                "config": {"metadata": {"hermes_generation_uuid": self.generation},
                           "params": {"vectors": {"dense": {"distance": "Dot"}}}}}

    def scroll_filtered_page(self, *args, **kwargs):
        self.scroll_results = list(self.stored_points.values())
        return super().scroll_filtered_page(*args, **kwargs)


class OriginalIngestionConfirmationTests(unittest.TestCase):
    setUp = intent_writer_tests.IntentWriterTests.setUp

    def prepare(self):
        from rag_hermes.original_ingestion import OriginalIngestionCoordinator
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
        self.writer = OriginalIngestionCoordinator(self.registry, self.repository,
                                                   chunker=self.chunker)

    def ingest(self, **kwargs):
        return self.writer.ingest(
            self.doc, self.chunks, generation=self.generation,
            receipt_bytes=self.receipt, approved_sha256=APPROVED_FIXTURE_SHA256,
            **kwargs,
        )

    def test_simulated_pin_confirms_only_after_completed_upsert_and_readback(self):
        self.prepare()
        result = self.ingest()
        self.assertEqual(result.intent_record_index, 2)
        self.assertEqual(len(self.client.upserted), 1)
        self.assertEqual(self.client.generation_reads >= 3, True)
        lines = self.registry.path.read_text().splitlines()
        self.assertEqual([json.loads(line).get("kind") for line in lines],
                         [None, "ingestion_intent", "ingestion_confirmed"])
        self.assertEqual(json.loads(lines[2])["intent_line_sha256"], result.intent_line_sha256)
        self.assertEqual(json.loads(self.registry.anchor_path.read_text())["records"], 3)
        self.assertEqual(CanonicalDocumentRegistry(self.root).source(self.doc.document_id), self.doc)

    def test_stale_scroll_payload_refuses_confirmation_even_if_retrieve_is_fresh(self):
        from rag_hermes.original_ingestion import OriginalIngestionUncertain
        self.prepare()
        real_scroll = self.client.scroll_filtered_page

        def stale_scroll(*args, **kwargs):
            page, cursor = real_scroll(*args, **kwargs)
            if self.client.upserted and page:
                page = [{**page[0], "payload": {**page[0]["payload"],
                                                "section": "stale"}}, *page[1:]]
            return page, cursor

        with patch.object(self.client, "scroll_filtered_page", stale_scroll):
            with self.assertRaises(OriginalIngestionUncertain):
                self.ingest()
        self.assertEqual(len(self.registry.path.read_text().splitlines()), 2)

    def test_scroll_boolean_for_integer_is_not_equal_to_canonical_payload(self):
        from rag_hermes.original_ingestion import OriginalIngestionUncertain
        self.prepare()
        real_scroll = self.client.scroll_filtered_page

        def wrong_type(*args, **kwargs):
            page, cursor = real_scroll(*args, **kwargs)
            if self.client.upserted and page:
                page = [{**page[0], "payload": {**page[0]["payload"],
                                                "classification": True}}, *page[1:]]
            return page, cursor

        with patch.object(self.client, "scroll_filtered_page", wrong_type):
            with self.assertRaises(OriginalIngestionUncertain):
                self.ingest()
        self.assertEqual(len(self.registry.path.read_text().splitlines()), 2)

    def test_receipt_mismatch_rejected_before_canonical_or_qdrant_writes(self):
        self.prepare()
        self.receipt += b" "
        with self.assertRaises(ValueError):
            self.ingest()
        self.assertFalse(self.registry.path.exists())
        self.assertEqual(self.client.upserted, [])

    def test_receipt_rechecked_under_both_leases_before_canonical_write(self):
        self.prepare()
        original = self.client.get_collection

        def change_generation(collection):
            if self.client.generation_reads == 2:
                self.client.generation = "d9ae70d3-d293-48f1-98a0-a6a394a4b5d3"
            return original(collection)

        with patch.object(self.client, "get_collection", change_generation):
            with self.assertRaises(ValueError):
                self.ingest()
        self.assertFalse(self.registry.path.exists())
        self.assertEqual(self.client.upserted, [])

    def test_timeout_after_applied_upsert_leaves_only_original_document_and_intent(self):
        from rag_hermes.original_ingestion import OriginalIngestionUncertain
        self.prepare()
        original = self.client.upsert

        def applied_then_timed_out(*args, **kwargs):
            original(*args, **kwargs)
            raise TimeoutError("ambiguous applied operation")

        with patch.object(self.client, "upsert", applied_then_timed_out):
            with self.assertRaises(OriginalIngestionUncertain):
                self.ingest()
        self.assertEqual(len(self.client.stored_points), len(self.chunks))
        self.assertEqual(len(self.registry.path.read_text().splitlines()), 2)
        # Unconfirmed ingestion (even one whose upsert fully applied before the
        # ambiguous timeout) stays quarantined: the canonical line is pending,
        # so readers see None until the confirmation replays.
        self.assertIsNone(CanonicalDocumentRegistry(self.root).source("doc"))

    def test_stale_vector_under_same_id_and_payload_is_not_confirmed(self):
        from rag_hermes.original_ingestion import OriginalIngestionUncertain
        self.prepare()
        original = self.client.upsert

        def stale_vector(*args, **kwargs):
            result = original(*args, **kwargs)
            point_id = next(iter(self.client.stored_points))
            point = self.client.stored_points[point_id]
            self.client.stored_points[point_id] = {
                **point, "vector": {"dense": [0.5]},
            }
            return result

        with patch.object(self.client, "upsert", stale_vector):
            with self.assertRaises(OriginalIngestionUncertain):
                self.ingest()
        self.assertEqual(len(self.registry.path.read_text().splitlines()), 2)

    def test_successful_confirmation_projects_pending_line_to_active(self):
        self.prepare()
        reader = CanonicalDocumentRegistry(self.root)
        self.ingest()
        # The document line persisted on disk is pending; only the adjacent
        # confirmation projects it to active for the writer, a pre-opened
        # reader, and a fresh process.
        lines = self.registry.path.read_text().splitlines()
        self.assertEqual(json.loads(lines[0])["state"], "pending_ingestion")
        for registry in (self.registry, reader, CanonicalDocumentRegistry(self.root)):
            self.assertEqual(registry.source(self.doc.document_id), self.doc)
            self.assertIsNotNone(registry.authority.policy_for(self.doc.document_id))

    def test_partial_upsert_quarantines_readers_even_after_restart(self):
        from rag_hermes.original_ingestion import OriginalIngestionUncertain
        self.prepare()
        reader = CanonicalDocumentRegistry(self.root)
        original = self.client.upsert

        def partial_upsert(*args, **kwargs):
            result = original(*args, **kwargs)
            self.client.stored_points.pop(next(iter(self.client.stored_points)))
            return result

        with patch.object(self.client, "upsert", partial_upsert):
            with self.assertRaises(OriginalIngestionUncertain):
                self.ingest()
        self.assertEqual(len(self.registry.path.read_text().splitlines()), 2)
        for registry in (self.registry, reader, CanonicalDocumentRegistry(self.root)):
            self.assertIsNone(registry.source(self.doc.document_id))
            self.assertIsNone(registry.authority.policy_for(self.doc.document_id))

    def test_absent_point_does_not_produce_confirmation(self):
        from rag_hermes.original_ingestion import OriginalIngestionUncertain
        self.prepare()
        original = self.client.upsert

        def partial_upsert(*args, **kwargs):
            result = original(*args, **kwargs)
            self.client.stored_points.pop(next(iter(self.client.stored_points)))
            return result

        with patch.object(self.client, "upsert", partial_upsert):
            with self.assertRaises(OriginalIngestionUncertain):
                self.ingest()
        self.assertEqual(len(self.registry.path.read_text().splitlines()), 2)

    def test_extra_point_in_final_scroll_does_not_produce_confirmation(self):
        from rag_hermes.original_ingestion import OriginalIngestionUncertain
        self.prepare()
        original = self.client.scroll_filtered_page

        def extra_point(*args, **kwargs):
            if self.client.upserted:
                point = next(iter(self.client.stored_points.values()))
                self.client.stored_points["00000000-0000-4000-8000-000000000000"] = {
                    **point, "id": "00000000-0000-4000-8000-000000000000",
                }
            return original(*args, **kwargs)

        with patch.object(self.client, "scroll_filtered_page", extra_point):
            with self.assertRaises(OriginalIngestionUncertain):
                self.ingest()
        self.assertEqual(len(self.registry.path.read_text().splitlines()), 2)

    def test_bad_final_generation_after_upsert_does_not_produce_confirmation(self):
        from rag_hermes.original_ingestion import OriginalIngestionUncertain
        self.prepare()
        original = self.client.upsert

        def generation_changed(*args, **kwargs):
            result = original(*args, **kwargs)
            self.client.generation = "d9ae70d3-d293-48f1-98a0-a6a394a4b5d3"
            return result

        with patch.object(self.client, "upsert", generation_changed):
            with self.assertRaises(OriginalIngestionUncertain):
                self.ingest()
        self.assertEqual(len(self.registry.path.read_text().splitlines()), 2)

    def test_final_unhealthy_collection_does_not_produce_confirmation(self):
        from rag_hermes.original_ingestion import OriginalIngestionUncertain
        self.prepare()
        original = self.client.upsert

        def health_changed(*args, **kwargs):
            result = original(*args, **kwargs)
            self.client.healthy = False
            return result

        with patch.object(self.client, "upsert", health_changed):
            with self.assertRaises(OriginalIngestionUncertain):
                self.ingest()
        self.assertEqual(len(self.registry.path.read_text().splitlines()), 2)

    def test_uncompleted_qdrant_response_never_confirms_even_if_points_exist(self):
        from rag_hermes.original_ingestion import OriginalIngestionUncertain
        self.prepare()
        original = self.client.upsert

        def acknowledged_only(*args, **kwargs):
            original(*args, **kwargs)
            return {"status": "ok", "result": {"status": "acknowledged"}}

        with patch.object(self.client, "upsert", acknowledged_only):
            with self.assertRaises(OriginalIngestionUncertain):
                self.ingest()
        self.assertEqual(len(self.client.stored_points), len(self.chunks))
        self.assertEqual(len(self.registry.path.read_text().splitlines()), 2)

    def test_reimport_cannot_interleave_between_intent_and_confirmation(self):
        self.prepare()
        started, completed = threading.Event(), threading.Event()
        thread = None
        original = self.client.upsert

        def reimport_while_upserting(*args, **kwargs):
            nonlocal thread
            def reimport():
                started.set()
                self.registry.register(self.doc)
                completed.set()
            thread = threading.Thread(target=reimport, daemon=True)
            thread.start()
            self.assertTrue(started.wait(3))
            self.assertFalse(completed.wait(0.1))
            return original(*args, **kwargs)

        with patch.object(self.client, "upsert", reimport_while_upserting):
            self.ingest()
        self.assertIsNotNone(thread)
        thread.join(timeout=3)
        self.assertFalse(thread.is_alive())
        self.assertTrue(completed.is_set())
        self.assertEqual([json.loads(line).get("kind") for line in
                          self.registry.path.read_text().splitlines()],
                         [None, "ingestion_intent", "ingestion_confirmed", None])

    def test_identical_reimport_is_a_new_line_without_retroactive_confirmation(self):
        self.prepare()
        self.ingest()
        self.registry.register(self.doc)
        lines = [json.loads(line) for line in self.registry.path.read_text().splitlines()]
        self.assertEqual(len(lines), 4)
        self.assertNotIn("kind", lines[3])
        self.assertEqual(len(self.client.upserted), 1)
        self.assertEqual(CanonicalDocumentRegistry(self.root).source("doc"), self.doc)

    def test_confirmation_is_not_publicly_appendable(self):
        self.prepare()
        self.assertFalse(hasattr(self.registry, "append_ingestion_confirmation"))
        self.assertFalse(hasattr(self.registry, "append_ingestion_intent"))
