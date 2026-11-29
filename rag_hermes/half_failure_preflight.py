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

The classifier itself is pure and side-effect free. This module also supplies
no-create shared lease and bounded scan primitives; they do not establish
historical ingestion eligibility or authorize a write. A `réparable` shape is
only a point-in-time observation; any eventual repair must re-verify under
EXCLUSIVE leases. Reason codes are stable ASCII identifiers safe for logs; no
document text, ACL value, payload or secret ever appears in this result.
"""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, replace
from enum import Enum
import os
from pathlib import Path
from typing import Any, Mapping

from .canonical_registry import canonical_read_lease_no_create
from .canonical_reconciliation import CanonicalIndexDivergence, _canonical_json
from .qdrant_write_lock import (
    DocumentLeaseUnavailable, DocumentWriteLockTimeout, document_read_lease,
)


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


class _HalfFailureLease:
    """Process-bound proof of two *currently held* cooperating shared leases.

    Local scope only: not proof against direct Qdrant writes, other hosts, or
    historical ingestion. ``fork`` closes inherited descriptors, so an inherited
    token must become invalid even if the caller remains inside ``with``.
    """
    __slots__ = ("pid", "collection", "tenant_id", "document_id", "active")

    def __init__(self, collection: str, tenant_id: str, document_id: str):
        self.pid = os.getpid()
        self.collection = collection
        self.tenant_id = tenant_id
        self.document_id = document_id
        self.active = True

    def valid_for(self, collection: str, tenant_id: str, document_id: str) -> bool:
        return (self.active and self.pid == os.getpid()
                and self.collection == collection and self.tenant_id == tenant_id
                and self.document_id == document_id)


@contextmanager
def half_failure_read_leases(
    store_dir: str | Path, lock_dir: str | Path,
    collection: str, tenant_id: str, document_id: str,
):
    """Hold both existing shared leases, strictly canonical -> document.

    No lock or directory is created. If either lock is absent, the caller must
    map its dedicated unavailable error to a blocked, non-opposable diagnosis.
    Both leases remain held without a gap across the caller's entire body.
    This does not exclude direct Qdrant writers or other hosts.
    """
    with canonical_read_lease_no_create(store_dir):
        with ExitStack() as stack:
            try:
                stack.enter_context(document_read_lease(
                    lock_dir, collection, tenant_id, document_id, timeout=0,
                ))
            except DocumentWriteLockTimeout:
                raise DocumentLeaseUnavailable("document read lease contended") from None
            lease = _HalfFailureLease(collection, tenant_id, document_id)
            try:
                yield lease
            finally:
                lease.active = False


@dataclass(frozen=True)
class HalfFailureClassification:
    """Verdict + stable reason + opposability + a redacted divergence detail.

    ``opposable`` is True only for a complete scan whose scoped, process-bound
    canonical→document lease token remained valid before and after reading.
    Raw/pure classification is ALWAYS non-opposable; a missing, contended,
    expired or fork-inherited lease cannot assert protection. Even True is only
    single-host cooperative, point-in-time observation: no historical-ingestion
    eligibility and no exclusion of direct/remote Qdrant writers. ``divergence``
    carries ONLY point ids and payload FIELD NAMES, with its own redacted
    repr/report; scalars are log-safe.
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
        verdict=verdict, reason=reason, opposable=False, divergence=divergence,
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

    retrieved_ids = set(observed)
    query_filter = {"must": [
        {"key": "tenant_id", "match": {"value": tenant_id}},
        {"key": "document_id", "match": {"value": document_id}},
    ]}
    offset: str | int | None = None
    seen_offsets: set[str | int] = set()
    scanned = 0
    filtered_ids: set[str] = set()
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
            if point_id in filtered_ids:
                raise _HalfFailureScanError("duplicate id in filtered scroll")
            filtered_ids.add(point_id)
            # Two independent Qdrant reads must agree on document membership.
            # A by-id point moved to another document is still retained for
            # strict payload-divergence reporting, never silently filtered.
            if (type(payload.get("tenant_id")) is not str or payload["tenant_id"] != tenant_id
                    or type(payload.get("document_id")) is not str or payload["document_id"] != document_id):
                raise _HalfFailureScanError("filtered point does not match requested document")
            if point_id in expected_ids and point_id not in retrieved_ids:
                raise _HalfFailureScanError("expected id found only by filtered scroll")
            if point_id in observed and _canonical_json(observed[point_id]) != _canonical_json(payload):
                raise _HalfFailureScanError("by-id and filtered payloads disagree")
            observed.setdefault(point_id, payload)
        if next_offset is None:
            for point_id in expected_ids & observed.keys():
                payload = observed[point_id]
                if (type(payload.get("tenant_id")) is str and payload["tenant_id"] == tenant_id
                        and type(payload.get("document_id")) is str and payload["document_id"] == document_id
                        and point_id not in filtered_ids):
                    raise _HalfFailureScanError("by-id point absent from filtered scroll")
            return observed
        if (type(next_offset) not in (str, int) or not page or next_offset in seen_offsets):
            raise _HalfFailureScanError("invalid or repeated scroll cursor")
        seen_offsets.add(next_offset)
        offset = next_offset


def scan_and_classify_half_failure(
    client: Any, collection: str, expected_payloads: Mapping[str, Mapping[str, Any]],
    *, tenant_id: str, document_id: str, page_size: int = 100,
    surplus_budget: int = 1000, lease: _HalfFailureLease | None = None,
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
    if lease is not None and (type(lease) is not _HalfFailureLease
                              or not lease.valid_for(collection, tenant_id, document_id)):
        return _non_opposable()
    try:
        observed = _scan_observed_points(
            client, collection, expected_ids=set(expected_payloads),
            tenant_id=tenant_id, document_id=document_id,
            page_size=page_size, surplus_budget=surplus_budget,
        )
        # Classification shares the fail-closed boundary with the scan.
        result = classify_half_failure_divergence(expected_payloads, observed)
        if lease is not None and not lease.valid_for(collection, tenant_id, document_id):
            return _non_opposable()
        if lease is not None and result.verdict is not HalfFailureVerdict.BLOCKED:
            return replace(result, opposable=True)
        return result
    except (_HalfFailureScanError, TimeoutError, ConnectionError, OSError, RuntimeError, ValueError):
        # Explicitly out-of-threat for a dry run: a timed-out or partial scan
        # proves nothing. Fail closed and do not claim the index is unchanged.
        return HalfFailureClassification(
            verdict=HalfFailureVerdict.BLOCKED, reason=REASON_SCAN_INCOMPLETE,
            opposable=False, divergence=CanonicalIndexDivergence(
                len(expected_payloads), 0, (), (), ()),
        )
