"""execute_g1_campaign: orchestration G1 testee sur CPU (clients/composants factices)."""
from __future__ import annotations

from dataclasses import asdict
import hashlib
import json
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from rag_hermes.acl import AuthorizationContext
from rag_hermes.index_integrity import verify_index_snapshot
from rag_hermes.ingestion import Document, chunk_document
from rag_hermes.qdrant_store import chunk_to_point
from scripts.run_g1_campaign import execute_g1_campaign
from scripts.run_g1_campaign import main as worker_main, MANIFEST as G1_MANIFEST
from scripts.run_g1_campaign_with_receipt import main as receipt_main
from scripts.run_g1_campaign import (
    _check_protocol_freeze,
    _check_effective_profile,
    _check_generator_alias,
    _check_gpu_hardware,
    _check_human_154_cases,
    _check_question_budget,
    _evaluation_manifest,
    _load_cases,
    _load_documents,
    _new_model_run_root,
    _public_context_factory,
    _qdrant_credentials,
    _verify_locked_files,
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
        self.assertRegex(body["protocol"]["index_snapshot_sha256"], r"^[0-9a-f]{64}$")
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
        manifest = _evaluation_manifest(cases, self.corpus)
        self.assertEqual(set(manifest), {"source_revision", "corpus_manifest_sha"})

    def test_dataset_corpus_identity_is_bound_to_actual_bytes(self):
        cases = _load_cases(self.dataset)
        with self.assertRaisesRegex(ValueError, "corpus_manifest_sha"):
            _evaluation_manifest(cases, self.corpus + b"\n")
        with self.assertRaisesRegex(ValueError, "source_revision"):
            _evaluation_manifest([{**case, "source_revision": "0" * 40} for case in cases],
                                 self.corpus)

    def test_dataset_revision_must_cover_every_corpus_document(self):
        cases = _load_cases(self.dataset)
        rows = [json.loads(line) for line in self.corpus.decode("utf-8").splitlines()]
        rows[0]["source_uri"] = "https://example.org/no-pinned-revision"
        changed = ("\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n").encode()
        digest = hashlib.sha256(changed).hexdigest()
        repinned = [{**case, "corpus_manifest_sha": digest} for case in cases]
        with self.assertRaisesRegex(ValueError, "source_revision"):
            _evaluation_manifest(repinned, changed)

    def test_revision_hidden_in_uri_path_is_not_the_git_selector(self):
        cases = _load_cases(self.dataset)
        rows = [json.loads(line) for line in self.corpus.decode("utf-8").splitlines()]
        revision = cases[0]["source_revision"]
        rows[0]["source_uri"] = (
            "git+https://github.com/NousResearch/hermes-agent.git@main#"
            f"website/docs/guide.md?note=@{revision}#ignored"
        )
        changed = ("\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n").encode()
        digest = hashlib.sha256(changed).hexdigest()
        repinned = [{**case, "corpus_manifest_sha": digest} for case in cases]
        with self.assertRaisesRegex(ValueError, "source_revision"):
            _evaluation_manifest(repinned, changed)

    def test_human_154_requires_complete_unique_case_set(self):
        cases = _load_cases(self.dataset)
        _check_human_154_cases(cases)
        with self.assertRaisesRegex(ValueError, "154"):
            _check_human_154_cases(cases[:-1])
        with self.assertRaisesRegex(ValueError, "unique"):
            _check_human_154_cases([*cases[:-1], cases[0]])
        altered = [dict(case) for case in cases]
        simple_index = next(i for i, case in enumerate(altered) if case["category"] == "simple")
        altered[simple_index]["category"] = "no_answer"
        altered[simple_index]["should_abstain"] = True
        with self.assertRaisesRegex(ValueError, "122.*32"):
            _check_human_154_cases(altered)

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
            _evaluation_manifest(_load_cases(payload), self.corpus)

    def test_freeze_check_is_noop_on_draft_and_bites_when_inconsistent(self):
        _check_protocol_freeze(
            {"evaluation_protocol_status": "DRAFT_not_frozen_run_is_not_pre_registered"},
            None,
        )
        with self.assertRaisesRegex(ValueError, "freeze is inconsistent"):
            _check_protocol_freeze({"evaluation_protocol_status": "FROZEN_v1"}, None)

    def test_profile_rejects_misreported_hybrid_settings(self):
        base = {"dense_candidates": 40, "sparse_candidates": 40,
                "fusion_k": 60, "dense_weight": 1.0, "sparse_weight": 1.0,
                "fusion": "weighted_reciprocal_rank_fusion",
                "deduplication_key": "chunk_id"}
        _check_effective_profile(base)
        for key, bad in (("dense_candidates", 30), ("sparse_candidates", 30),
                         ("fusion_k", 30), ("dense_weight", 2.0)):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "hybrid"):
                _check_effective_profile({**base, key: bad})

    def test_profile_refuses_inaccurate_stage_and_model_settings(self):
        from json import loads
        manifest = loads(G1_MANIFEST.read_text(encoding="utf-8"))
        _check_effective_profile(manifest["hybrid"], manifest)
        for block, key, bad in (
            ("retrieval", "stage", "R2"), ("retrieval", "reranked", False),
            ("embedding", "precision", "fp32"),
            ("embedding", "batch_size", 4),
            ("reranker", "precision", "fp32"),
            ("reranker", "truncation_policy", "truncate"),
        ):
            with self.subTest(block=block, key=key), self.assertRaisesRegex(ValueError, block):
                changed = {**manifest, block: {**manifest[block], key: bad}}
                _check_effective_profile(changed["hybrid"], changed)

    def test_question_budget_is_measured_before_campaign(self):
        tokenizer = lambda text, **kwargs: {"input_ids": text.split()}
        _check_question_budget([{"question": "un deux"}], tokenizer, 2)
        with self.assertRaisesRegex(ValueError, "question_max_tokens"):
            _check_question_budget([{"question": "un deux trois"}], tokenizer, 2)

    def test_generator_alias_must_match_manifest_not_checkpoint_claim(self):
        manifest = {"served_model_name": "qwen2.5-7b-instruct"}
        _check_generator_alias(manifest, "qwen2.5-7b-instruct")
        with self.assertRaisesRegex(ValueError, "served_model_name"):
            _check_generator_alias(manifest, "another-model")

    def test_gpu_hardware_is_measured_not_copied_from_manifest(self):
        manifest = {"gpu_model": "NVIDIA A40", "gpu_count": 1,
                    "minimum_vram_gib": 40}
        actual = _check_gpu_hardware(manifest, "NVIDIA A40", 1, 44 * 1024**3)
        self.assertEqual(actual["gpu_model"], "NVIDIA A40")
        self.assertEqual(actual["gpu_count"], 1)
        with self.assertRaisesRegex(ValueError, "GPU"):
            _check_gpu_hardware(manifest, "NVIDIA RTX 4090", 1, 24 * 1024**3)

    def test_gpu_hardware_refuses_nonfinite_minimum(self):
        for minimum in (float("nan"), float("inf"), -1, 0):
            with self.subTest(minimum=minimum), self.assertRaisesRegex(ValueError, "GPU"):
                _check_gpu_hardware({"gpu_model": "NVIDIA A40", "gpu_count": 1,
                                     "minimum_vram_gib": minimum},
                                    "NVIDIA A40", 1, 44 * 1024**3)

    def test_qdrant_keys_are_read_without_logging_them(self):
        creds = _qdrant_credentials({"RAG_QDRANT_G1_AUDIT_API_KEY": "secret-audit",
                                     "RAG_QDRANT_G1_QUERY_API_KEY": "secret-query"},
                                    "http://127.0.0.1:6333")
        self.assertEqual(creds, {"audit_api_key": "secret-audit",
                                 "query_api_key": "secret-query"})
        with self.assertRaisesRegex(ValueError, "unauthenticated Qdrant"):
            _qdrant_credentials({}, "https://remote.example:6333")

    def test_locked_model_bytes_are_checked_before_load(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "model.bin"
            path.write_bytes(b"authentic")
            sha = hashlib.sha256(path.read_bytes()).hexdigest()
            lock = {"files": [{"path": "model.bin", "size": 9, "sha256": sha}]}
            verified = _verify_locked_files(Path(temp), lock)
            self.assertEqual(verified[0]["sha256"], sha)
            path.write_bytes(b"corrupted")  # same size, different bytes
            with self.assertRaisesRegex(ValueError, "sha256 mismatch"):
                _verify_locked_files(Path(temp), lock)

    def test_locked_model_refuses_unlisted_files_and_detects_git_blob_change(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "config.json"
            path.write_bytes(b"abc")
            blob = hashlib.sha1(b"blob 3\0abc").hexdigest()
            lock = {"files": [{"path": "config.json", "size": 3,
                               "sha256": None, "git_oid": blob}]}
            _verify_locked_files(Path(temp), lock)
            path.write_bytes(b"xyz")
            with self.assertRaisesRegex(ValueError, "git blob mismatch"):
                _verify_locked_files(Path(temp), lock)
            path.write_bytes(b"abc")
            (Path(temp) / "model.safetensors").write_bytes(b"unlocked")
            with self.assertRaisesRegex(ValueError, "unlisted"):
                _verify_locked_files(Path(temp), lock)

    def test_locked_model_rejects_unlisted_symlink_directory(self):
        with TemporaryDirectory() as temp, TemporaryDirectory() as external:
            path = Path(temp) / "config.json"
            path.write_bytes(b"abc")
            lock = {"files": [{"path": "config.json", "size": 3,
                               "sha256": hashlib.sha256(b"abc").hexdigest()}]}
            (Path(external) / "payload.bin").write_bytes(b"unlocked")
            (Path(temp) / "escape").symlink_to(external, target_is_directory=True)
            with self.assertRaisesRegex(ValueError, "symlink"):
                _verify_locked_files(Path(temp), lock)

    def test_model_download_uses_a_private_fresh_directory(self):
        with TemporaryDirectory() as temp:
            parent = Path(temp)
            first = _new_model_run_root(parent)
            second = _new_model_run_root(parent)
            self.assertNotEqual(first, second)
            self.assertEqual(first.stat().st_mode & 0o777, 0o700)


class G1ReceiptEnvironmentTests(unittest.TestCase):
    def test_invalid_url_warns_that_an_existing_receipt_is_not_from_this_run(self):
        with TemporaryDirectory() as temp:
            old = Path(temp) / "old-receipt.json"
            old.write_text("previous evidence", encoding="utf-8")
            with patch.dict(os.environ, {
                "RAG_GENERATOR_BASE_URL": "http://127.0.0.1:8000/v1?credential=DEMO_MARKER",
                "RAG_GENERATOR_MODEL": "qwen2.5-7b-instruct",
                "RAG_G1_INDEX_SNAPSHOT_SHA256": "e" * 64,
            }), patch.object(sys, "argv", [
                "run_g1_campaign_with_receipt.py", "--code-revision", "a" * 40,
                "--receipt", str(old),
            ]), patch("scripts.run_g1_campaign_with_receipt.run_with_receipt") as run:
                with self.assertRaisesRegex(ValueError, "previous run") as raised:
                    receipt_main()
                self.assertNotIn("DEMO_MARKER", str(raised.exception))
                run.assert_not_called()
            self.assertEqual(old.read_text(encoding="utf-8"), "previous evidence")

    def test_receipt_refuses_secret_bearing_generator_url_before_publishing(self):
        for url in ("http://127.0.0.1:8000/v1?credential=DEMO_MARKER",
                    "http://user:DEMO_MARKER@127.0.0.1:8000/v1",
                    "http://127.0.0.1:8000/v1#DEMO_MARKER",
                    "http://127.0.0.1:8000/v1/DEMO_MARKER"):
            with self.subTest(url=url), patch.dict(os.environ, {
                "RAG_GENERATOR_BASE_URL": url,
                "RAG_GENERATOR_MODEL": "qwen2.5-7b-instruct",
                "RAG_G1_INDEX_SNAPSHOT_SHA256": "e" * 64,
            }), patch.object(sys, "argv", [
                "run_g1_campaign_with_receipt.py", "--code-revision", "a" * 40,
            ]), patch(
                "scripts.run_g1_campaign_with_receipt.run_with_receipt",
            ) as run:
                with self.assertRaisesRegex(ValueError, "generator URL"):
                    receipt_main()
                run.assert_not_called()

    def test_receipt_records_pinned_index_without_recording_keys(self):
        env = {
            "RAG_GENERATOR_BASE_URL": "http://127.0.0.1:8000/v1",
            "RAG_GENERATOR_MODEL": "qwen2.5-7b-instruct",
            "RAG_G1_INDEX_SNAPSHOT_SHA256": "e" * 64,
            "RAG_QDRANT_G1_QUERY_API_KEY": "secret-query",
            "RAG_GENERATOR_API_KEY": "secret-generator",
        }
        with patch.dict(os.environ, env), patch.object(sys, "argv", [
            "run_g1_campaign_with_receipt.py", "--code-revision", "a" * 40,
        ]), patch(
            "scripts.run_g1_campaign_with_receipt._attested_g1_inputs", return_value=[],
        ), patch(
            "scripts.run_g1_campaign_with_receipt.run_with_receipt", return_value=0,
        ) as run:
            self.assertEqual(receipt_main(), 0)
        recorded = run.call_args.kwargs["environment"]
        self.assertEqual(recorded["RAG_G1_INDEX_SNAPSHOT_SHA256"], "e" * 64)
        self.assertNotIn("RAG_QDRANT_G1_QUERY_API_KEY", recorded)
        self.assertNotIn("RAG_GENERATOR_API_KEY", recorded)

    def test_receipt_refuses_missing_index_pin(self):
        with patch.dict(os.environ, {
            "RAG_GENERATOR_BASE_URL": "http://127.0.0.1:8000/v1",
            "RAG_GENERATOR_MODEL": "qwen2.5-7b-instruct",
        }, clear=True), patch.object(sys, "argv", [
            "run_g1_campaign_with_receipt.py", "--code-revision", "a" * 40,
        ]), patch(
            "scripts.run_g1_campaign_with_receipt._attested_g1_inputs", return_value=[],
        ), patch(
            "scripts.run_g1_campaign_with_receipt.run_with_receipt",
        ) as run:
            with self.assertRaisesRegex(ValueError, "RAG_G1_INDEX_SNAPSHOT_SHA256"):
                receipt_main()
            run.assert_not_called()

    def test_receipt_refuses_generator_alias_mismatch(self):
        with patch.dict(os.environ, {
            "RAG_GENERATOR_BASE_URL": "http://127.0.0.1:8000/v1",
            "RAG_GENERATOR_MODEL": "wrong-model",
            "RAG_G1_INDEX_SNAPSHOT_SHA256": "e" * 64,
        }), patch.object(sys, "argv", [
            "run_g1_campaign_with_receipt.py", "--code-revision", "a" * 40,
        ]), patch(
            "scripts.run_g1_campaign_with_receipt._attested_g1_inputs", return_value=[],
        ), patch(
            "scripts.run_g1_campaign_with_receipt.run_with_receipt",
        ) as run:
            with self.assertRaisesRegex(ValueError, "served_model_name"):
                receipt_main()
            run.assert_not_called()


class WorkerMainWiringTests(unittest.TestCase):
    def test_main_passes_scoped_qdrant_keys_and_measured_hardware(self):
        manifest_sha = hashlib.sha256(G1_MANIFEST.read_bytes()).hexdigest()
        env = {
            "RAG_G1_MANIFEST_SHA256": manifest_sha,
            "RAG_G1_INDEX_SNAPSHOT_SHA256": "e" * 64,
            "RAG_GENERATOR_BASE_URL": "http://127.0.0.1:8000/v1",
            "RAG_GENERATOR_MODEL": "qwen2.5-7b-instruct",
            "RAG_CODE_REVISION": "b" * 40,
            "RAG_QDRANT_G1_AUDIT_API_KEY": "secret-audit",
            "RAG_QDRANT_G1_QUERY_API_KEY": "secret-query",
        }
        encoded_questions: list[str] = []

        def fake_tokenizer(text, **kwargs):
            encoded_questions.append(text)
            return {"input_ids": text.split()}

        components = {
            "chunker": object(), "embed_hybrid": object(), "reranker": object(),
            "tokenizer": fake_tokenizer,
            "generator": object(),
            "served_model_name": "qwen2.5-7b-instruct", "endpoint_host": "127.0.0.1",
            "emb_lock": {}, "rerank_lock": {}, "emb_verified": [],
            "rerank_verified": [],
        }
        cuda = SimpleNamespace(
            is_available=lambda: True, get_device_name=lambda n: "NVIDIA A40",
            device_count=lambda: 1,
            get_device_properties=lambda n: SimpleNamespace(total_memory=44 * 1024**3),
        )
        body = {"metrics": {"case_count": 154, "recall_at_k": 0.0,
                           "security_gate_passed": True, "backend_error_count": 0},
                "human_review_sample": {"answered_count": 0}}
        with patch.dict(os.environ, env), patch.dict(sys.modules, {"torch": SimpleNamespace(cuda=cuda)}), \
             patch("scripts.run_g1_campaign.read_clean_repository_revision", return_value="b" * 40), \
             patch("scripts.run_g1_campaign.validate_audit_tokens") as validate, \
             patch("scripts.run_g1_campaign._new_model_run_root", return_value=ROOT / ".cache/models/fake"), \
             patch("scripts.run_g1_campaign._build_components", return_value=components), \
             patch("scripts.run_g1_campaign.execute_g1_campaign", return_value=body) as execute, \
             patch("scripts.run_g1_campaign.publish_gpu_report_atomic"), \
             patch("builtins.print"):
            worker_main()
        validate.assert_called_once_with(audit_key="secret-audit", query_key="secret-query",
                                         collection="hermes_g1_rag_human_154_v2")
        kwargs = execute.call_args.kwargs
        self.assertEqual(kwargs["audit_api_key"], "secret-audit")
        self.assertEqual(kwargs["query_api_key"], "secret-query")
        self.assertEqual(kwargs["expected_manifest_sha256"], "e" * 64)
        self.assertEqual(kwargs["hardware"]["gpu_model"], "NVIDIA A40")
        self.assertFalse(kwargs["generator_identity"]["served_checkpoint_verified"])
        self.assertEqual(len(encoded_questions), 154)


if __name__ == "__main__":
    unittest.main()
