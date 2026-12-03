"""execute_g1_campaign: orchestration G1 testee sur CPU (clients/composants factices)."""
from __future__ import annotations

from dataclasses import asdict
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from rag_hermes.acl import AuthorizationContext
from rag_hermes.index_integrity import verify_index_snapshot
from rag_hermes.ingestion import Document, chunk_document
from rag_hermes.qdrant_store import chunk_to_point
from scripts.run_g1_campaign import execute_g1_campaign
from scripts.run_g1_campaign import (
    _check_protocol_freeze,
    _evaluation_manifest,
    _load_cases,
    _load_documents,
    _public_context_factory,
)
from tests.test_evaluation_runner import (
    DOC_CONTENT, _answerable_case, _documents, _manifest,
)
from tests.test_g1_audited_candidate_window import (
    FakeAuditClient, FakeQueryClient, FakeReranker, FakeTokenizer,
)


def _run(generator):
    temp = TemporaryDirectory()
    try:
        return _run_in(temp, generator)
    finally:
        temp.cleanup()


def _run_in(temp, generator):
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
        body = execute_g1_campaign(
            base_url="http://localhost:6333", collection="audited_chunks",
            source_path=path, expected_source_sha256=source_sha,
            expected_manifest_sha256=manifest_sha, chunker=chunk_document,
            embed_hybrid=lambda question: ([1.0, 0.0], {"7": 0.5}),
            reranker=FakeReranker(events), tokenizer=FakeTokenizer(),
            generator=generator, cases=[_answerable_case()], documents=_documents(),
            evaluation_manifest=_manifest(),
            context_for_case=lambda case: AuthorizationContext(
                "public", "evaluator", (), 0,
            ),
            k=1,
            gpu_manifest={
                "job_id": "g1-human-154-intermediate-v1",
                "protocol": {
                    "evaluation_protocol": "docs/evaluation-protocol-v2.md",
                    "evaluation_protocol_status": "DRAFT_not_frozen_run_is_not_pre_registered",
                    "acceptance_criteria": "docs/acceptance-criteria.md",
                    "configuration": "G1",
                },
            },
            manifest_path="manifests/gpu/g1-human-154.json",
            manifest_sha256="a" * 64, code_revision="b" * 40,
            dataset_attestation={"path": "data/benchmark/dataset-v2-human-154.jsonl", "sha256": "c" * 64},
            source_attestation={"path": "data/benchmark/g1-source.jsonl", "sha256": source_sha},
            protocol_attestation=None,
            generator_identity={"repo_id": "Qwen/Qwen2.5-7B-Instruct", "revision": "a09a354"},
            retrieval_profile={"stage": "R3", "top_k": 8, "reranked": True},
            hardware={"python": "3.13"},
            top_k=1,
        )
    return body, events


class ExecuteG1CampaignTests(unittest.TestCase):
    def test_answered_campaign_returns_honest_report_body(self):
        body, events = _run(lambda question, evidence: "Installez avec pipx [S1].")
        self.assertEqual(body["configuration"], "G1")
        self.assertEqual(body["status"], "intermediate_g1_rag_campaign")
        self.assertFalse(body["quality_gate_passed"])
        self.assertEqual(body["metrics"]["case_count"], 1)
        self.assertEqual(body["metrics"]["recall_at_k"], 1.0)
        self.assertTrue(body["metrics"]["security_gate_passed"])
        self.assertEqual(body["answer_records"][0]["answer"], "Installez avec pipx [S1].")
        self.assertEqual(body["answer_records"][0]["citations"][0]["document_id"], "guide")
        # Opening audit, hybrid query, rerank, closing audit all ran once.
        self.assertEqual([event[0] for event in events], [
            "schema", "audit", "dense", "sparse", "rerank", "audit",
        ])

    def test_report_body_is_canonical_json_serializable(self):
        body, _events = _run(lambda question, evidence: "Installez avec pipx [S1].")
        json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False)

    def test_backend_error_still_produces_a_report_after_closing_audit(self):
        body, events = _run(lambda question, evidence: "Sans source")
        self.assertEqual(body["metrics"]["backend_error_count"], 1)
        self.assertEqual(body["answer_records"][0]["status"], "backend_error")
        self.assertIsNone(body["answer_records"][0]["answer"])
        self.assertEqual([event[0] for event in events][-1], "audit")

    def test_provenance_divergence_aborts_without_a_report(self):
        from rag_hermes.g1_audited_candidates import G1ProvenanceError

        def mutate(question, evidence):
            object.__setattr__(evidence[0], "text", "contenu falsifié")
            return "Installez avec pipx [S1]."

        with self.assertRaises(G1ProvenanceError):
            _run(mutate)


ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "data/benchmark/dataset-v2-human-154.jsonl"
CORPUS = ROOT / "data/generated/hermes_public_documents-human-154.jsonl"


@unittest.skipUnless(
    DATASET.exists() and CORPUS.exists(), "human-154 dataset/corpus not present"
)
class WorkerResolutionHelpersTests(unittest.TestCase):
    """The pure resolution glue of main(), exercised against the real repo files.

    These catch a schema drift between the worker and the committed human-154
    inputs without needing a GPU or Qdrant. _build_components and the live Qdrant
    campaign remain external (run on the pod, per the runbook).
    """

    @classmethod
    def setUpClass(cls):
        cls.dataset = DATASET.read_bytes()
        cls.corpus = CORPUS.read_bytes()

    def test_cases_and_evaluation_manifest_resolve(self):
        cases = _load_cases(self.dataset)
        self.assertEqual(len(cases), 154)
        manifest = _evaluation_manifest(cases)
        self.assertEqual(set(manifest), {"source_revision", "corpus_manifest_sha"})

    def test_documents_project_to_scoring_triple(self):
        documents = _load_documents(self.corpus)
        self.assertGreater(len(documents), 0)
        sample = next(iter(documents.values()))
        self.assertEqual(set(sample), {"content", "visibility", "tenant_id"})

    def test_public_context_authorizes_every_case(self):
        cases = _load_cases(self.dataset)
        context_for_case = _public_context_factory(self.corpus)
        contexts = {context_for_case(case) for case in cases}
        self.assertEqual(len(contexts), 1)
        context = contexts.pop()
        self.assertEqual(context.user_id, "evaluator")

    def test_non_public_case_is_rejected(self):
        context_for_case = _public_context_factory(self.corpus)
        with self.assertRaisesRegex(ValueError, "public human-154 track"):
            context_for_case({"access_scope": "private"})

    def test_mixed_manifest_values_are_rejected(self):
        rows = self.dataset.decode("utf-8").splitlines()
        import json as _json
        first = _json.loads(rows[0])
        second = dict(first)
        second["source_revision"] = "0" * 40
        payload = (_json.dumps(first) + "\n" + _json.dumps(second)).encode("utf-8")
        with self.assertRaisesRegex(ValueError, "mixes source_revision"):
            _evaluation_manifest(_load_cases(payload))

    def test_freeze_check_is_noop_on_draft_and_bites_when_inconsistent(self):
        _check_protocol_freeze(
            {"evaluation_protocol_status": "DRAFT_not_frozen_run_is_not_pre_registered"},
            None,
        )
        with self.assertRaisesRegex(ValueError, "freeze is inconsistent"):
            _check_protocol_freeze({"evaluation_protocol_status": "FROZEN_v1"}, None)


if __name__ == "__main__":
    unittest.main()
