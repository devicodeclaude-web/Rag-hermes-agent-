"""Private monotone Qdrant step for an already-authorized half-failure.

This is NOT an eligibility decision or a repair orchestrator. The caller must
first prove the original confirmed ingestion, independent operator receipt,
live inactive canonical state and collection generation, then hold the
canonical exclusive guard AND the repository's document write lease. No
service/API calls this function. Only cooperative writers on one host are
excluded; Qdrant does not offer a transaction around the two scans and mark.
"""
from __future__ import annotations

import json
from typing import Any, Mapping
from uuid import UUID

from .half_failure_preflight import (
    HalfFailureVerdict, _scan_observed_points, classify_half_failure_divergence,
)


class HalfFailureRepairBlocked(RuntimeError):
    """No Qdrant write was attempted by this step; eligibility is not proven."""


class HalfFailureRepairUncertain(RuntimeError):
    """A mark was attempted; the index may have changed, so rescan before retry."""


def _repair_masked_points_under_lease(
    client: Any, collection: str, expected_payloads: Mapping[str, Mapping[str, Any]],
    *, tenant_id: str, document_id: str, owner_id: str,
) -> int:
    """Mark only existing `false` IDs after a strict dual scan, then rescan.

    This primitive cannot certify its supplied historical manifest or exclude
    direct writers. Never call it on the basis of a classifier verdict alone.
    The repository's lease-only private method is its sole in-repo caller.
    """
    try:
        if (type(expected_payloads) is not dict or not 0 < len(expected_payloads) <= 100_000
                or type(collection) is not str or not collection):
            raise ValueError("invalid expected manifest")
        expected: dict[str, dict[str, Any]] = {}
        for point_id, payload in expected_payloads.items():
            if (type(point_id) is not str or str(UUID(point_id)) != point_id
                    or type(payload) is not dict
                    or payload.get("tenant_id") != tenant_id
                    or payload.get("document_id") != document_id
                    or payload.get("owner_id") != owner_id
                    or payload.get("tombstone") is not False):
                raise ValueError("invalid canonical point")
            # Snapshot before mark: a client must not mutate the comparison
            # baseline through shared dict/list references.
            expected[point_id] = json.loads(json.dumps(
                payload, ensure_ascii=False, allow_nan=False,
            ))
        observed = _scan_observed_points(
            client, collection, expected_ids=set(expected),
            tenant_id=tenant_id, document_id=document_id,
            page_size=100, surplus_budget=1000,
        )
        verdict = classify_half_failure_divergence(expected, observed).verdict
        if verdict is HalfFailureVerdict.BLOCKED:
            raise HalfFailureRepairBlocked("index divergence blocks repair")
        if verdict is HalfFailureVerdict.CLEAN:
            return 0
        to_mark = sorted(point_id for point_id, payload in observed.items()
                         if payload["tombstone"] is False)
        if not to_mark or not callable(getattr(client, "mark_points_tombstoned", None)):
            raise HalfFailureRepairBlocked("index mark unavailable")
    except HalfFailureRepairBlocked:
        raise
    except Exception:
        # The first scan can fail for any reason, including a hostile payload.
        # No mark was attempted by this function, but the index is not proven.
        raise HalfFailureRepairBlocked("index preflight unavailable") from None

    try:
        client.mark_points_tombstoned(collection, to_mark)
        after = _scan_observed_points(
            client, collection, expected_ids=set(expected),
            tenant_id=tenant_id, document_id=document_id,
            page_size=100, surplus_budget=1000,
        )
        if classify_half_failure_divergence(expected, after).verdict is not HalfFailureVerdict.CLEAN:
            raise ValueError("post-mark scan is not clean")
        return len(to_mark)
    except Exception:
        # A timeout can complete late. Do not claim an unaffected index and do
        # not leak a remote exception containing payloads, credentials or URL.
        raise HalfFailureRepairUncertain("index mark outcome uncertain; reconciliation required") from None