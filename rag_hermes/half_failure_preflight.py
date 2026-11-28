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
