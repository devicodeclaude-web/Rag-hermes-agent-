"""build_g1_report: forme du rapport G1 a partir d'un run reel (clients factices)."""
from __future__ import annotations

from dataclasses import asdict, replace
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from rag_hermes.acl import AuthorizationContext
from rag_hermes.generator import GenerationError, OpenAICompatibleGenerator
from rag_hermes.g1_audited_candidates import (
    G1AnswerRecord,
    run_bound_audited_g1_campaign_with_records,
)
from rag_hermes.g1_report import build_g1_report
from rag_hermes.index_integrity import verify_index_snapshot
from rag_hermes.ingestion import Document, chunk_document
from rag_hermes.qdrant_store import chunk_to_point
from tests.test_evaluation_runner import (
    DOC_CONTENT, _answerable_case, _documents, _manifest,
)
from tests.test_g1_audited_candidate_window import (
    FakeAuditClient, FakeQueryClient, FakeReranker, FakeTokenizer,
)


def _run_real_campaign(generator):
    temp = TemporaryDirectory()
    path = Path(temp.name) / "documents.jsonl"
    document = Document(
        document_id="guide", content=DOC_CONTENT, tenant_id="public",
        visibility="public", owner_id="system", allowed_groups=(),
        allowed_users=(), classification=0, doc_version=1,
        source_uri="synthetic://guide",
    )
    path.write_text(json.dumps(asdict(document)) + "\n", encoding="utf-8")
    source_sha = hashlib.sha256(path.read_bytes()).hexdigest()
    chunks = chunk_document(document)
    points = [chunk_to_point(chunk, [1.0, 0.0]) for chunk in chunks]
    manifest_sha = verify_index_snapshot(chunks, points).payload_sha256
    events: list[tuple[object, ...]] = []
    audit = FakeAuditClient(points, events)
    query = FakeQueryClient(points, events)

    def make_audit(url, *, api_key=""):
        return audit

    def make_query(url, *, api_key=""):
        return query

    with patch(
        "rag_hermes.g1_audited_candidates.QdrantAuditClient", side_effect=make_audit,
    ), patch(
        "rag_hermes.g1_audited_candidates.QdrantRestClient", side_effect=make_query,
    ):
        result = run_bound_audited_g1_campaign_with_records(
            base_url="http://localhost:6333", collection="audited_chunks",
            source_path=path, expected_source_sha256=source_sha,
            expected_manifest_sha256=manifest_sha, chunker=chunk_document,
            embed_hybrid=lambda question: ([1.0, 0.0], {"7": 0.5}),
            reranker=FakeReranker(events), tokenizer=FakeTokenizer(),
            generator=generator, cases=[_answerable_case()], documents=_documents(),
            manifest=_manifest(),
            context_for_case=lambda case: AuthorizationContext(
                "public", "evaluator", (), 0,
            ),
            k=1, top_k=1,
        )
    temp.cleanup()
    return result


def _manifest_block():
    return {
        "job_id": "g1-human-154-intermediate-v1",
        "protocol": {
            "evaluation_protocol": "docs/evaluation-protocol-v2.md",
            "evaluation_protocol_status": "DRAFT_not_frozen_run_is_not_pre_registered",
            "acceptance_criteria": "docs/acceptance-criteria.md",
            "configuration": "G1",
        },
    }


def _build(report, records, **overrides):
    kwargs = dict(
        manifest=_manifest_block(),
        manifest_path="manifests/gpu/g1-human-154.json",
        manifest_sha256="a" * 64,
        index_snapshot_sha256="e" * 64,
        code_revision="b" * 40,
        dataset_attestation={"path": "data/benchmark/dataset-v2-human-154.jsonl", "sha256": "c" * 64},
        source_attestation={"path": "data/benchmark/g1-source.jsonl", "sha256": "d" * 64},
        protocol_attestation=None,
        generator_identity={"repo_id": "Qwen/Qwen2.5-7B-Instruct", "revision": "a09a354"},
        retrieval_profile={"stage": "R3", "top_k": 8, "reranked": True},
        report=report,
        records=records,
        hardware={"python": "3.13"},
        campaign_seconds=1.5,
    )
    kwargs.update(overrides)
    return build_g1_report(**kwargs)


class BuildG1ReportTests(unittest.TestCase):
    def test_answered_case_report_carries_metrics_records_and_honest_flags(self):
        report, records = _run_real_campaign(
            lambda question, evidence: "Installez avec pipx [S1].",
        )
        body = _build(report, records)
        self.assertEqual(body["configuration"], "G1")
        self.assertEqual(body["status"], "intermediate_g1_rag_campaign")
        self.assertFalse(body["quality_gate_passed"])
        self.assertEqual(body["metrics"]["case_count"], 1)
        self.assertEqual(body["metrics"]["recall_at_k"], 1.0)
        self.assertTrue(body["metrics"]["security_gate_passed"])
        self.assertEqual(len(body["answer_records"]), 1)
        record = body["answer_records"][0]
        self.assertEqual(record["case_id"], "q-1")
        self.assertEqual(record["status"], "answered")
        self.assertEqual(record["answer"], "Installez avec pipx [S1].")
        self.assertIsNone(record["failure_code"])
        self.assertEqual(record["citations"][0]["document_id"], "guide")
        self.assertEqual(body["human_review_sample"]["answered_count"], 1)
        self.assertEqual(body["protocol"]["source_sha256"], "d" * 64)
        self.assertEqual(body["protocol"]["index_snapshot_sha256"], "e" * 64)
        self.assertEqual(
            body["protocol"]["evaluation_protocol_status"],
            "DRAFT_not_frozen_run_is_not_pre_registered",
        )
        self.assertIsNone(body["protocol"]["protocol_sha256"])

    def test_backend_error_case_is_in_records_with_no_answer(self):
        report, records = _run_real_campaign(
            lambda question, evidence: "Sans source",
        )
        body = _build(report, records)
        self.assertEqual(body["metrics"]["backend_error_count"], 1)
        record = body["answer_records"][0]
        self.assertEqual(record["status"], "backend_error")
        self.assertIsNone(record["answer"])
        self.assertEqual(record["citations"], [])
        self.assertEqual(record["failure_code"], "zero_valid_citations")
        self.assertEqual(body["human_review_sample"]["answered_count"], 0)

    def test_forged_failure_code_is_rejected_before_publication(self):
        report, records = _run_real_campaign(
            lambda question, evidence: "Sans source",
        )
        secret = "CAUSE-DETAIL-MUST-NOT-LEAK"
        forged = tuple(replace(record, failure_code=secret) for record in records)
        with self.assertRaisesRegex(ValueError, "failure code") as caught:
            _build(report, forged)
        self.assertNotIn(secret, str(caught.exception))

    def test_answered_record_cannot_carry_failure_code(self):
        report, records = _run_real_campaign(
            lambda question, evidence: "Installez avec pipx [S1].",
        )
        forged = tuple(replace(record, failure_code="other_generation_error") for record in records)
        with self.assertRaisesRegex(ValueError, "failure code"):
            _build(report, forged)

    def test_backend_error_record_cannot_publish_forged_answer(self):
        report, records = _run_real_campaign(
            lambda question, evidence: "Sans source",
        )
        forged = tuple(replace(record, answer="FORGED-ANSWER [S1]") for record in records)
        with self.assertRaisesRegex(ValueError, "backend error record"):
            _build(report, forged)

    def test_subclass_cannot_swap_validated_code_for_raw_secret(self):
        report, records = _run_real_campaign(
            lambda question, evidence: "Sans source",
        )
        secret = "CAUSE-DETAIL-MUST-NOT-LEAK"

        class ShiftingRecord(G1AnswerRecord):
            def __getattribute__(self, name):
                if name == "failure_code":
                    reads = object.__getattribute__(self, "reads") + 1
                    object.__setattr__(self, "reads", reads)
                    return "zero_valid_citations" if reads <= 2 else secret
                return super().__getattribute__(name)

        original = records[0]
        shifting = ShiftingRecord(
            original.case_id, original.question, original.status,
            original.abstained, original.answer, original.citations,
            original.failure_code,
        )
        object.__setattr__(shifting, "reads", 0)
        with self.assertRaisesRegex(ValueError, "G1AnswerRecord") as caught:
            _build(report, (shifting,))
        self.assertNotIn(secret, str(caught.exception))

    def test_unknown_generator_exception_text_is_not_in_report(self):
        secret = "CAUSE-DETAIL-MUST-NOT-LEAK"
        def generator(question, evidence):
            raise GenerationError(secret)

        report, records = _run_real_campaign(generator)
        body = _build(report, records)
        self.assertEqual(body["answer_records"][0]["failure_code"], "other_generation_error")
        self.assertNotIn(secret, json.dumps(body))
        self.assertEqual(body["metrics"]["backend_error_count"], 1)
        self.assertFalse(body["metrics"]["security_gate_passed"])

    def test_generator_citation_diagnostics_reach_report_without_rejected_text(self):
        for generated, expected_code in (
            ("Sans source", "generator_missing_citations"),
            ("Réponse [S42]", "generator_out_of_window_citations"),
        ):
            with self.subTest(expected_code=expected_code):
                def transport(request, *, timeout):
                    return json.dumps({
                        "choices": [{"message": {"content": generated}}]
                    }).encode("utf-8")

                generator = OpenAICompatibleGenerator(
                    base_url="http://127.0.0.1:8000/v1", model="test-model",
                    transport=transport,
                )
                report, records = _run_real_campaign(generator)
                body = _build(report, records)
                self.assertEqual(body["metrics"]["backend_error_count"], 1)
                self.assertFalse(body["metrics"]["security_gate_passed"])
                self.assertFalse(body["quality_gate_passed"])
                self.assertEqual(body["terminal_statuses"], [
                    {"case_id": "q-1", "status": "backend_error"},
                ])
                record = body["answer_records"][0]
                self.assertEqual(record["failure_code"], expected_code)
                self.assertIsNone(record["answer"])
                self.assertEqual(record["citations"], [])
                self.assertNotIn(generated, json.dumps(body))

    def test_report_body_is_strict_canonical_json_serializable(self):
        report, records = _run_real_campaign(
            lambda question, evidence: "Installez avec pipx [S1].",
        )
        body = _build(report, records)
        # Must round-trip through the same canonical encoding the receipt uses.
        encoded = json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False)
        self.assertIsInstance(encoded, str)

    def test_mismatched_records_are_rejected(self):
        report, records = _run_real_campaign(
            lambda question, evidence: "Installez avec pipx [S1].",
        )
        forged = (*records, G1AnswerRecord("q-extra", "q", "answered", False, "x [S1]", ()))
        with self.assertRaisesRegex(ValueError, "do not match"):
            _build(report, forged)

    def test_record_status_disagreeing_with_scorer_is_rejected(self):
        report, records = _run_real_campaign(
            lambda question, evidence: "Installez avec pipx [S1].",
        )
        # Same case_ids/order, but a forged status relabelling the answered case.
        forged = tuple(
            G1AnswerRecord(
                record.case_id, record.question, "backend_error",
                record.abstained, record.answer, record.citations,
            )
            for record in records
        )
        with self.assertRaisesRegex(ValueError, "disagrees with the scored"):
            _build(report, forged)

    def test_non_report_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "EvaluationReport"):
            _build(object(), ())

    def test_frozen_protocol_attestation_surfaces_in_report(self):
        report, records = _run_real_campaign(
            lambda question, evidence: "Installez avec pipx [S1].",
        )
        body = _build(report, records, protocol_attestation={"path": "docs/evaluation-protocol-v2.md", "sha256": "e" * 64})
        self.assertEqual(body["protocol"]["protocol_sha256"], "e" * 64)


if __name__ == "__main__":
    unittest.main()
