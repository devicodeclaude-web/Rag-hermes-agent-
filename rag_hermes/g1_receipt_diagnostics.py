"""Bounded, content-free aggregation of a self-consistent G1 v2 receipt.

This summarizes a report's declared failure codes, not independently verified
causes. No model, Qdrant, manifest, or human-review verdict is consulted.
"""
from __future__ import annotations

from collections import Counter

from .execution_receipt import validate_consumable_receipt_v2
from .g1_audited_candidates import G1_FAILURE_CODES


def summarize_g1_receipt(receipt: object) -> dict[str, object]:
    """Return status and diagnostic counts only; never text, IDs, or gates."""
    validated = validate_consumable_receipt_v2(receipt)
    report = validated["report"]
    if (
        report.get("configuration") != "G1"
        or report.get("status") != "intermediate_g1_rag_campaign"
        or type(report.get("corpus")) is not dict
        or report["corpus"].get("track") != "human-154"
    ):
        raise ValueError("G1 receipt report identity mismatch")
    metrics = report.get("metrics")
    records = report.get("answer_records")
    statuses = report.get("terminal_statuses")
    if (type(metrics) is not dict or type(records) is not list
            or type(statuses) is not list or not records or len(statuses) != len(records)):
        raise ValueError("G1 receipt report records are invalid")
    if (type(report.get("quality_gate_passed")) is not bool
            or type(metrics.get("security_gate_passed")) is not bool):
        raise ValueError("G1 receipt report gates are invalid")

    counts: Counter[str] = Counter()
    codes: Counter[str] = Counter()
    has_codes = []
    seen: set[str] = set()
    for record, terminal in zip(records, statuses):
        if type(record) is not dict or type(terminal) is not dict:
            raise ValueError("G1 receipt report record is invalid")
        case_id = record.get("case_id")
        status = record.get("status")
        if (type(case_id) is not str or not case_id or case_id in seen
                or type(terminal.get("case_id")) is not str
                or terminal["case_id"] != case_id
                or terminal.get("status") != status
                or type(status) is not str
                or status not in {"answered", "abstained", "backend_error"}
                or type(record.get("did_abstain")) is not bool):
            raise ValueError("G1 receipt report status alignment is invalid")
        seen.add(case_id)
        has_codes.append("failure_code" in record)
        code = record.get("failure_code")
        if status == "backend_error":
            if (record["did_abstain"] is not False
                    or record.get("answer") is not None
                    or record.get("citations") != []):
                raise ValueError("G1 receipt report failure record is invalid")
            if "failure_code" in record:
                if type(code) is not str or code not in G1_FAILURE_CODES:
                    raise ValueError("G1 receipt report failure code is invalid")
                codes[code] += 1
        elif (record["did_abstain"] != (status == "abstained")
              or type(record.get("answer")) is not str
              or not record["answer"]
              or type(record.get("citations")) is not list
              or (status == "answered" and not record["citations"])
              or (status == "abstained" and record["citations"])
              or code is not None):
            raise ValueError("G1 receipt report successful record is invalid")
        counts[status] += 1
    if any(has_codes) != all(has_codes):
        raise ValueError("G1 receipt report has mixed diagnostic versions")
    expected = {
        "case_count": len(records),
        "backend_error_count": counts["backend_error"],
        "executed_case_count": counts["answered"] + counts["abstained"],
        "acl_error_count": 0,
    }
    if any(type(metrics.get(key)) is not int or metrics[key] != value
           for key, value in expected.items()):
        raise ValueError("G1 receipt report metrics mismatch")
    return {
        "status_counts": {status: counts[status] for status in
                          ("answered", "abstained", "backend_error")},
        "diagnostics_available": all(has_codes),
        "failure_codes": dict(sorted(codes.items())) if all(has_codes) else None,
    }
