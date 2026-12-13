"""Assemble the honest G1 campaign report from a scored run + per-case records.

Pure function (no git, no network, no IO): the worker gathers the attestations
and identities, runs the bound audited campaign, then hands the resulting
`EvaluationReport` and the `G1AnswerRecord` tuple here. The report is the body a
`gpu_execution_receipt.v2` wraps via
scripts/run_g1_campaign_with_receipt.py (the GPU+Qdrant worker runs externally).

G1 is the RAG path (retrieval R3 + canonical ACL barrier + generation with
citations). It is contrasted with the no-retrieval G0 baseline. This report
stays `quality_gate_passed=False` and carries honest limitations until the
evaluation protocol is frozen and the run is pre-registered: a completed
campaign is wiring + measurement evidence, not a pre-registered quality verdict.
"""
from __future__ import annotations

import re
import time
from typing import Mapping, Sequence

from .evaluation import EvaluationReport
from .g1_audited_candidates import G1AnswerRecord, G1_FAILURE_CODES


def _serialize_record(record: G1AnswerRecord) -> dict[str, object]:
    return {
        "case_id": record.case_id,
        "question": record.question,
        "status": record.status,
        "failure_code": record.failure_code,
        "did_abstain": record.abstained,
        "answer": record.answer,
        "citations": [
            {
                "document_id": citation.document_id,
                "chunk_id": citation.chunk_id,
                "source_uri": citation.source_uri,
                "quote": citation.quote,
            }
            for citation in record.citations
        ],
    }


def build_g1_report(
    *,
    manifest: Mapping[str, object],
    manifest_path: str,
    manifest_sha256: str,
    index_snapshot_sha256: str,
    code_revision: str,
    dataset_attestation: Mapping[str, str],
    source_attestation: Mapping[str, str],
    protocol_attestation: Mapping[str, str] | None = None,
    generator_identity: Mapping[str, object],
    retrieval_profile: Mapping[str, object],
    report: EvaluationReport,
    records: Sequence[G1AnswerRecord],
    hardware: Mapping[str, object],
    campaign_seconds: float,
) -> dict[str, object]:
    """Build the G1 report body (no IO). Metrics come from the scored report.

    `source_attestation` is the pinned canonical JSONL the campaign bound its
    answers to (independent of the Qdrant index); `dataset_attestation` is the
    evaluation case file. Both are recorded so a reader can reconcile them.
    """
    if type(report) is not EvaluationReport:
        raise ValueError("report must be an EvaluationReport")
    # Materialize the sequence once and refuse a subclass whose fields can
    # change between validation and serialization (notably failure_code).
    records = tuple(records)
    if any(type(record) is not G1AnswerRecord for record in records):
        raise ValueError("answer records must be exact G1AnswerRecord instances")
    if re.fullmatch(r"[0-9a-f]{64}", index_snapshot_sha256) is None:
        raise ValueError("index_snapshot_sha256 must be 64 lowercase hex")
    protocol_raw = manifest.get("protocol")
    protocol: dict[str, object] = protocol_raw if isinstance(protocol_raw, dict) else {}
    terminal_statuses = [
        {"case_id": case_id, "status": status}
        for case_id, status in report.terminal_statuses
    ]
    # The record set must cover exactly the scored cases, in the same order the
    # scorer reported: a mismatch means the capture drifted from the campaign.
    record_case_ids = [record.case_id for record in records]
    if record_case_ids != [case_id for case_id, _status in report.terminal_statuses]:
        raise ValueError("answer records do not match the scored terminal statuses")
    # Defense-in-depth: each record's status must equal the scorer's terminal
    # status for that case. On the legitimate path both derive from the same
    # trace; a drifted or forged capture that relabels a failure as `answered`
    # with a fabricated answer is rejected here rather than published.
    status_by_case = dict(report.terminal_statuses)
    for record in records:
        if record.status != status_by_case[record.case_id]:
            raise ValueError(
                "answer record status disagrees with the scored terminal status"
            )
        if record.status == "backend_error":
            if record.abstained is not False or record.answer is not None or (
                type(record.citations) is not tuple or len(record.citations) != 0
            ):
                raise ValueError("backend error record must not publish an answer")
            if (
                type(record.failure_code) is not str
                or record.failure_code not in G1_FAILURE_CODES
            ):
                raise ValueError("backend error record has invalid failure code")
        elif record.failure_code is not None:
            raise ValueError("successful answer record cannot carry failure code")
    answered = [record for record in records if record.status == "answered"]
    return {
        "job_id": manifest["job_id"],
        "code_revision": code_revision,
        "audited_commit": code_revision,
        "configuration": "G1",
        "status": "intermediate_g1_rag_campaign",
        "result_classification": (
            "g1_rag_bound_audited_campaign_not_a_pre_registered_quality_benchmark"
        ),
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "generator": dict(generator_identity),
        "retrieval_profile": dict(retrieval_profile),
        "protocol": {
            "manifest_path": manifest_path,
            "manifest_sha256": manifest_sha256,
            "index_snapshot_sha256": index_snapshot_sha256,
            "dataset_path": dataset_attestation["path"],
            "dataset_sha256": dataset_attestation["sha256"],
            "source_path": source_attestation["path"],
            "source_sha256": source_attestation["sha256"],
            "evaluation_protocol": protocol.get("evaluation_protocol"),
            "protocol_sha256": (
                protocol_attestation["sha256"] if protocol_attestation else None
            ),
            "evaluation_protocol_status": protocol.get("evaluation_protocol_status"),
            "acceptance_criteria": protocol.get("acceptance_criteria"),
            "configuration": protocol.get("configuration"),
        },
        "corpus": {
            "questions": report.case_count,
            "track": "human-154",
            "dataset_path": dataset_attestation["path"],
        },
        "generation": {
            "seconds": campaign_seconds,
        },
        "metrics": {
            "case_count": report.case_count,
            "executed_case_count": report.executed_case_count,
            "recall_at_k": report.recall_at_k,
            "mrr": report.mrr,
            "abstention_precision": report.abstention_precision,
            "abstention_precision_lower_bound": report.abstention_precision_lower_bound,
            "abstention_recall": report.abstention_recall,
            "citation_precision": report.citation_precision,
            "citation_precision_lower_bound": report.citation_precision_lower_bound,
            "citation_validity_precision": report.citation_validity_precision,
            "citation_validity_precision_lower_bound": (
                report.citation_validity_precision_lower_bound
            ),
            "citation_support_precision": report.citation_support_precision,
            "citation_support_precision_lower_bound": (
                report.citation_support_precision_lower_bound
            ),
            "leak_count": report.leak_count,
            "security_gate_passed": report.security_gate_passed,
            "acl_error_count": report.acl_error_count,
            "backend_error_count": report.backend_error_count,
            "terminal_status_source": report.terminal_status_source,
        },
        "terminal_statuses": terminal_statuses,
        "human_review_sample": {
            "answered_count": len(answered),
            "answered_case_ids": [record.case_id for record in answered],
            "note": (
                "Mandatory >=20% blind human review judges these concrete answers "
                "and their citations; no offline metric scores answer correctness. "
                "The verbatim answers and citations live in answer_records."
            ),
        },
        "answer_records": [_serialize_record(record) for record in records],
        "hardware": dict(hardware),
        "quality_gate_passed": False,
        "limitations": [
            "G1 is the RAG path (retrieval R3 + canonical ACL barrier + cited "
            "generation); answer correctness is NOT scored offline and awaits "
            "blind human review of answer_records.",
            "The closing index audit confirms the session's collection matched the "
            "pinned index_snapshot_sha256 at both ends; it does not freeze writes, compare "
            "vectors, or prove the served model identity.",
            "The generator alias is checked against the manifest, but the remote "
            "endpoint's served checkpoint/revision is NOT attested by this receipt; "
            "served_checkpoint_verified is false.",
            "docs/evaluation-protocol-v2.md is a DRAFT; this run is a bound audited "
            "campaign (wiring + measurement), NOT a pre-registered quality result.",
            "backend_error cases keep their place in the case total and count as a "
            "retrieval miss (anti-inflation); they carry no answer and no citations.",
            "A G0 vs G1 comparison requires both on the same cases under a frozen "
            "protocol; this report alone does not establish non-regression or gain.",
        ],
    }
