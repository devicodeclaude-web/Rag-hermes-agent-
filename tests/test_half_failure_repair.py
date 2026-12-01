"""The private monotone index step is NOT ingestion/receipt eligibility."""
from __future__ import annotations

from copy import deepcopy
import tempfile
import unittest

from rag_hermes.half_failure_repair import (
    HalfFailureRepairBlocked, HalfFailureRepairUncertain,
)
from rag_hermes.ingestion import Document, chunk_document
from rag_hermes.qdrant_repository import QdrantChunkRepository
from rag_hermes.qdrant_store import chunk_to_point
from tests.test_qdrant_repository import FakeQdrantClient


class MutableIndex(FakeQdrantClient):
    """The two read paths observe the same server state after each mark."""
    def scroll_filtered_page(self, collection, *, query_filter, limit=1, offset=None):
        self.scroll_results = list(self.stored_points.values())
        return super().scroll_filtered_page(
            collection, query_filter=query_filter, limit=limit, offset=offset,
        )


class RepairIndexStepTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.document = Document(
            document_id="doc", content="alpha beta gamma", tenant_id="alpha",
            visibility="private", owner_id="alice", allowed_groups=(),
            allowed_users=("alice",), classification=1, doc_version=1,
            source_uri="local://doc",
        )
        self.points = [chunk_to_point(c, [1.0]) for c in chunk_document(
            self.document, max_tokens=1, overlap_tokens=0,
        )]
        self.assertGreaterEqual(len(self.points), 2)
        self.expected = {p["id"]: deepcopy(p["payload"]) for p in self.points}
        self.client = MutableIndex()
        self.client.stored_points = {p["id"]: p for p in self.points}
        self.repo = QdrantChunkRepository(
            self.client, collection="chunks", embed=lambda text: [1.0],
            lock_dir=self.tmp.name,
        )

    def step(self):
        return self.repo._repair_masked_points_locked(self.document, self.expected)

    def test_no_mutation_without_document_write_lease(self):
        with self.assertRaisesRegex(RuntimeError, "lease must be held"):
            self.step()
        self.assertEqual(self.client.tombstoned, [])

    def test_partial_mask_marks_only_false_ids_then_complete_rescan(self):
        already = self.points[0]["id"]
        self.client.stored_points[already]["payload"]["tombstone"] = True
        with self.repo._document_write_lease("alpha", "doc"):
            self.assertEqual(self.step(), len(self.points) - 1)
        self.assertEqual(self.client.tombstoned, [
            ("chunks", sorted(set(self.expected) - {already})),
        ])
        with self.repo._document_write_lease("alpha", "doc"):
            self.assertEqual(self.step(), 0)  # idempotent, no second write
        self.assertEqual(len(self.client.tombstoned), 1)

    def test_missing_or_divergent_point_refuses_before_write(self):
        self.client.stored_points.pop(self.points[0]["id"])
        with self.repo._document_write_lease("alpha", "doc"):
            with self.assertRaises(HalfFailureRepairBlocked):
                self.step()
        self.assertEqual(self.client.tombstoned, [])

    def test_same_id_with_changed_acl_refuses_before_write(self):
        self.client.stored_points[self.points[0]["id"]]["payload"]["allowed_user_ids"] = ["bob"]
        with self.repo._document_write_lease("alpha", "doc"):
            with self.assertRaises(HalfFailureRepairBlocked):
                self.step()
        self.assertEqual(self.client.tombstoned, [])

    def test_tombstone_int_is_not_a_bool(self):
        self.client.stored_points[self.points[0]["id"]]["payload"]["tombstone"] = 1
        with self.repo._document_write_lease("alpha", "doc"):
            with self.assertRaises(HalfFailureRepairBlocked):
                self.step()
        self.assertEqual(self.client.tombstoned, [])

    def test_ambiguous_mark_never_reports_success_or_retries(self):
        self.client.fail_mark = True
        with self.repo._document_write_lease("alpha", "doc"):
            with self.assertRaises(HalfFailureRepairUncertain):
                self.step()
        self.assertEqual(len(self.client.tombstoned), 1)

    def test_completed_but_lost_mark_is_uncertain_not_success(self):
        self.client.mark_applies = False
        with self.repo._document_write_lease("alpha", "doc"):
            with self.assertRaises(HalfFailureRepairUncertain):
                self.step()
        self.assertEqual(len(self.client.tombstoned), 1)

    def test_post_mark_payload_change_is_uncertain(self):
        client = self.client
        old_mark = client.mark_points_tombstoned
        def corrupt(collection, ids):
            old_mark(collection, ids)
            client.stored_points[ids[0]]["payload"]["allowed_user_ids"] = ["bob"]
        client.mark_points_tombstoned = corrupt
        with self.repo._document_write_lease("alpha", "doc"):
            with self.assertRaises(HalfFailureRepairUncertain):
                self.step()

    def test_point_inserted_after_mark_prevents_false_success(self):
        client = self.client
        old_mark = client.mark_points_tombstoned
        def insert(collection, ids):
            old_mark(collection, ids)
            client.stored_points["00000000-0000-4000-8000-000000000000"] = {
                "id": "00000000-0000-4000-8000-000000000000",
                "payload": {**self.expected[ids[0]], "tombstone": False},
            }
        client.mark_points_tombstoned = insert
        with self.repo._document_write_lease("alpha", "doc"):
            with self.assertRaises(HalfFailureRepairUncertain):
                self.step()

    def test_mark_exception_text_is_not_exposed(self):
        def secret_error(collection, ids):
            raise RuntimeError("remote secret and payload")
        self.client.mark_points_tombstoned = secret_error
        with self.repo._document_write_lease("alpha", "doc"):
            with self.assertRaises(HalfFailureRepairUncertain) as raised:
                self.step()
        self.assertNotIn("secret", str(raised.exception))
        self.assertIsNone(raised.exception.__cause__)

    def test_foreign_expected_identity_is_rejected_before_scan_or_mark(self):
        self.expected[self.points[0]["id"]]["owner_id"] = "bob"
        with self.repo._document_write_lease("alpha", "doc"):
            with self.assertRaises(HalfFailureRepairBlocked):
                self.step()
        self.assertEqual(self.client.scrolls, [])
        self.assertEqual(self.client.tombstoned, [])

    def test_wrong_document_lease_does_not_authorize_step(self):
        with self.repo._document_write_lease("alpha", "other"):
            with self.assertRaisesRegex(RuntimeError, "lease must be held"):
                self.step()
        self.assertEqual(self.client.tombstoned, [])


if __name__ == "__main__":
    unittest.main()