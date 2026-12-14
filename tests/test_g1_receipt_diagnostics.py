from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from rag_hermes.g1_receipt_diagnostics import summarize_g1_receipt


def receipt_for(records: list[dict], *, legacy: bool = False) -> dict:
    if legacy:
        records = [{key: value for key, value in record.items() if key != "failure_code"}
                   for record in records]
    statuses = [{"case_id": record["case_id"], "status": record["status"]}
                for record in records]
    report = {
        "configuration": "G1", "status": "intermediate_g1_rag_campaign",
        "corpus": {"track": "human-154"},
        "quality_gate_passed": False,
        "metrics": {
            "case_count": len(records),
            "backend_error_count": sum(r["status"] == "backend_error" for r in records),
            "executed_case_count": sum(r["status"] != "backend_error" for r in records),
            "acl_error_count": 0, "security_gate_passed": False,
        },
        "terminal_statuses": statuses, "answer_records": records,
    }
    digest = hashlib.sha256(json.dumps(
        report, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")).hexdigest()
    return {
        "schema_version": "gpu_execution_receipt.v2", "status": "completed",
        "started_utc": "2026-12-14T01:00:00Z", "finished_utc": "2026-12-14T01:01:00Z",
        "command": ["python", "run.py"], "cwd": "/work", "environment": {},
        "exit_code": 0, "report": report,
        "report_encoding": "canonical-json-utf8",
        "report_sha256_scope": "receipt.report canonical-json-utf8",
        "report_sha256": digest,
    }


def record(case_id: str, status: str, code: str | None = None) -> dict:
    return {
        "case_id": case_id, "status": status, "failure_code": code,
        "answer": None if status == "backend_error" else "SECRET ANSWER",
        "citations": [] if status == "backend_error" else [{"quote": "SECRET QUOTE"}],
        "question": "SECRET QUESTION", "did_abstain": status == "abstained",
    }


def recalculate_report_hash(receipt: dict) -> None:
    report = receipt["report"]
    receipt["report_sha256"] = hashlib.sha256(json.dumps(
        report, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")).hexdigest()


class G1ReceiptDiagnosticsTests(unittest.TestCase):
    def test_counts_only_codes_from_valid_receipt_without_answer_text(self) -> None:
        receipt = receipt_for([
            record("q1", "answered"),
            record("q2", "backend_error", "generator_missing_citations"),
            record("q3", "backend_error", "generator_out_of_window_citations"),
        ])
        summary = summarize_g1_receipt(receipt)
        self.assertEqual(summary["status_counts"], {
            "answered": 1, "abstained": 0, "backend_error": 2,
        })
        self.assertEqual(summary["failure_codes"], {
            "generator_missing_citations": 1,
            "generator_out_of_window_citations": 1,
        })
        self.assertTrue(summary["diagnostics_available"])
        self.assertNotIn("reported_quality_gate_passed", summary)
        self.assertNotIn("reported_security_gate_passed", summary)
        serialized = json.dumps(summary)
        for secret in ("SECRET ANSWER", "SECRET QUOTE", "SECRET QUESTION", "q1"):
            self.assertNotIn(secret, serialized)

    def test_legacy_receipt_has_no_inferred_failure_codes(self) -> None:
        receipt = receipt_for([
            record("q1", "answered"),
            record("q2", "backend_error", "generator_missing_citations"),
        ], legacy=True)
        summary = summarize_g1_receipt(receipt)
        self.assertFalse(summary["diagnostics_available"])
        self.assertIsNone(summary["failure_codes"])
        self.assertEqual(summary["status_counts"]["backend_error"], 1)

    def test_tampered_receipt_is_rejected(self) -> None:
        receipt = receipt_for([record("q1", "answered")])
        receipt["report"]["answer_records"][0]["status"] = "backend_error"
        with self.assertRaisesRegex(ValueError, "receipt"):
            summarize_g1_receipt(receipt)

    def test_hash_valid_receipt_with_unhashable_status_fails_cleanly(self) -> None:
        for invalid in (["backend_error"], {"status": "backend_error"}):
            with self.subTest(invalid=invalid):
                receipt = receipt_for([record("q1", "answered")])
                receipt["report"]["answer_records"][0]["status"] = invalid
                receipt["report"]["terminal_statuses"][0]["status"] = invalid
                recalculate_report_hash(receipt)
                with self.assertRaisesRegex(ValueError, "status alignment"):
                    summarize_g1_receipt(receipt)

    def test_hash_valid_mismatched_metrics_and_record_status_are_rejected(self) -> None:
        for mutate in (
            lambda r: r["metrics"].__setitem__("backend_error_count", 1),
            lambda r: r["terminal_statuses"][0].__setitem__("status", "abstained"),
            lambda r: r["answer_records"].append(r["answer_records"][0].copy()),
        ):
            with self.subTest(mutate=mutate):
                receipt = receipt_for([record("q1", "answered")])
                mutate(receipt["report"])
                recalculate_report_hash(receipt)
                with self.assertRaisesRegex(ValueError, "G1 receipt report"):
                    summarize_g1_receipt(receipt)

    def test_mixed_or_unknown_failure_code_is_rejected(self) -> None:
        for mutate in (
            lambda r: r[0].pop("failure_code"),
            lambda r: r[0].__setitem__("failure_code", "SECRET PROVIDER MESSAGE"),
            lambda r: r[1].__setitem__("failure_code", "generator_unavailable"),
        ):
            with self.subTest(mutate=mutate):
                receipt = receipt_for([
                    record("q1", "backend_error", "generator_missing_citations"),
                    record("q2", "answered"),
                ])
                mutate(receipt["report"]["answer_records"])
                recalculate_report_hash(receipt)
                with self.assertRaisesRegex(ValueError, "G1 receipt report"):
                    summarize_g1_receipt(receipt)

    def test_self_hashed_contradictory_gates_are_never_reported(self) -> None:
        receipt = receipt_for([
            record("q1", "backend_error", "generator_missing_citations")
        ])
        receipt["report"]["metrics"]["leak_count"] = 1
        receipt["report"]["metrics"]["security_gate_passed"] = True
        receipt["report"]["quality_gate_passed"] = True
        recalculate_report_hash(receipt)
        summary = summarize_g1_receipt(receipt)
        self.assertEqual(summary["failure_codes"], {"generator_missing_citations": 1})
        self.assertEqual(set(summary), {
            "status_counts", "diagnostics_available", "failure_codes",
        })

    def test_cli_prints_no_raw_answers(self) -> None:
        receipt = receipt_for([record("q1", "answered")])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "receipt.json"
            path.write_text(json.dumps(receipt), encoding="utf-8")
            completed = subprocess.run(
                [sys.executable, "scripts/summarize_g1_receipt.py", "--receipt", str(path)],
                text=True, capture_output=True, check=False,
            )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(json.loads(completed.stdout)["status_counts"]["answered"], 1)
        self.assertNotIn("SECRET", completed.stdout + completed.stderr)
