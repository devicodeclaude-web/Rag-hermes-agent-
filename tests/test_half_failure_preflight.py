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
    classify_half_failure_divergence,
)
from rag_hermes.canonical_reconciliation import render_divergence_report
from rag_hermes.ingestion import Document, chunk_document
from rag_hermes.qdrant_store import chunk_to_point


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


if __name__ == "__main__":
    unittest.main()
