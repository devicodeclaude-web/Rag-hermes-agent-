"""Strict classification of a half-failure divergence (pure, no I/O).

This is the security core of the reconciliation preflight: given the canonical
chunk manifest (expected) and the points observed in Qdrant for the document,
decide whether a canonically-inactive document is already fully masked
(`propre`), is a repairable half-failure (`réparable`: every expected point is
present, every payload identical except the `tombstone` flag, at least one
still `false`), or must be refused (`bloqué`). No leases, no network, no
registry: the lease/scan layer feeds this and sets opposability.
"""
from __future__ import annotations

import fcntl
import unittest
import os
import select
from pathlib import Path
import tempfile
import time

from rag_hermes.canonical_registry import CanonicalDocumentRegistry
from rag_hermes.qdrant_write_lock import document_write_lock
from rag_hermes.half_failure_preflight import (
    HalfFailureVerdict,
    REASON_CLEAN,
    REASON_REPAIRABLE,
    REASON_MISSING_POINTS,
    REASON_UNEXPECTED_POINTS,
    REASON_PAYLOAD_DIVERGENCE,
    REASON_TOMBSTONE_NOT_STRICT_BOOL,
    REASON_EMPTY_MANIFEST,
    REASON_SCAN_INCOMPLETE,
    REASON_LEASE_UNAVAILABLE,
    half_failure_read_leases,
    classify_half_failure_divergence,
    scan_and_classify_half_failure,
)
from rag_hermes.canonical_reconciliation import render_divergence_report
from rag_hermes.ingestion import Document, chunk_document
from rag_hermes.qdrant_store import chunk_to_point
from tests.test_qdrant_repository import FakeQdrantClient


def _expected_points():
    document = Document(
        document_id="doc", content="alpha beta gamma", tenant_id="alpha",
        visibility="private", owner_id="alice", allowed_groups=(),
        allowed_users=("alice",), classification=1, doc_version=1,
        source_uri="local://doc",
    )
    points = [chunk_to_point(chunk, [1.0]) for chunk in chunk_document(document, max_tokens=1, overlap_tokens=0)]
    assert len(points) >= 2
    return {point["id"]: point["payload"] for point in points}


def _observed(expected, *, tombstone):
    """Copy the expected payloads with a chosen tombstone value per point."""
    return {
        pid: {**payload, "tombstone": tombstone(pid)}
        for pid, payload in expected.items()
    }


class ClassifyHalfFailureDivergenceTests(unittest.TestCase):
    def setUp(self):
        self.expected = _expected_points()
        self.ids = sorted(self.expected)

    def test_all_points_already_tombstoned_is_clean(self):
        observed = _observed(self.expected, tombstone=lambda _pid: True)
        result = classify_half_failure_divergence(self.expected, observed)
        self.assertEqual(result.verdict, HalfFailureVerdict.CLEAN)
        self.assertEqual(result.reason, REASON_CLEAN)
        self.assertTrue(result.divergence.is_clean)

    def test_no_points_masked_but_manifest_matches_is_repairable(self):
        observed = _observed(self.expected, tombstone=lambda _pid: False)
        result = classify_half_failure_divergence(self.expected, observed)
        self.assertEqual(result.verdict, HalfFailureVerdict.REPAIRABLE)
        self.assertEqual(result.reason, REASON_REPAIRABLE)

    def test_pure_classification_cannot_assert_observation_lease(self):
        observed = _observed(self.expected, tombstone=lambda _pid: False)
        self.assertFalse(classify_half_failure_divergence(self.expected, observed).opposable)
        with self.assertRaises(TypeError):
            classify_half_failure_divergence(self.expected, observed, opposable=True)

    def test_partial_masking_with_matching_manifest_is_repairable(self):
        first = self.ids[0]
        observed = _observed(self.expected, tombstone=lambda pid: pid != first)
        result = classify_half_failure_divergence(self.expected, observed)
        self.assertEqual(result.verdict, HalfFailureVerdict.REPAIRABLE)
        self.assertEqual(result.reason, REASON_REPAIRABLE)

    def test_missing_point_is_blocked(self):
        observed = _observed(self.expected, tombstone=lambda _pid: False)
        observed.pop(self.ids[0])
        result = classify_half_failure_divergence(self.expected, observed)
        self.assertEqual(result.verdict, HalfFailureVerdict.BLOCKED)
        self.assertEqual(result.reason, REASON_MISSING_POINTS)
        self.assertEqual(result.divergence.missing_point_ids, (self.ids[0],))

    def test_unexpected_point_is_blocked(self):
        observed = _observed(self.expected, tombstone=lambda _pid: False)
        stranger = "00000000-0000-4000-8000-000000000000"
        observed[stranger] = {**self.expected[self.ids[0]], "tombstone": False}
        result = classify_half_failure_divergence(self.expected, observed)
        self.assertEqual(result.verdict, HalfFailureVerdict.BLOCKED)
        self.assertEqual(result.reason, REASON_UNEXPECTED_POINTS)
        self.assertIn(stranger, result.divergence.unexpected_point_ids)

    def test_acl_or_payload_change_is_blocked(self):
        for change in ({"allowed_user_ids": ["bob"]}, {"text": "falsifié"},
                       {"owner_id": "bob"}, {"doc_version": 999}):
            with self.subTest(change=change):
                observed = _observed(self.expected, tombstone=lambda _pid: False)
                target = self.ids[0]
                observed[target] = {**observed[target], **change}
                result = classify_half_failure_divergence(self.expected, observed)
                self.assertEqual(result.verdict, HalfFailureVerdict.BLOCKED)
                self.assertEqual(result.reason, REASON_PAYLOAD_DIVERGENCE)
                self.assertEqual(result.divergence.divergent_points[0][0], target)

    def test_tombstone_must_be_a_strict_bool(self):
        for bad in (1, 0, "true", "false", None):
            with self.subTest(bad=bad):
                observed = _observed(self.expected, tombstone=lambda _pid: False)
                observed[self.ids[0]] = {**observed[self.ids[0]], "tombstone": bad}
                result = classify_half_failure_divergence(self.expected, observed)
                self.assertEqual(result.verdict, HalfFailureVerdict.BLOCKED)
                self.assertEqual(result.reason, REASON_TOMBSTONE_NOT_STRICT_BOOL)

    def test_absent_tombstone_field_is_blocked(self):
        observed = _observed(self.expected, tombstone=lambda _pid: False)
        observed[self.ids[0]] = {k: v for k, v in observed[self.ids[0]].items() if k != "tombstone"}
        result = classify_half_failure_divergence(self.expected, observed)
        self.assertEqual(result.verdict, HalfFailureVerdict.BLOCKED)
        self.assertEqual(result.reason, REASON_TOMBSTONE_NOT_STRICT_BOOL)

    def test_empty_manifest_is_blocked_not_a_default_pass(self):
        result = classify_half_failure_divergence({}, {})
        self.assertEqual(result.verdict, HalfFailureVerdict.BLOCKED)
        self.assertEqual(result.reason, REASON_EMPTY_MANIFEST)

    def test_report_and_repr_never_leak_payload_values_or_acl(self):
        observed = _observed(self.expected, tombstone=lambda _pid: False)
        target = self.ids[0]
        # A hostile unknown field name plus a changed ACL value.
        observed[target] = {**observed[target], "allowed_user_ids": ["secret-user"],
                            "\x1b[31minjected": "x"}
        result = classify_half_failure_divergence(self.expected, observed)
        self.assertEqual(result.verdict, HalfFailureVerdict.BLOCKED)
        blob = repr(result) + "\n".join(render_divergence_report(result.divergence))
        self.assertNotIn("secret-user", blob)
        self.assertNotIn("injected", blob)
        self.assertNotIn("\x1b", blob)


class ScanAndClassifyHalfFailureTests(unittest.TestCase):
    """Bounded dual scan (by-id + document-filtered) feeding the classifier."""

    def setUp(self):
        self.document = Document(
            document_id="doc", content="alpha beta gamma", tenant_id="alpha",
            visibility="private", owner_id="alice", allowed_groups=(),
            allowed_users=("alice",), classification=1, doc_version=1,
            source_uri="local://doc",
        )
        self.points = [
            chunk_to_point(chunk, [1.0])
            for chunk in chunk_document(self.document, max_tokens=1, overlap_tokens=0)
        ]
        self.assertGreaterEqual(len(self.points), 2)
        self.expected = {point["id"]: point["payload"] for point in self.points}
        self.client = FakeQdrantClient()

    def _store(self, points):
        self.client.stored_points = {point["id"]: point for point in points}
        self.client.scroll_results = list(points)

    def _with_tombstone(self, point, value):
        return {**point, "payload": {**point["payload"], "tombstone": value}}

    def _classify(self, **kwargs):
        return scan_and_classify_half_failure(
            self.client, "chunks", self.expected,
            tenant_id="alpha", document_id="doc", **kwargs,
        )

    def test_all_points_masked_in_index_is_clean(self):
        self._store([self._with_tombstone(p, True) for p in self.points])
        result = self._classify()
        self.assertEqual(result.verdict, HalfFailureVerdict.CLEAN)
        self.assertEqual(result.reason, REASON_CLEAN)
        self.assertEqual(self.client.deleted, [])
        self.assertEqual(self.client.upserted, [])
        self.assertEqual(self.client.tombstoned, [])

    def test_no_points_masked_is_repairable_but_raw_scan_is_non_opposable(self):
        self._store(list(self.points))
        result = self._classify()
        self.assertEqual(result.verdict, HalfFailureVerdict.REPAIRABLE)
        self.assertEqual(result.reason, REASON_REPAIRABLE)
        self.assertFalse(result.opposable)

    def test_caller_cannot_assert_opposability_without_a_lease(self):
        self._store(list(self.points))
        with self.assertRaises(TypeError):
            self._classify(opposable=True)

    def test_live_dual_lease_proves_scan_scope_and_expired_lease_blocks(self):
        self._store(list(self.points))
        with tempfile.TemporaryDirectory() as root:
            store = Path(root) / "store"
            store.mkdir(mode=0o700)
            CanonicalDocumentRegistry(store).register(self.document)
            locks = Path(root) / "locks"
            with document_write_lock(locks, "chunks", "alpha", "doc"):
                pass
            with half_failure_read_leases(store, locks, "chunks", "alpha", "doc") as lease:
                result = self._classify(lease=lease)
                self.assertEqual(result.verdict, HalfFailureVerdict.REPAIRABLE)
                self.assertTrue(result.opposable)
            after_release = self._classify(lease=lease)
            self.assertEqual(after_release.verdict, HalfFailureVerdict.BLOCKED)
            self.assertEqual(after_release.reason, REASON_LEASE_UNAVAILABLE)
            self.assertFalse(after_release.opposable)

    def test_forked_child_cannot_reuse_parent_lease_to_assert_opposability(self):
        self._store(list(self.points))
        with tempfile.TemporaryDirectory() as root:
            store = Path(root) / "store"
            store.mkdir(mode=0o700)
            CanonicalDocumentRegistry(store).register(self.document)
            locks = Path(root) / "locks"
            with document_write_lock(locks, "chunks", "alpha", "doc"):
                pass
            ready_r, ready_w = os.pipe()
            result_r, result_w = os.pipe()
            child_pid = None
            try:
                with half_failure_read_leases(store, locks, "chunks", "alpha", "doc") as lease:
                    child_pid = os.fork()
                    if child_pid == 0:
                        try:
                            os.close(ready_w)
                            os.close(result_r)
                            os.write(result_w, b"R")  # after child at-fork FD cleanup
                            os.read(ready_r, 1)  # parent has released both leases
                            result = self._classify(lease=lease)
                            ok = (result.verdict is HalfFailureVerdict.BLOCKED
                                  and result.reason == REASON_LEASE_UNAVAILABLE
                                  and not result.opposable)
                            os.write(result_w, b"1" if ok else b"0")
                        finally:
                            os._exit(0)
                    os.close(ready_r)
                    os.close(result_w)
                self.assertTrue(select.select([result_r], [], [], 5)[0], "fork child never reached ready")
                self.assertEqual(os.read(result_r, 1), b"R")
                # Fork handlers must have closed the child's inherited lock FDs.
                for path in (store / "canonical_transaction.lock", *locks.iterdir()):
                    fd = os.open(path, os.O_RDONLY)
                    try:
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    finally:
                        os.close(fd)
                os.write(ready_w, b"1")
                deadline = time.monotonic() + 5
                while True:
                    waited, status = os.waitpid(child_pid, os.WNOHANG)
                    if waited == child_pid:
                        child_pid = None
                        self.assertEqual(os.waitstatus_to_exitcode(status), 0)
                        break
                    if time.monotonic() >= deadline:
                        self.fail("forked child did not finish")
                    time.sleep(0.02)
                self.assertEqual(os.read(result_r, 1), b"1")
            finally:
                os.close(ready_w)
                os.close(result_r)
                if child_pid is not None and child_pid > 0:
                    os.kill(child_pid, 9)
                    os.waitpid(child_pid, 0)

    def test_live_lease_for_other_document_cannot_vouch_for_this_scan(self):
        self._store(list(self.points))
        with tempfile.TemporaryDirectory() as root:
            store = Path(root) / "store"
            store.mkdir(mode=0o700)
            CanonicalDocumentRegistry(store).register(self.document)
            locks = Path(root) / "locks"
            with document_write_lock(locks, "chunks", "alpha", "other"):
                pass
            with half_failure_read_leases(store, locks, "chunks", "alpha", "other") as lease:
                result = self._classify(lease=lease)
                self.assertEqual(result.verdict, HalfFailureVerdict.BLOCKED)
                self.assertEqual(result.reason, REASON_LEASE_UNAVAILABLE)
                self.assertFalse(result.opposable)
                self.assertEqual(self.client.scrolls, [])

    def test_partial_masking_is_repairable(self):
        points = [self._with_tombstone(self.points[0], True), *self.points[1:]]
        self._store(points)
        result = self._classify()
        self.assertEqual(result.verdict, HalfFailureVerdict.REPAIRABLE)

    def test_missing_index_point_is_blocked(self):
        self._store(list(self.points[1:]))
        result = self._classify()
        self.assertEqual(result.verdict, HalfFailureVerdict.BLOCKED)
        self.assertEqual(result.reason, REASON_MISSING_POINTS)
        self.assertEqual(result.divergence.missing_point_ids, (self.points[0]["id"],))

    def test_extra_point_attached_to_the_document_is_blocked(self):
        stranger = {
            "id": "00000000-0000-4000-8000-000000000000",
            "payload": {**self.points[0]["payload"]},
        }
        self._store([*self.points, stranger])
        result = self._classify()
        self.assertEqual(result.verdict, HalfFailureVerdict.BLOCKED)
        self.assertEqual(result.reason, REASON_UNEXPECTED_POINTS)
        self.assertIn(stranger["id"], result.divergence.unexpected_point_ids)

    def test_expected_id_reattached_to_another_document_is_blocked(self):
        reattached = {
            **self.points[0],
            "payload": {**self.points[0]["payload"], "document_id": "other"},
        }
        # Present by id, but no longer matches the document filter.
        self.client.stored_points = {
            reattached["id"]: reattached,
            **{p["id"]: p for p in self.points[1:]},
        }
        self.client.scroll_results = list(self.points[1:])
        result = self._classify()
        self.assertEqual(result.verdict, HalfFailureVerdict.BLOCKED)
        self.assertEqual(result.reason, REASON_PAYLOAD_DIVERGENCE)
        self.assertEqual(result.divergence.divergent_points[0][0], self.points[0]["id"])

    def test_expected_id_missing_from_filtered_scroll_is_incomplete(self):
        # By-id retrieval sees both points, but a concurrent filtered scan
        # omits one. An exact by-id set alone is not a complete document scan.
        self._store(list(self.points))
        self.client.scroll_results = list(self.points[1:])
        result = self._classify()
        self.assertEqual(result.verdict, HalfFailureVerdict.BLOCKED)
        self.assertEqual(result.reason, REASON_SCAN_INCOMPLETE)

    def test_scroll_payload_changed_since_by_id_read_is_incomplete(self):
        self._store(list(self.points))
        stale = {**self.points[0], "payload": {**self.points[0]["payload"], "tombstone": True}}
        self.client.scroll_results = [stale, *self.points[1:]]
        result = self._classify()
        self.assertEqual(result.verdict, HalfFailureVerdict.BLOCKED)
        self.assertEqual(result.reason, REASON_SCAN_INCOMPLETE)

    def test_missing_by_id_but_present_in_scroll_is_incomplete(self):
        self._store(list(self.points))
        # The two reads cannot be reconciled: a point appears only on scroll.
        original_retrieve = self.client.retrieve_points
        def omit_one(collection, ids, *, with_vector=False):
            return [p for p in original_retrieve(collection, ids, with_vector=with_vector)
                    if p["id"] != self.points[0]["id"]]
        self.client.retrieve_points = omit_one
        result = self._classify()
        self.assertEqual(result.verdict, HalfFailureVerdict.BLOCKED)
        self.assertEqual(result.reason, REASON_SCAN_INCOMPLETE)

    def test_budget_overflow_is_blocked_scan_incomplete(self):
        # One extra document point pushes the filtered scan past expected+0.
        extra = {"id": "11111111-1111-4111-8111-111111111111",
                 "payload": {**self.points[0]["payload"]}}
        self._store([*self.points, extra])
        result = self._classify(surplus_budget=0, page_size=1)
        self.assertEqual(result.verdict, HalfFailureVerdict.BLOCKED)
        self.assertEqual(result.reason, REASON_SCAN_INCOMPLETE)

    def test_timeout_during_scan_is_blocked_and_claims_nothing(self):
        self._store(list(self.points))

        def boom(*_args, **_kwargs):
            raise TimeoutError("qdrant scroll timed out")

        self.client.scroll_filtered_page = boom
        result = self._classify()
        self.assertEqual(result.verdict, HalfFailureVerdict.BLOCKED)
        self.assertEqual(result.reason, REASON_SCAN_INCOMPLETE)

    def test_qdrant_invalid_json_value_is_blocked_without_leaking_payload(self):
        self._store(list(self.points))
        forged = {**self.points[0], "payload": {**self.points[0]["payload"],
                                               "text": float("nan")}}
        self.client.scroll_results = [forged, *self.points[1:]]
        result = self._classify()
        self.assertEqual(result.verdict, HalfFailureVerdict.BLOCKED)
        self.assertEqual(result.reason, REASON_SCAN_INCOMPLETE)
        self.assertNotIn("nan", repr(result))

    def test_qdrant_transport_runtime_error_is_blocked(self):
        self._store(list(self.points))
        def unavailable(*_args, **_kwargs):
            raise RuntimeError("Qdrant unavailable")
        self.client.scroll_filtered_page = unavailable
        result = self._classify()
        self.assertEqual(result.verdict, HalfFailureVerdict.BLOCKED)
        self.assertEqual(result.reason, REASON_SCAN_INCOMPLETE)

    def test_malformed_oversized_page_is_blocked(self):
        self._store(list(self.points))

        def oversized(collection, *, query_filter, limit=1, offset=None):
            return list(self.points), None  # more than `limit`

        self.client.scroll_filtered_page = oversized
        result = self._classify(page_size=1)
        self.assertEqual(result.verdict, HalfFailureVerdict.BLOCKED)
        self.assertEqual(result.reason, REASON_SCAN_INCOMPLETE)

    def test_clean_shape_raw_scan_is_non_opposable(self):
        self._store([self._with_tombstone(p, True) for p in self.points])
        result = self._classify()
        self.assertFalse(result.opposable)


if __name__ == "__main__":
    unittest.main()
