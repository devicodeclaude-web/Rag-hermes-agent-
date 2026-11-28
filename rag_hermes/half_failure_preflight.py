"""Strict, pure classification of a half-failure index divergence (issue #71).

A document published canonically `inactive` whose Qdrant points were not (fully)
masked is a *half failure*. This module decides, from the canonical chunk
manifest and the points observed for that document, whether the divergence is:

- ``propre``    : every expected point is present and already ``tombstone:true``;
- ``réparable`` : exact id set, every payload identical except the ``tombstone``
  flag, at least one still ``false`` — the ONLY shape the future repair
  primitive may act on (existing ids, ``tombstone:false -> true`` only);
- ``bloqué``    : anything else (missing/unexpected/duplicate ids, any non-
  ``tombstone`` payload difference, a non-strict-bool tombstone, empty manifest).

Pure and side-effect free: no leases, no network, no registry. The lease/scan
layer collects ``observed`` under shared canonical→document leases and sets
opposability; a ``réparable`` verdict is a point-in-time observation, never a
durable authorization — the repair primitive must re-verify under EXCLUSIVE
leases. Reason codes are stable ASCII identifiers safe for logs; no document
text, ACL value, payload or secret ever appears in this result.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Mapping

from .canonical_reconciliation import CanonicalIndexDivergence, _canonical_json


class HalfFailureVerdict(str, Enum):
    CLEAN = "propre"
    REPAIRABLE = "réparable"
    BLOCKED = "bloqué"


# Stable, log-safe ASCII reason codes (never a free-text or index-derived value).
REASON_CLEAN = "clean_fully_masked"
REASON_REPAIRABLE = "repairable_tombstone_false_to_true"
REASON_MISSING_POINTS = "blocked_missing_points"
REASON_UNEXPECTED_POINTS = "blocked_unexpected_points"
REASON_PAYLOAD_DIVERGENCE = "blocked_payload_divergence"
REASON_TOMBSTONE_NOT_STRICT_BOOL = "blocked_tombstone_not_strict_bool"
REASON_EMPTY_MANIFEST = "blocked_empty_manifest"
REASON_SCAN_INCOMPLETE = "blocked_scan_incomplete"
REASON_LEASE_UNAVAILABLE = "blocked_lease_unavailable_non_opposable"

_MISSING = object()


@dataclass(frozen=True)
class HalfFailureClassification:
    """Verdict + stable reason + opposability + a redacted divergence detail.

    ``opposable`` is False only when the observation could not be made under the
    required shared leases (set by the lease/scan layer), meaning the result is
    an explicitly non-authoritative diagnostic. ``divergence`` carries ONLY point
    ids and payload FIELD NAMES, with its own redacted repr/report; this result's
    scalars (verdict, reason code, opposable) are themselves log-safe.
    """

    verdict: HalfFailureVerdict
    reason: str
    opposable: bool
    divergence: CanonicalIndexDivergence


def _non_opposable(reason: str = REASON_LEASE_UNAVAILABLE) -> HalfFailureClassification:
    """A blocked, explicitly non-authoritative diagnostic (no observation made)."""
    return HalfFailureClassification(
        verdict=HalfFailureVerdict.BLOCKED, reason=reason, opposable=False,
        divergence=CanonicalIndexDivergence(0, 0, (), (), ()),
    )


def classify_half_failure_divergence(
    expected: Mapping[str, Mapping[str, Any]],
    observed: Mapping[str, Mapping[str, Any]],
    *,
    opposable: bool = True,
) -> HalfFailureClassification:
    """Classify a canonically-inactive document's index divergence, fail closed.

    ``expected``: canonical point id -> payload regenerated from the last-active
    (pre-mask) document by the approved chunker (its ``tombstone`` value is
    ignored here; the target end state is ``true``). ``observed``: point id ->
    payload read from Qdrant for that document. An empty manifest is NOT a pass.
    """
    missing = tuple(sorted(expected.keys() - observed.keys()))
    unexpected = tuple(sorted(observed.keys() - expected.keys()))
    divergent: list[tuple[str, tuple[str, ...]]] = []
    tombstone_false_seen = False
    tombstone_not_strict_bool = False

    for point_id in expected.keys() & observed.keys():
        expected_payload = expected[point_id]
        observed_payload = observed[point_id]
        # Compare EVERY field except `tombstone`, by canonical JSON so `true`
        # stays distinct from `1`. A field present on one side only, or any
        # value difference, is a blocking divergence (field NAMES only).
        fields = tuple(sorted(
            field
            for field in (expected_payload.keys() | observed_payload.keys()) - {"tombstone"}
            if field not in expected_payload or field not in observed_payload
            or _canonical_json(expected_payload[field]) != _canonical_json(observed_payload[field])
        ))
        if fields:
            divergent.append((point_id, fields))
            continue
        # Payload identical except `tombstone`: the flag must be a STRICT bool,
        # never null, absent, a string or an int (isinstance(True, int) traps).
        value = observed_payload.get("tombstone", _MISSING)
        if value is True:
            pass
        elif value is False:
            tombstone_false_seen = True
        else:
            tombstone_not_strict_bool = True

    divergence = CanonicalIndexDivergence(
        expected_point_count=len(expected),
        observed_point_count=len(observed),
        missing_point_ids=missing,
        unexpected_point_ids=unexpected,
        divergent_points=tuple(sorted(divergent)),
    )

    # Priority: an empty manifest is never a default pass; then structural set
    # divergence; then a bad tombstone type; only an exact, payload-identical
    # set with strict-bool tombstones yields clean/repairable.
    if not expected:
        verdict, reason = HalfFailureVerdict.BLOCKED, REASON_EMPTY_MANIFEST
    elif missing:
        verdict, reason = HalfFailureVerdict.BLOCKED, REASON_MISSING_POINTS
    elif unexpected:
        verdict, reason = HalfFailureVerdict.BLOCKED, REASON_UNEXPECTED_POINTS
    elif divergent:
        verdict, reason = HalfFailureVerdict.BLOCKED, REASON_PAYLOAD_DIVERGENCE
    elif tombstone_not_strict_bool:
        verdict, reason = HalfFailureVerdict.BLOCKED, REASON_TOMBSTONE_NOT_STRICT_BOOL
    elif tombstone_false_seen:
        verdict, reason = HalfFailureVerdict.REPAIRABLE, REASON_REPAIRABLE
    else:
        verdict, reason = HalfFailureVerdict.CLEAN, REASON_CLEAN

    return HalfFailureClassification(
        verdict=verdict, reason=reason, opposable=bool(opposable), divergence=divergence,
    )


class _HalfFailureScanError(RuntimeError):
    """An index scan could not be completed to a terminal, bounded, consistent read.

    Mapped to a BLOCKED(scan_incomplete) verdict: an incomplete/timed-out scan
    proves nothing, and in particular never implies the index was not mutated.
    """


_READBACK_BATCH = 256


def _scan_observed_points(
    client: Any, collection: str, *, expected_ids: set[str],
    tenant_id: str, document_id: str, page_size: int, surplus_budget: int,
) -> dict[str, dict[str, Any]]:
    """Read the document's points two ways, bounded, with no mutation.

    (a) retrieve each EXPECTED id by id (unfiltered): authoritative per-id
    payload, so an expected id reattached to another document shows up with a
    divergent ``document_id`` (never silently filtered away), and a missing id
    is detected. (b) scroll the (tenant, document) FILTER to its terminal cursor
    to catch EXTRA points attached to the document. Any shape, pagination,
    cursor or budget problem raises ``_HalfFailureScanError`` (fail closed).
    """
    retrieve = getattr(client, "retrieve_points", None)
    scroll = getattr(client, "scroll_filtered_page", None)
    if not callable(retrieve) or not callable(scroll):
        raise _HalfFailureScanError("Qdrant client lacks retrieve_points/scroll_filtered_page")

    observed: dict[str, dict[str, Any]] = {}
    ordered = sorted(expected_ids)
    for start in range(0, len(ordered), _READBACK_BATCH):
        batch = ordered[start:start + _READBACK_BATCH]
        points = retrieve(collection, batch, with_vector=False)
        if type(points) is not list or len(points) > len(batch):
            raise _HalfFailureScanError("retrieve_points returned an invalid batch")
        for point in points:
            if type(point) is not dict:
                raise _HalfFailureScanError("retrieve_points returned a non-dict point")
            point_id, payload = point.get("id"), point.get("payload")
            if type(point_id) is not str or point_id not in batch or point_id in observed or type(payload) is not dict:
                raise _HalfFailureScanError("retrieve_points returned an inconsistent point")
            observed[point_id] = payload

    query_filter = {"must": [
        {"key": "tenant_id", "match": {"value": tenant_id}},
        {"key": "document_id", "match": {"value": document_id}},
    ]}
    offset: str | int | None = None
    seen_offsets: set[str | int] = set()
    scanned = 0
    budget = len(expected_ids) + surplus_budget
    while True:
        page, next_offset = scroll(collection, query_filter=query_filter, limit=page_size, offset=offset)
        if type(page) is not list or len(page) > page_size:
            raise _HalfFailureScanError("scroll returned an invalid page")
        scanned += len(page)
        if scanned > budget:
            raise _HalfFailureScanError("document scroll exceeds the bounded budget")
        for point in page:
            if type(point) is not dict:
                raise _HalfFailureScanError("scroll returned a non-dict point")
            raw_id, payload = point.get("id"), point.get("payload")
            if (type(raw_id) not in (str, int)
                    or (type(raw_id) is str and not raw_id)
                    or (type(raw_id) is int and raw_id < 0)
                    or type(payload) is not dict):
                raise _HalfFailureScanError("scroll returned an invalid point")
            point_id = str(raw_id)
            # Keep the authoritative by-id payload; a filtered duplicate only
            # confirms membership. Extras (not expected) become observed and
            # the classifier reports them as unexpected.
            observed.setdefault(point_id, payload)
        if next_offset is None:
            return observed
        if (type(next_offset) not in (str, int) or not page or next_offset in seen_offsets):
            raise _HalfFailureScanError("invalid or repeated scroll cursor")
        seen_offsets.add(next_offset)
        offset = next_offset


def scan_and_classify_half_failure(
    client: Any, collection: str, expected_payloads: Mapping[str, Mapping[str, Any]],
    *, tenant_id: str, document_id: str, page_size: int = 100,
    surplus_budget: int = 1000, opposable: bool = True,
) -> HalfFailureClassification:
    """Scan Qdrant (bounded, no mutation) and classify, failing closed.

    Argument errors are programming errors and propagate; any scan/transport
    failure (timeout, partial read, pagination or budget problem) is caught and
    returned as BLOCKED(scan_incomplete) — never silently treated as clean, and
    never asserting the index was not mutated.
    """
    if type(collection) is not str or not collection:
        raise ValueError("collection is required")
    if type(page_size) is not int or not 1 <= page_size <= 1000:
        raise ValueError("page_size must be a bounded positive int")
    if type(surplus_budget) is not int or not 0 <= surplus_budget <= 100_000:
        raise ValueError("surplus_budget must be a bounded non-negative int")
    try:
        observed = _scan_observed_points(
            client, collection, expected_ids=set(expected_payloads),
            tenant_id=tenant_id, document_id=document_id,
            page_size=page_size, surplus_budget=surplus_budget,
        )
    except (_HalfFailureScanError, TimeoutError, ConnectionError, OSError):
        # Explicitly out-of-threat for a dry run: a timed-out or partial scan
        # proves nothing. Fail closed and do not claim the index is unchanged.
        return HalfFailureClassification(
            verdict=HalfFailureVerdict.BLOCKED, reason=REASON_SCAN_INCOMPLETE,
            opposable=bool(opposable), divergence=CanonicalIndexDivergence(
                len(expected_payloads), 0, (), (), ()),
        )
    return classify_half_failure_divergence(expected_payloads, observed, opposable=opposable)
