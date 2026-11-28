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

import unittest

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

    def test_no_points_masked_is_repairable(self):
        self._store(list(self.points))
        result = self._classify()
        self.assertEqual(result.verdict, HalfFailureVerdict.REPAIRABLE)
        self.assertEqual(result.reason, REASON_REPAIRABLE)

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

    def test_malformed_oversized_page_is_blocked(self):
        self._store(list(self.points))

        def oversized(collection, *, query_filter, limit=1, offset=None):
            return list(self.points), None  # more than `limit`

        self.client.scroll_filtered_page = oversized
        result = self._classify(page_size=1)
        self.assertEqual(result.verdict, HalfFailureVerdict.BLOCKED)
        self.assertEqual(result.reason, REASON_SCAN_INCOMPLETE)

    def test_non_opposable_flag_is_threaded_through(self):
        self._store([self._with_tombstone(p, True) for p in self.points])
        result = self._classify(opposable=False)
        self.assertFalse(result.opposable)


if __name__ == "__main__":
    unittest.main()
