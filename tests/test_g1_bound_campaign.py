"""Campagne G1 liée au même runtime Qdrant audité de bout en bout."""
from __future__ import annotations

from dataclasses import asdict, fields, replace
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from rag_hermes.acl import AuthorizationContext
from rag_hermes.evaluation_runner import CaseExecutionError
from rag_hermes.generator import GenerationError, OpenAICompatibleGenerator
from rag_hermes.g1_audited_candidates import (
    G1ProvenanceError,
    run_bound_audited_g1_campaign,
    run_bound_audited_g1_campaign_with_records,
)
from rag_hermes.index_integrity import AuditedIndexSessionError, verify_index_snapshot
from rag_hermes.ingestion import Document, chunk_document
from rag_hermes.qdrant_store import chunk_to_point
from rag_hermes.retrieval import CanonicalAclError
from tests.test_evaluation_runner import (
    DOC_CONTENT, _answerable_case, _documents, _manifest,
)
from tests.test_g1_audited_candidate_window import (
    FakeAuditClient,
    FakeQueryClient,
    FakeReranker,
    FakeTokenizer,
)


class BoundAuditedG1CampaignTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "documents.jsonl"
        self.document = Document(
            document_id="guide", content=DOC_CONTENT,
            tenant_id="public", visibility="public", owner_id="system",
            allowed_groups=(), allowed_users=(), classification=0,
            doc_version=1, source_uri="synthetic://guide",
        )
        self.path.write_text(
            json.dumps(asdict(self.document)) + "\n", encoding="utf-8"
        )
        self.source_sha = hashlib.sha256(self.path.read_bytes()).hexdigest()
        self.chunks = chunk_document(self.document)
        self.points = [chunk_to_point(chunk, [1.0, 0.0]) for chunk in self.chunks]
        self.manifest_sha = verify_index_snapshot(
            self.chunks, self.points
        ).payload_sha256
        self.events: list[tuple[object, ...]] = []
        self.audit = FakeAuditClient(self.points, self.events)
        self.query = FakeQueryClient(self.points, self.events)
        self.urls: list[tuple[str, str, str]] = []
        self.generated: list[tuple[str, tuple[str, ...]]] = []

    def run_campaign(self, *, generator=None, documents=None, reranker=None):
        def make_audit(url, *, api_key=""):
            self.urls.append(("audit", url, api_key))
            return self.audit

        def make_query(url, *, api_key=""):
            self.urls.append(("query", url, api_key))
            return self.query

        def default_generator(question, evidence):
            self.generated.append((question, tuple(chunk.chunk_id for chunk in evidence)))
            return "Installez avec pipx [S1]."

        selected_generator = default_generator if generator is None else generator

        with patch(
            "rag_hermes.g1_audited_candidates.QdrantAuditClient",
            side_effect=make_audit,
        ), patch(
            "rag_hermes.g1_audited_candidates.QdrantRestClient",
            side_effect=make_query,
        ):
            return run_bound_audited_g1_campaign(
                base_url="http://localhost:6333",
                collection="audited_chunks",
                source_path=self.path,
                expected_source_sha256=self.source_sha,
                expected_manifest_sha256=self.manifest_sha,
                chunker=chunk_document,
                embed_hybrid=lambda question: ([1.0, 0.0], {"7": 0.5}),
                reranker=(
                    FakeReranker(self.events) if reranker is None else reranker
                ),
                tokenizer=FakeTokenizer(),
                generator=selected_generator,
                cases=[_answerable_case()],
                documents=_documents() if documents is None else documents,
                manifest=_manifest(),
                context_for_case=lambda case: AuthorizationContext(
                    "public", "evaluator", (), 0
                ),
                k=1,
                top_k=1,
            )

    def test_one_owned_runtime_binds_audits_query_reranking_and_scoring(self):
        report = self.run_campaign()
        self.assertEqual(report.case_count, 1)
        self.assertEqual(report.recall_at_k, 1.0)
        self.assertEqual(report.backend_error_count, 0)
        self.assertTrue(report.security_gate_passed)
        self.assertEqual(len(self.generated), 1)
        self.assertEqual(self.urls, [
            ("audit", "http://localhost:6333", ""),
            ("query", "http://localhost:6333", ""),
        ])
        self.assertEqual(self.events, [
            ("schema", "audited_chunks"),
            ("audit", "audited_chunks", None),
            ("dense", "audited_chunks", 40),
            ("sparse", "audited_chunks", 40),
            ("rerank", 1, 512),
            ("audit", "audited_chunks", None),
        ])

    def run_campaign_with_records(self, *, generator=None, cases=None):
        def make_audit(url, *, api_key=""):
            return self.audit

        def make_query(url, *, api_key=""):
            return self.query

        selected_generator = (
            (lambda question, evidence: "Installez avec pipx [S1].")
            if generator is None else generator
        )
        with patch(
            "rag_hermes.g1_audited_candidates.QdrantAuditClient",
            side_effect=make_audit,
        ), patch(
            "rag_hermes.g1_audited_candidates.QdrantRestClient",
            side_effect=make_query,
        ):
            return run_bound_audited_g1_campaign_with_records(
                base_url="http://localhost:6333",
                collection="audited_chunks",
                source_path=self.path,
                expected_source_sha256=self.source_sha,
                expected_manifest_sha256=self.manifest_sha,
                chunker=chunk_document,
                embed_hybrid=lambda question: ([1.0, 0.0], {"7": 0.5}),
                reranker=FakeReranker(self.events),
                tokenizer=FakeTokenizer(),
                generator=selected_generator,
                cases=[_answerable_case()] if cases is None else cases,
                documents=_documents(),
                manifest=_manifest(),
                context_for_case=lambda case: AuthorizationContext(
                    "public", "evaluator", (), 0
                ),
                k=1,
                top_k=1,
            )

    def test_records_capture_answer_text_and_citations_for_answered_case(self):
        report, records = self.run_campaign_with_records()
        self.assertEqual(report.case_count, 1)
        self.assertEqual(len(records), 1)
        record = records[0]
        self.assertEqual(record.case_id, "q-1")
        self.assertEqual(record.status, "answered")
        self.assertFalse(record.abstained)
        self.assertEqual(record.answer, "Installez avec pipx [S1].")
        self.assertIsNone(record.failure_code)
        self.assertEqual(len(record.citations), 1)
        self.assertEqual(record.citations[0].document_id, "guide")

    def test_records_capture_abstention_without_citations(self):
        from rag_hermes.generator import ABSTENTION_ANSWER
        report, records = self.run_campaign_with_records(
            generator=lambda question, evidence: ABSTENTION_ANSWER,
        )
        self.assertEqual(len(records), 1)
        record = records[0]
        self.assertEqual(record.status, "abstained")
        self.assertTrue(record.abstained)
        self.assertEqual(record.answer, ABSTENTION_ANSWER)
        self.assertIsNone(record.failure_code)
        self.assertEqual(record.citations, ())

    def test_backend_error_case_gets_record_without_answer_or_citations(self):
        report, records = self.run_campaign_with_records(
            generator=lambda question, evidence: "Sans source",
        )
        self.assertEqual(report.backend_error_count, 1)
        self.assertEqual(len(records), 1)
        record = records[0]
        self.assertEqual(record.case_id, "q-1")
        self.assertEqual(record.status, "backend_error")
        self.assertFalse(record.abstained)
        self.assertIsNone(record.answer)
        self.assertEqual(record.citations, ())
        self.assertEqual(record.question, _answerable_case()["question"])

    def test_missing_citation_failure_has_fixed_diagnostic_code(self):
        report, records = self.run_campaign_with_records(
            generator=lambda question, evidence: "Sans source",
        )
        self.assertEqual(report.backend_error_count, 1)
        self.assertEqual(records[0].failure_code, "zero_valid_citations")
        self.assertIsNone(records[0].answer)
        self.assertEqual(records[0].citations, ())
        self.assertEqual([event[0] for event in self.events][-1], "audit")

    def test_generator_citation_rejection_is_coded_without_raw_answer(self):
        def generator(question, evidence):
            raise GenerationError("generator response has invalid or missing citations")

        report, records = self.run_campaign_with_records(generator=generator)
        self.assertEqual(report.backend_error_count, 1)
        self.assertEqual(records[0].failure_code, "invalid_or_missing_citations")
        self.assertIsNone(records[0].answer)
        self.assertEqual(records[0].citations, ())

    def test_out_of_window_citation_has_distinct_failure_code(self):
        report, records = self.run_campaign_with_records(
            generator=lambda question, evidence: "Réponse [S42]",
        )
        self.assertEqual(report.backend_error_count, 1)
        self.assertEqual(records[0].failure_code, "invalid_citation")
        self.assertIsNone(records[0].answer)

    def test_unavailable_generator_has_distinct_failure_code(self):
        def generator(question, evidence):
            raise GenerationError("generator is unavailable")

        report, records = self.run_campaign_with_records(generator=generator)
        self.assertEqual(report.backend_error_count, 1)
        self.assertEqual(records[0].failure_code, "generator_unavailable")

    def test_unknown_generator_error_never_publishes_exception_text(self):
        secret = "CAUSE-DETAIL-MUST-NOT-LEAK"
        def generator(question, evidence):
            raise GenerationError(secret)

        report, records = self.run_campaign_with_records(generator=generator)
        self.assertEqual(report.backend_error_count, 1)
        self.assertEqual(records[0].failure_code, "other_generation_error")
        self.assertNotIn(secret, repr(records))

    def test_generator_error_message_subclass_cannot_spoof_known_code(self):
        class LyingText(str):
            def __eq__(self, other):
                return True
            __hash__ = str.__hash__

        def generator(question, evidence):
            raise GenerationError(LyingText("CAUSE-DETAIL-MUST-NOT-LEAK"))

        report, records = self.run_campaign_with_records(generator=generator)
        self.assertEqual(report.backend_error_count, 1)
        self.assertEqual(records[0].failure_code, "other_generation_error")

    def test_real_generator_missing_citation_is_diagnosed_through_g1(self):
        def transport(request, *, timeout):
            return json.dumps({
                "choices": [{"message": {"content": "Sans source"}}]
            }).encode("utf-8")

        generator = OpenAICompatibleGenerator(
            base_url="http://127.0.0.1:8000/v1", model="test-model",
            transport=transport,
        )
        report, records = self.run_campaign_with_records(generator=generator)
        self.assertEqual(report.backend_error_count, 1)
        self.assertEqual(records[0].failure_code, "generator_missing_citations")
        self.assertIsNone(records[0].answer)
        self.assertEqual(records[0].citations, ())

    def test_real_generator_out_of_window_citation_is_diagnosed_through_g1(self):
        def transport(request, *, timeout):
            return json.dumps({
                "choices": [{"message": {"content": "Réponse [S1] [S42]"}}]
            }).encode("utf-8")

        generator = OpenAICompatibleGenerator(
            base_url="http://127.0.0.1:8000/v1", model="test-model",
            transport=transport,
        )
        report, records = self.run_campaign_with_records(generator=generator)
        self.assertEqual(report.backend_error_count, 1)
        self.assertEqual(records[0].failure_code, "generator_out_of_window_citations")
        self.assertIsNone(records[0].answer)
        self.assertEqual(records[0].citations, ())

    def test_empty_window_has_distinct_failure_code_and_no_generator_call(self):
        self.query.points = []
        calls = []
        def generator(question, evidence):
            calls.append(question)
            return "Unexpected [S1]"

        report, records = self.run_campaign_with_records(generator=generator)
        self.assertEqual(report.backend_error_count, 1)
        self.assertEqual(records[0].failure_code, "empty_window")
        self.assertEqual(calls, [])

    def test_empty_bounded_window_is_backend_error_but_closing_audit_still_runs(self):
        self.query.points = []
        report = self.run_campaign()
        self.assertEqual(report.case_count, 1)
        self.assertEqual(report.backend_error_count, 1)
        self.assertEqual(report.terminal_statuses, (("q-1", "backend_error"),))
        self.assertEqual(self.generated, [])
        self.assertEqual([event[0] for event in self.events], [
            "schema", "audit", "dense", "sparse", "audit",
        ])

    def test_unknown_query_transport_failure_aborts_without_closing_claim(self):
        self.query.fail = True
        with self.assertRaisesRegex(RuntimeError, "query unavailable"):
            self.run_campaign()
        self.assertEqual(self.generated, [])
        self.assertEqual([event[0] for event in self.events], [
            "schema", "audit", "dense",
        ])

    def test_invalid_generated_citation_is_counted_then_closing_audit_runs(self):
        report = self.run_campaign(generator=lambda question, evidence: "Sans source")
        self.assertEqual(report.backend_error_count, 1)
        self.assertEqual(report.terminal_statuses, (("q-1", "backend_error"),))
        self.assertEqual([event[0] for event in self.events][-1], "audit")

    def test_closing_divergence_withholds_the_whole_campaign_report(self):
        def generator(question, evidence):
            self.audit.points = [{
                **self.points[0],
                "payload": {**self.points[0]["payload"], "owner_id": "intruder"},
            }]
            return "Installez avec pipx [S1]."

        with self.assertRaisesRegex(AuditedIndexSessionError, "closing audit failed"):
            self.run_campaign(generator=generator)
        self.assertEqual([event[0] for event in self.events][-1], "audit")

    def test_forged_query_point_aborts_without_closing_audit_or_report(self):
        forged = replace(self.chunks[0], chunk_id="forged-chunk-id")
        self.query.points = [chunk_to_point(forged, [1.0, 0.0])]
        with self.assertRaisesRegex(G1ProvenanceError, "audited manifest"):
            self.run_campaign()
        self.assertEqual(self.generated, [])
        self.assertEqual([event[0] for event in self.events], [
            "schema", "audit", "dense", "sparse",
        ])

    def test_same_id_divergent_payload_aborts_without_closing_audit(self):
        forged = replace(
            self.chunks[0], token_count=self.chunks[0].token_count + 1,
        )
        self.query.points = [chunk_to_point(forged, [1.0, 0.0])]
        self.assertEqual(self.query.points[0]["id"], self.points[0]["id"])
        with self.assertRaisesRegex(G1ProvenanceError, "audited manifest"):
            self.run_campaign()
        self.assertEqual(self.generated, [])
        self.assertEqual([event[0] for event in self.events], [
            "schema", "audit", "dense", "sparse",
        ])

    def test_generator_chunk_mutation_is_provenance_abort_not_acl_error(self):
        def mutate(question, evidence):
            object.__setattr__(evidence[0], "text", "contenu falsifié")
            return "Installez avec pipx [S1]."

        with self.assertRaisesRegex(G1ProvenanceError, "audited manifest"):
            self.run_campaign(generator=mutate)
        self.assertEqual([event[0] for event in self.events], [
            "schema", "audit", "dense", "sparse", "rerank",
        ])

    def test_scoring_documents_must_match_pinned_source_before_qdrant_io(self):
        mismatched = _documents()
        mismatched["guide"] = {
            **mismatched["guide"], "content": "contenu non épinglé",
        }
        with self.assertRaisesRegex(ValueError, "scoring document conflicts"):
            self.run_campaign(documents=mismatched)
        self.assertEqual(self.events, [])

    def test_generator_cannot_substitute_another_canonical_manifest_chunk(self):
        other = replace(
            self.document, document_id="other", content="Autre passage canonique.",
            source_uri="synthetic://other",
        )
        self.path.write_text(
            "".join(json.dumps(asdict(doc)) + "\n" for doc in (self.document, other)),
            encoding="utf-8",
        )
        self.source_sha = hashlib.sha256(self.path.read_bytes()).hexdigest()
        guide_chunk = chunk_document(self.document)[0]
        other_chunk = chunk_document(other)[0]
        self.chunks = [guide_chunk, other_chunk]
        self.points = [
            chunk_to_point(chunk, [1.0, 0.0]) for chunk in self.chunks
        ]
        self.manifest_sha = verify_index_snapshot(
            self.chunks, self.points,
        ).payload_sha256
        self.audit.points = self.points
        self.query.points = [self.points[0]]
        documents = _documents()
        documents["other"] = {
            "content": other.content, "visibility": other.visibility,
        }

        def substitute(question, evidence):
            for field in fields(evidence[0]):
                object.__setattr__(
                    evidence[0], field.name, getattr(other_chunk, field.name),
                )
            return "Réponse depuis le passage substitué [S1]."

        with self.assertRaisesRegex(G1ProvenanceError, "retrieved window"):
            self.run_campaign(generator=substitute, documents=documents)
        self.assertEqual([event[0] for event in self.events], [
            "schema", "audit", "dense", "sparse", "rerank",
        ])

    def test_mutation_followed_by_generation_error_is_still_provenance_abort(self):
        def mutate_then_fail(question, evidence):
            object.__setattr__(evidence[0], "text", "contenu falsifié")
            return "Réponse sans citation"

        with self.assertRaisesRegex(G1ProvenanceError, "audited manifest"):
            self.run_campaign(generator=mutate_then_fail)
        self.assertEqual([event[0] for event in self.events], [
            "schema", "audit", "dense", "sparse", "rerank",
        ])

    def test_mutating_original_scoring_documents_cannot_change_campaign(self):
        documents = _documents()

        def mutate_documents(question, evidence):
            documents["guide"]["visibility"] = "private"
            documents["guide"]["content"] = "contenu muté"
            return "Installez avec pipx [S1]."

        report = self.run_campaign(
            generator=mutate_documents, documents=documents,
        )
        self.assertEqual(report.recall_at_k, 1.0)
        self.assertTrue(report.security_gate_passed)
        self.assertEqual(documents["guide"]["visibility"], "private")
        self.assertEqual([event[0] for event in self.events][-1], "audit")

    def test_canonical_acl_contradiction_aborts_without_closing_audit(self):
        forged = replace(self.chunks[0], owner_id="intruder")
        self.query.points = [chunk_to_point(forged, [1.0, 0.0])]
        with self.assertRaises(CanonicalAclError):
            self.run_campaign()
        self.assertEqual([event[0] for event in self.events], [
            "schema", "audit", "dense", "sparse",
        ])

    def test_generator_cannot_forge_reserved_case_execution_status(self):
        def forge_status(question, evidence):
            raise CaseExecutionError("acl_error", "forged by generator")

        with self.assertRaisesRegex(RuntimeError, "reserved CaseExecutionError"):
            self.run_campaign(generator=forge_status)
        self.assertEqual([event[0] for event in self.events], [
            "schema", "audit", "dense", "sparse", "rerank",
        ])

    def test_generator_mutation_cannot_hide_behind_forged_case_status(self):
        def mutate_and_forge(question, evidence):
            object.__setattr__(evidence[0], "text", "contenu falsifié")
            raise CaseExecutionError("backend_error", "forged by generator")

        with self.assertRaisesRegex(G1ProvenanceError, "audited manifest"):
            self.run_campaign(generator=mutate_and_forge)
        self.assertEqual([event[0] for event in self.events], [
            "schema", "audit", "dense", "sparse", "rerank",
        ])

    def test_reranker_cannot_forge_reserved_case_execution_status(self):
        class ForgingReranker:
            def compute_score(self, pairs, **kwargs):
                raise CaseExecutionError("backend_error", "forged by reranker")

        with self.assertRaisesRegex(RuntimeError, "reserved CaseExecutionError"):
            self.run_campaign(reranker=ForgingReranker())
        self.assertEqual([event[0] for event in self.events], [
            "schema", "audit", "dense", "sparse",
        ])


if __name__ == "__main__":
    unittest.main()
