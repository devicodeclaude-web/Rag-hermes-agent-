"""CPU-only safety tests for the exploratory frozen-lot G1 diagnostic.

Cardinalities are derived from `len(IDS)`, never written by hand. Several test
NAMES still say "eight": they are kept verbatim because the counter-review
matrices of this PR cite them, and renaming them would break that traceability.
The lot holds `len(IDS)` cases; the names are historical identifiers.
"""
from dataclasses import asdict, replace
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from scripts.run_g1_micro_diagnostic import (
    IDS, select_cases, run_micro, classify_transport, private_write,
    InstrumentedGenerator, preflight_inputs, run_micro_to_private,
    bind_audited_executor, PrivateJournal, read_private_journal,
    summarize_private_journal,
    validate_spending_contract,
)
from urllib.error import HTTPError
import io

from rag_hermes.acl import AuthorizationContext
from rag_hermes.index_integrity import verify_index_snapshot
from rag_hermes.ingestion import Document, chunk_document
from rag_hermes.qdrant_store import chunk_to_point
from rag_hermes.retrieval import CanonicalAclError
from tests.test_evaluation_runner import (
    DOC_CONTENT, _answerable_case, _documents, _manifest,
)
from tests.test_g1_audited_candidate_window import (
    FakeAuditClient, FakeQueryClient, FakeReranker, FakeTokenizer,
)


def _micro_cases():
    """The predeclared `IDS` carried by real evaluation-v2 shaped cases."""
    cases = []
    for case_id in IDS:
        case = dict(_answerable_case())
        case["case_id"] = case_id
        case["question"] = f"Comment installer Hermes ? ({case_id})"
        cases.append(case)
    return cases


class _BoundFixture:
    """Real audited G1 runtime wired to FAKE Qdrant clients, for CPU use only.

    Reusable from a child process (the interruption test), hence module level.
    """

    def __init__(self, directory: Path) -> None:
        self.path = directory / "documents.jsonl"
        self.document = Document(
            document_id="guide", content=DOC_CONTENT, tenant_id="public",
            visibility="public", owner_id="system", allowed_groups=(),
            allowed_users=(), classification=0, doc_version=1,
            source_uri="synthetic://guide",
        )
        self.path.write_text(json.dumps(asdict(self.document)) + "\n", encoding="utf-8")
        self.source_sha = hashlib.sha256(self.path.read_bytes()).hexdigest()
        self.chunks = chunk_document(self.document)
        self.points = [chunk_to_point(chunk, [1.0, 0.0]) for chunk in self.chunks]
        self.manifest_sha = verify_index_snapshot(self.chunks, self.points).payload_sha256
        self.events: list[tuple[object, ...]] = []
        self.audit = FakeAuditClient(self.points, self.events)
        self.query = FakeQueryClient(self.points, self.events)
        self.patchers = [
            patch(f"rag_hermes.g1_audited_candidates.{target}",
                  side_effect=lambda url, *, api_key="", _client=client: _client)
            for target, client in (("QdrantAuditClient", self.audit),
                                   ("QdrantRestClient", self.query))
        ]
        for patcher in self.patchers:
            patcher.start()

    def stop(self) -> None:
        for patcher in self.patchers:
            patcher.stop()

    def executor(self, **overrides):
        runtime = {
            "base_url": "http://localhost:6333", "collection": "audited_chunks",
            "source_path": self.path, "expected_source_sha256": self.source_sha,
            "expected_manifest_sha256": self.manifest_sha, "chunker": chunk_document,
            "embed_hybrid": lambda question: ([1.0, 0.0], {"7": 0.5}),
            "reranker": FakeReranker(self.events), "tokenizer": FakeTokenizer(),
            "documents": _documents(), "evaluation_manifest": _manifest(),
            "context_for_case": lambda case: AuthorizationContext(
                "public", "evaluator", (), 0),
            "k": 1, "top_k": 1,
            "gpu_manifest": {"job_id": "g1-micro-diagnostic", "protocol": {
                "evaluation_protocol": "docs/evaluation-protocol-v2.md",
                "evaluation_protocol_status": "DRAFT_not_frozen_run_is_not_pre_registered",
                "acceptance_criteria": "docs/acceptance-criteria.md",
                "configuration": "G1"}},
            "manifest_path": "manifests/gpu/g1-human-154.json",
            "manifest_sha256": "a" * 64, "code_revision": "b" * 40,
            "dataset_attestation": {"path": "data/benchmark/dataset-v2-human-154.jsonl",
                                    "sha256": "c" * 64},
            "source_attestation": {"path": "data/benchmark/g1-source.jsonl",
                                   "sha256": self.source_sha},
            "protocol_attestation": None,
            "generator_identity": {"repo_id": "Qwen/Qwen2.5-7B-Instruct",
                                   "revision": "a09a354"},
            "retrieval_profile": {"stage": "R3", "top_k": 1, "reranked": True},
            "hardware": {"python": "3.13"},
        }
        runtime.update(overrides)
        return bind_audited_executor(**runtime)


class BoundAuditedMicroPathTests(unittest.TestCase):
    """The micro core drives the REAL audited G1 path, on fake transports only.

    Fake Qdrant clients, fake reranker/tokenizer and a fake HTTP transport are
    used in EVERY test: nothing here attests a live index, a served checkpoint
    or any model behaviour.
    """

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.fixture = _BoundFixture(Path(temp.name))
        self.addCleanup(self.fixture.stop)
        self.chunks = self.fixture.chunks
        self.query = self.fixture.query
        self.events = self.fixture.events

    def executor(self, **overrides):
        return self.fixture.executor(**overrides)

    def test_bound_executor_runs_the_real_audited_campaign_for_eight_cases(self):
        execute = self.executor()
        result = run_micro(
            _micro_cases(), execute,
            lambda question, evidence: "Installez avec pipx [S1].", 1200,
        )
        body = result["private"]["body"]
        self.assertEqual(body["configuration"], "G1")
        self.assertEqual(body["status"], "intermediate_g1_rag_campaign")
        self.assertFalse(body["quality_gate_passed"])
        self.assertEqual([row["case_id"] for row in body["terminal_statuses"]], list(IDS))
        self.assertEqual(result["public"]["counts"], {"answered": len(IDS)})
        self.assertEqual(result["public"]["generator_call_count"], len(IDS))
        self.assertFalse(result["public"]["quality_gate_passed"])
        # One opening audit before every case, one closing audit at the end.
        self.assertEqual([event[0] for event in self.events][:2], ["schema", "audit"])
        self.assertEqual([event[0] for event in self.events][-1], "audit")
        self.assertEqual([event[0] for event in self.events].count("rerank"), len(IDS))
        self.assertEqual(result["public"]["stage_counts"], {
            "retrieval": {"ok": len(IDS)}, "budget": {"ok": len(IDS)},
            "rerank": {"ok": len(IDS)}, "generation": {"ok": len(IDS)},
            "citations": {"ok": len(IDS)},
        })
        self.assertEqual(len(result["private"]["stage_events"]), 5 * len(IDS))

    def test_budget_failure_is_not_inferred_as_reranker_or_generator_failure(self):
        class BadTokenizer:
            def __call__(self, *args, **kwargs):
                raise ValueError("SECRET budget problem")
        execute = self.executor(tokenizer=BadTokenizer())
        journal, path = self.private_journal()
        with self.assertRaises(ValueError):
            run_micro(_micro_cases(), execute, lambda q, e: "ok [S1]", 1200,
                      journal=journal)
        state = read_private_journal(path)
        stage = [row for row in state["records"] if row["kind"] == "stage"]
        self.assertEqual([(row["stage"], row["status"]) for row in stage],
                         [("retrieval", "ok"), ("budget", "error")])
        self.assertNotIn("SECRET", json.dumps(summarize_private_journal(path)))

    def test_retrieval_failure_is_recorded_before_abort_without_guessing_a_cause(self):
        self.query.fail = True
        journal, path = self.private_journal()
        with self.assertRaises(RuntimeError):
            run_micro(_micro_cases(), self.executor(), lambda q, e: "ok [S1]", 1200,
                      journal=journal)
        summary = summarize_private_journal(path)
        self.assertEqual(summary["stage_counts"], {"retrieval": {"error": 1}})
        self.assertEqual(summary["call_count"], 0)
        self.assertFalse(summary["complete"])

    def test_rerank_failure_is_recorded_without_blame_on_budget(self):
        def fail():
            raise RuntimeError("SECRET reranker")
        journal, path = self.private_journal()
        with self.assertRaises(RuntimeError):
            run_micro(_micro_cases(), self.executor(reranker=FakeReranker(self.events, fail)),
                      lambda q, e: "ok [S1]", 1200, journal=journal)
        self.assertEqual(summarize_private_journal(path)["stage_counts"], {
            "retrieval": {"ok": 1}, "budget": {"ok": 1}, "rerank": {"error": 1}})
        self.assertNotIn("SECRET", json.dumps(summarize_private_journal(path)))

    def test_bound_executor_refuses_to_let_a_caller_own_cases_or_generator(self):
        for forbidden in ({"cases": _micro_cases()},
                          {"generator": lambda question, evidence: "x"}):
            with self.subTest(forbidden=sorted(forbidden)):
                with self.assertRaises(ValueError):
                    self.executor(**forbidden)

    def test_an_executor_that_never_calls_the_generator_leaves_an_incomplete_journal(self):
        """Fabricated `answered` statuses are not observed cases."""
        journal, path = self.private_journal()
        cases = _micro_cases()

        def execute(selected, _generator):
            return {"terminal_statuses": [{"case_id": case["case_id"],
                                           "status": "answered"} for case in selected]}

        with self.assertRaisesRegex(ValueError, "answered status without a successful generator call"):
            run_micro(cases, execute, lambda question, evidence: "ok [S1]", 1200,
                      journal=journal)
        state = read_private_journal(path)
        self.assertEqual(state["call_case_ids"], [])
        self.assertFalse(state["complete"])
        self.assertEqual(state["execution_state"], "interrupted")
        self.assertFalse(summarize_private_journal(path)["complete"])

    def private_journal(self):
        temp = TemporaryDirectory(dir=Path.home())
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / "journal.jsonl"
        journal = PrivateJournal(path)
        self.addCleanup(journal.close)
        return journal, path

    def instrumented(self, transport):
        return InstrumentedGenerator("http://127.0.0.1:8000/v1", "fixture", transport)

    def test_strict_citation_rejection_is_journaled_per_case_as_backend_error(self):
        journal, path = self.private_journal()
        raw = json.dumps({"choices": [{"message": {"content": "SECRET prose sans source"},
                                       "finish_reason": "stop"}]}).encode()
        result = run_micro(_micro_cases(), self.executor(),
                           self.instrumented(lambda request, *, timeout: raw), 1200,
                           journal=journal)
        body = result["private"]["body"]
        self.assertEqual({row["status"] for row in body["terminal_statuses"]},
                         {"backend_error"})
        self.assertEqual({record["failure_code"] for record in body["answer_records"]},
                         {"generator_missing_citations"})
        self.assertTrue(all(record["answer"] is None for record in body["answer_records"]))
        self.assertNotIn("SECRET", json.dumps(result["public"]))
        state = read_private_journal(path)
        self.assertEqual(state["call_case_ids"], list(IDS))
        self.assertTrue(state["complete"])
        # A real audited traversal has retrieval/budget/rerank events as well:
        # `stage.call` is its own event sequence, never the generator call ID.
        stages = [row for row in state["records"] if row["kind"] == "stage"]
        self.assertEqual([row["call"] for row in stages],
                         list(range(1, 5 * len(IDS) + 1)))
        self.assertEqual(len([row for row in stages if row["stage"] == "retrieval"]),
                         len(IDS))
        self.assertEqual(state["records"][-1]["kind"], "run_complete")
        calls = [record for record in state["records"] if record["kind"] == "call"]
        self.assertEqual({record["failure_code"] for record in calls}, {"CITATIONS"})
        self.assertEqual(summarize_private_journal(path)["stage_counts"]["citations"],
                         {"error": len(IDS)})
        # The raw body is retained privately, correlated with its case.
        self.assertIn("SECRET", calls[0]["raw_http"])

    def test_http_timeout_and_decode_failures_are_journaled_with_direct_codes(self):
        journal, path = self.private_journal()
        attempts = []

        def transport(request, *, timeout):
            attempts.append(1)
            index = len(attempts)
            if index <= 3:
                raise HTTPError(request.full_url, 503, "SECRET OOM", {}, io.BytesIO(b"SECRET"))
            if index <= 6:
                raise TimeoutError("SECRET timeout")
            return b"not-json SECRET"

        result = run_micro(_micro_cases(), self.executor(),
                           self.instrumented(transport), 1200, journal=journal)
        body = result["private"]["body"]
        self.assertEqual({row["status"] for row in body["terminal_statuses"]},
                         {"backend_error"})
        state = read_private_journal(path)
        calls = [record for record in state["records"] if record["kind"] == "call"]
        self.assertEqual([record["failure_code"] for record in calls],
                         ["HTTP"] * 3 + ["TIMEOUT"] * 3 + ["DECODE"] * (len(IDS) - 6))
        self.assertEqual([record["case_id"] for record in calls], list(IDS))
        self.assertEqual(calls[0]["http_status"], 503)
        self.assertNotIn("OOM", json.dumps(result["public"]))
        self.assertNotIn("SECRET", json.dumps(result["public"]))

    def test_acl_divergence_aborts_the_run_and_leaves_an_incomplete_journal(self):
        journal, path = self.private_journal()
        forged = replace(self.chunks[0], owner_id="intruder")
        self.query.points = [chunk_to_point(forged, [1.0, 0.0])]
        with self.assertRaises(CanonicalAclError):
            run_micro(_micro_cases(), self.executor(),
                      lambda question, evidence: "Installez avec pipx [S1].", 1200,
                      journal=journal)
        state = read_private_journal(path)
        self.assertFalse(state["complete"])
        self.assertEqual(state["call_case_ids"], [])
        self.assertEqual([event[0] for event in self.events],
                         ["schema", "audit", "dense", "sparse"])


_KILLED_CHILD = '''
import os, signal, sys
from pathlib import Path
from tests.test_g1_micro_diagnostic import _BoundFixture, _micro_cases
from scripts.run_g1_micro_diagnostic import run_micro_to_private

fixture = _BoundFixture(Path(sys.argv[1]))
seen = []


def generator(question, evidence):
    seen.append(question)
    if len(seen) > 3:  # interrupt mid-run, after three acknowledged records
        os.kill(os.getpid(), signal.SIGKILL)
    return "Installez avec pipx [S1]."


run_micro_to_private(_micro_cases(), fixture.executor(), generator,
                     Path(sys.argv[2]), 1200, journal_path=Path(sys.argv[3]))
'''


class DurableJournalRunTests(unittest.TestCase):
    """Durability, resumption and the effective call/wall caps on the bound path."""

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        private = TemporaryDirectory(dir=Path.home())
        self.addCleanup(private.cleanup)
        self.private = Path(private.name)
        self.fixture = _BoundFixture(self.work)
        self.addCleanup(self.fixture.stop)

    def test_private_report_and_journal_are_both_written_mode_0600(self):
        report = self.private / "report.json"
        journal = self.private / "journal.jsonl"
        public = run_micro_to_private(
            _micro_cases(), self.fixture.executor(),
            lambda question, evidence: "Installez avec pipx [S1].",
            report, 1200, metadata={"dataset_sha256": "a" * 64},
            journal_path=journal,
        )
        self.assertNotIn("installer Hermes", json.dumps(public))
        self.assertEqual(public["counts"], {"answered": len(IDS)})
        self.assertEqual(report.stat().st_mode & 0o777, 0o600)
        self.assertEqual(journal.stat().st_mode & 0o777, 0o600)
        state = read_private_journal(journal)
        self.assertEqual(state["call_case_ids"], list(IDS))
        self.assertTrue(state["complete"])
        self.assertEqual(json.loads(report.read_text())["journal_path"], str(journal))
        with self.assertRaises(FileExistsError):
            run_micro_to_private(
                _micro_cases(), self.fixture.executor(),
                lambda question, evidence: "x", self.private / "other.json", 1200,
                journal_path=journal,
            )

    def test_killed_process_keeps_every_acknowledged_journal_record(self):
        import subprocess
        import sys

        report = self.private / "killed-report.json"
        journal = self.private / "killed-journal.jsonl"
        child_work = self.work / "child"
        child_work.mkdir()
        root = Path(__file__).resolve().parents[1]
        completed = subprocess.run(
            [sys.executable, "-c", _KILLED_CHILD, str(child_work), str(report),
             str(journal)],
            cwd=str(root), capture_output=True,
            env={**os.environ, "PYTHONPATH": str(root), "PYTHONDONTWRITEBYTECODE": "1"},
        )
        self.assertEqual(completed.returncode, -9, completed.stderr.decode())
        # The already-written records survived the kill, correlated by case_id.
        state = read_private_journal(journal)
        self.assertEqual(state["call_case_ids"], list(IDS[:3]))
        self.assertFalse(state["complete"])
        self.assertFalse(state["truncated_tail"])
        # An interrupted run publishes no report and no public summary at all.
        self.assertFalse(report.exists())
        self.assertNotIn(b"installer Hermes", completed.stdout + completed.stderr)

    def test_citation_failure_is_durable_before_the_next_case_aborts(self):
        report = self.private / "citation-abort-report.json"
        journal = self.private / "citation-abort-journal.jsonl"
        child_work = self.work / "citation-child"
        child_work.mkdir()
        script = '''
import json, os, signal, sys
from pathlib import Path
from tests.test_g1_micro_diagnostic import _BoundFixture, _micro_cases
from scripts.run_g1_micro_diagnostic import InstrumentedGenerator, run_micro_to_private
fixture = _BoundFixture(Path(sys.argv[1]))
seen = []
def transport(request, *, timeout):
    seen.append(1)
    if len(seen) == 2:
        os.kill(os.getpid(), signal.SIGKILL)
    return json.dumps({"choices": [{"message": {"content": "SECRET sans citation"},
                                    "finish_reason": "stop"}]}).encode()
generator = InstrumentedGenerator("http://127.0.0.1:8000/v1", "fixture", transport)
run_micro_to_private(_micro_cases(), fixture.executor(), generator,
                     Path(sys.argv[2]), 1200, journal_path=Path(sys.argv[3]))
'''
        import subprocess
        import sys
        root = Path(__file__).resolve().parents[1]
        completed = subprocess.run(
            [sys.executable, "-c", script, str(child_work), str(report), str(journal)],
            cwd=str(root), capture_output=True,
            env={**os.environ, "PYTHONPATH": str(root), "PYTHONDONTWRITEBYTECODE": "1"},
        )
        self.assertEqual(completed.returncode, -9, completed.stderr.decode())
        state = read_private_journal(journal)
        self.assertFalse(state["complete"])
        self.assertFalse(report.exists())
        self.assertEqual([r["case_id"] for r in state["records"]
                          if r["kind"] == "call"], [IDS[0]])
        self.assertEqual([(r["case_id"], r["status"]) for r in state["records"]
                          if r["kind"] == "stage" and r["stage"] == "citations"],
                         [(IDS[0], "error")])
        self.assertNotIn(b"SECRET", completed.stdout + completed.stderr)
        self.assertNotIn("SECRET", json.dumps(summarize_private_journal(journal)))

    def test_failed_calls_consume_the_eight_call_cap_and_are_journaled(self):
        journal = PrivateJournal(self.private / "capped.jsonl")
        self.addCleanup(journal.close)
        raw = json.dumps({"choices": [{"message": {"content": "prose sans source"},
                                       "finish_reason": "stop"}]}).encode()
        generator = InstrumentedGenerator("http://127.0.0.1:8000/v1", "fixture",
                                          lambda request, *, timeout: raw)
        result = run_micro(_micro_cases(), self.fixture.executor(), generator, 1200,
                           journal=journal)
        self.assertEqual(result["public"]["generator_call_count"], len(IDS))
        self.assertEqual(result["public"]["counts"], {"backend_error": len(IDS)})
        state = read_private_journal(journal.path)
        self.assertEqual(len(state["call_case_ids"]), len(IDS))
        self.assertTrue(all(record["failed"] for record in state["records"]
                            if record["kind"] == "call"))
        # One call beyond the frozen lot is refused even though all already failed.
        rogue = PrivateJournal(self.private / "rogue.jsonl")
        self.addCleanup(rogue.close)

        def ask_nine(cases, bounded):
            for case in list(cases) + [cases[0]]:
                bounded(case["question"], ())

        with self.assertRaises(RuntimeError):
            run_micro(_micro_cases(), ask_nine,
                      lambda question, evidence: "x", 1200, journal=rogue)
        self.assertEqual(len(read_private_journal(rogue.path)["call_case_ids"]), len(IDS))

    def test_transport_retries_are_counted_separately_and_ninth_request_is_blocked(self):
        attempts = []
        raw = json.dumps({"choices": [{"message": {"content": "ok [S1]"}}]}).encode()
        def transport(request, *, timeout):
            attempts.append(1)
            return raw
        generator = InstrumentedGenerator("http://127.0.0.1:8000/v1", "fixture", transport)
        original = generator._generator
        def retrying(question, evidence):
            original(question, evidence)
            return original(question, evidence)
        generator._generator = retrying
        journal = self.private / "retries.jsonl"
        with self.assertRaises(RuntimeError):
            run_micro_to_private(_micro_cases(), self.fixture.executor(), generator,
                                 self.private / "retries-report.json", 1200,
                                 journal_path=journal)
        # Deux tentatives de transport par cas : le plafond, égal au lot figé,
        # tombe au milieu d'un cas et bloque la requête suivante.
        self.assertEqual(len(attempts), len(IDS))
        self.assertFalse((self.private / "retries-report.json").exists())
        state = read_private_journal(journal)
        self.assertFalse(state["complete"])
        self.assertEqual(len(state["call_case_ids"]), len(IDS) // 2 + 1)
        self.assertEqual(summarize_private_journal(journal)["retry_request_count"],
                         len(IDS) // 2)
        self.assertEqual([r["transport_attempts"] for r in state["records"]
                          if r["kind"] == "call"], [2] * (len(IDS) // 2) + [0])

    def test_zero_transport_attempts_are_not_reported_as_model_calls(self):
        journal = PrivateJournal(self.private / "no-http.jsonl")
        self.addCleanup(journal.close)
        result = run_micro(_micro_cases(), self.fixture.executor(),
                           lambda q, e: "ok [S1]", 1200, journal=journal)
        self.assertEqual(result["public"]["generator_call_count"], len(IDS))
        self.assertIsNone(result["public"]["model_request_count"])
        self.assertEqual(result["public"]["model_request_count_basis"], "not_instrumented")

    def test_instrumented_generator_with_prior_observations_is_not_reused(self):
        raw = json.dumps({"choices": [{"message": {"content": "ok [S1]"}}]}).encode()
        generator = InstrumentedGenerator("http://127.0.0.1:8000/v1", "fixture",
                                          lambda request, *, timeout: raw)
        with self.assertRaises(Exception):
            generator("prior", ())
        with self.assertRaises(ValueError):
            run_micro(_micro_cases(), self.fixture.executor(), generator, 1200)

    def test_direct_transport_attempts_and_generator_invocations_are_distinct(self):
        raw = json.dumps({"choices": [{"message": {"content": "ok [S1]"}}]}).encode()
        generator = InstrumentedGenerator("http://127.0.0.1:8000/v1", "fixture",
                                          lambda request, *, timeout: raw)
        result = run_micro(_micro_cases(), self.fixture.executor(), generator, 1200)
        self.assertEqual(result["public"]["generator_call_count"], len(IDS))
        self.assertEqual(result["public"]["model_request_count"], len(IDS))
        self.assertEqual(result["public"]["model_response_count"], len(IDS))
        self.assertFalse(result["public"]["model_calls_real_verified"])
        self.assertEqual(result["public"]["retry_request_count"], 0)
        self.assertEqual(result["public"]["model_request_count_basis"], "transport_attempts")

    def test_spending_contract_requires_a_real_enforced_total_cap(self):
        contract = dict(max_usd="2.00", gpu_usd_per_hour="0.59",
                        max_gpu_seconds=1200, startup_seconds=120,
                        storage_max_usd="0.20", model_max_usd="0.30",
                        other_max_usd="0.10", shutdown_enforced=True,
                        storage_cleanup_enforced=True)
        validated = validate_spending_contract(contract)
        self.assertEqual(validated["max_usd"], "2.00")
        for mutation in ({"shutdown_enforced": False}, {"storage_cleanup_enforced": False},
                         {"max_usd": "0.01"}, {"gpu_usd_per_hour": "NaN"},
                         {"storage_max_usd": "Infinity"}, {"startup_seconds": -1}):
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                validate_spending_contract({**contract, **mutation})

    def test_wall_deadline_abort_keeps_the_journal_and_publishes_nothing(self):
        import time

        report = self.private / "late-report.json"
        journal = self.private / "late-journal.jsonl"

        def slow(question, evidence):
            time.sleep(0.4)
            return "Installez avec pipx [S1]."

        with self.assertRaisesRegex(RuntimeError, "wall deadline exceeded"):
            run_micro_to_private(_micro_cases(), self.fixture.executor(), slow,
                                 report, 1, journal_path=journal)
        state = read_private_journal(journal)
        self.assertFalse(state["complete"])
        self.assertFalse(report.exists())
        calls = state["call_case_ids"]
        self.assertTrue(1 <= len(calls) <= len(IDS), calls)
        # Whatever the machine's speed, the records stay ordered and unique.
        self.assertEqual(calls, list(IDS[:len(calls)]))

    def test_interrupted_journal_summary_publishes_counts_only(self):
        journal = PrivateJournal(self.private / "mixed.jsonl")
        self.addCleanup(journal.close)
        attempts = []

        def transport(request, *, timeout):
            attempts.append(1)
            if len(attempts) <= 2:
                raise HTTPError(request.full_url, 503, "SECRET OOM", {},
                                io.BytesIO(b"SECRET"))
            return json.dumps({"choices": [{"message": {
                "content": "SECRET prose sans source"}, "finish_reason": "stop"}]}).encode()

        generator = InstrumentedGenerator("http://127.0.0.1:8000/v1", "fixture", transport)
        run_micro(_micro_cases(), self.fixture.executor(), generator, 1200,
                  journal=journal)
        summary = summarize_private_journal(journal.path)
        self.assertEqual(summary["call_count"], len(IDS))
        self.assertEqual(summary["failed_count"], len(IDS))
        self.assertEqual(summary["failure_codes"],
                         {"HTTP": 2, "CITATIONS": len(IDS) - 2})
        self.assertEqual(summary["http_statuses"], {"503": 2})
        self.assertTrue(summary["complete"])
        self.assertFalse(summary["truncated_tail"])
        self.assertEqual(
            summary["limitations"],
            "Counts of locally observed transport facts; no cause, no quality verdict",
        )
        # Counts only: no case ID, no question, no answer, no raw body.
        rendered = json.dumps(summary)
        for leak in ("SECRET", "OOM", "m-004", "installer Hermes", "prose"):
            self.assertNotIn(leak, rendered)


class PrivateJournalTests(unittest.TestCase):

    def setUp(self):
        temp = TemporaryDirectory(dir=Path.home())
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.path = self.directory / "journal.jsonl"

    def test_journal_is_exclusive_mode_0600_and_appends_one_line_per_record(self):
        journal = PrivateJournal(self.path)
        try:
            journal.append({"kind": "call", "case_id": IDS[0], "call": 1,
                            "failed": False, "raw_http": "SECRET RESPONSE"})
            journal.append({"kind": "call", "case_id": IDS[1], "call": 2, "failed": False})
            self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
            # Already durable BEFORE the journal is closed.
            self.assertEqual(len(self.path.read_bytes().splitlines()), 2)
            with self.assertRaises(FileExistsError):
                PrivateJournal(self.path)
        finally:
            journal.close()
        state = read_private_journal(self.path)
        self.assertEqual([record["case_id"] for record in state["records"]],
                         [IDS[0], IDS[1]])
        self.assertFalse(state["complete"])
        self.assertFalse(state["truncated_tail"])

    def test_journal_refuses_a_duplicate_case_and_call_record(self):
        journal = PrivateJournal(self.path)
        self.addCleanup(journal.close)
        journal.append({"kind": "call", "case_id": IDS[0], "call": 1, "failed": False})
        with self.assertRaises(ValueError):
            journal.append({"kind": "call", "case_id": IDS[0], "call": 1, "failed": False})
        for invalid in ({"kind": "call", "case_id": IDS[1]},
                        {"kind": "call", "call": 2},
                        {"kind": "forged", "case_id": IDS[1], "call": 2}):
            with self.subTest(invalid=sorted(invalid)):
                with self.assertRaises(ValueError):
                    journal.append(invalid)
        self.assertEqual(len(self.path.read_bytes().splitlines()), 1)

    def test_journal_refuses_a_path_inside_any_git_worktree(self):
        (self.directory / ".git").mkdir()
        with self.assertRaises(ValueError):
            PrivateJournal(self.directory / "journal.jsonl")
        self.assertFalse((self.directory / "journal.jsonl").exists())

    def test_reader_keeps_written_records_and_flags_a_partial_tail(self):
        journal = PrivateJournal(self.path)
        journal.append({"kind": "call", "case_id": IDS[0], "call": 1, "failed": False})
        journal.close()
        with self.path.open("ab") as handle:  # an interrupted partial write
            handle.write(b'{"kind": "call", "case_id": "m-004-fr", "ca')
        state = read_private_journal(self.path)
        self.assertEqual([record["case_id"] for record in state["records"]], [IDS[0]])
        self.assertTrue(state["truncated_tail"])
        self.assertFalse(state["complete"])

    def test_reader_fails_closed_on_duplicated_records(self):
        journal = PrivateJournal(self.path)
        journal.append({"kind": "call", "case_id": IDS[0], "call": 1, "failed": False})
        journal.close()
        with self.path.open("ab") as handle:  # a replayed/concatenated journal
            handle.write(self.path.read_bytes())
        with self.assertRaises(ValueError):
            read_private_journal(self.path)

    def test_public_summary_never_echoes_a_forged_private_failure_code(self):
        journal = PrivateJournal(self.path)
        # A forged failure code is rejected by the writer; private body stays private.
        with self.assertRaises(ValueError):
            journal.append({"kind": "call", "case_id": IDS[0], "call": 1,
                            "failed": False, "failure_code": "SECRET RESPONSE"})
        journal.append({"kind": "call", "case_id": IDS[0], "call": 1,
                        "failed": False, "raw_http": "SECRET BODY"})
        journal.close()
        summary = summarize_private_journal(self.path)
        self.assertNotIn("SECRET", json.dumps(summary))
        self.assertEqual(summary["failure_codes"], {})

    def test_completion_marker_with_a_partial_tail_is_not_complete(self):
        journal = PrivateJournal(self.path)
        with self.assertRaises(ValueError):
            journal.append({"kind": "run_complete", "generator_call_count": len(IDS)})
        journal.close()
        with self.path.open("ab") as handle:
            handle.write(b'{"kind":')
        self.assertFalse(summarize_private_journal(self.path)["complete"])

    def test_completion_requires_ordered_unique_calls_and_consistent_counts(self):
        for case_ids, numbers, marker in (
            ([], [], 0),
            ([IDS[0]] * len(IDS), list(range(1, len(IDS) + 1)), len(IDS)),
            (list(reversed(IDS)), list(range(1, len(IDS) + 1)), len(IDS)),
            (list(IDS[:-1]), list(range(1, len(IDS))), len(IDS) - 1),
            (list(IDS), [1] * len(IDS), len(IDS)),
            (list(IDS), list(range(1, len(IDS) + 1)), len(IDS) - 1),
        ):
            with self.subTest(case_ids=case_ids, numbers=numbers, marker=marker):
                path = self.directory / f"invalid-{len(list(self.directory.iterdir()))}.jsonl"
                with path.open("wb") as handle:
                    for case_id, number in zip(case_ids, numbers):
                        handle.write((json.dumps({"kind": "call", "case_id": case_id,
                                                  "call": number}) + "\n").encode())
                    handle.write((json.dumps({"kind": "run_complete",
                                              "generator_call_count": marker,
                                              "counts": {"answered": len(IDS)}}) + "\n").encode())
                path.chmod(0o600)  # unknown journal still requires private permissions
                self.assertFalse(read_private_journal(path)["complete"])
                self.assertFalse(summarize_private_journal(path)["complete"])

    def test_completion_rejects_missing_or_inconsistent_stage_events(self):
        journal = PrivateJournal(self.path)
        self.addCleanup(journal.close)
        for index, case_id in enumerate(IDS, 1):
            journal.append({"kind": "call", "case_id": case_id, "call": index,
                            "failed": False})
        journal.append({"kind": "run_complete", "generator_call_count": len(IDS),
                        "terminal_status_count": len(IDS),
                        "counts": {"answered": len(IDS)}})
        self.assertFalse(read_private_journal(self.path)["complete"])


class MicroDiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.cases = [{"case_id": case_id, "question": "SECRET QUESTION " + case_id}
                      for case_id in IDS]

    def test_exact_order_and_no_extra_or_missing_id(self):
        selected = select_cases(list(reversed(self.cases)))
        self.assertEqual([case["case_id"] for case in selected], list(IDS))
        for altered in (self.cases[:-1], self.cases + [{"case_id": "unexpected"}],
                        self.cases + [self.cases[0]]):
            with self.subTest(altered=altered):
                with self.assertRaises(ValueError):
                    select_cases(altered)

    def test_eight_calls_max_and_one_terminal_status_per_case(self):
        calls = []
        def execute(cases, generator):
            for case in cases:
                calls.append(case["case_id"])
                generator(case["question"], ())
            return {"terminal_statuses": [{"case_id": c["case_id"], "status": "abstained"}
                                          for c in cases],
                    "answer_records": [{"case_id": c["case_id"], "question": c["question"],
                                        "answer": "SECRET ANSWER"} for c in cases]}
        result = run_micro(self.cases, execute, lambda q, e: "SECRET ANSWER", 1200)
        self.assertEqual(calls, list(IDS))
        self.assertEqual(result["public"]["counts"], {"abstained": len(IDS)})
        self.assertNotIn("SECRET", json.dumps(result["public"]))
        self.assertIn("SECRET ANSWER", json.dumps(result["private"]))
        with self.assertRaises(ValueError):
            run_micro(self.cases, lambda c, g: {"terminal_statuses": [
                {"case_id": IDS[0], "status": "answered"}] * len(IDS)},
                lambda q, e: "ok", 1200)
        with self.assertRaises(ValueError):
            run_micro(self.cases, lambda c, g: {"terminal_statuses": [
                {"case_id": item, "status": "answered"} for item in IDS[:-1]]},
                lambda q, e: "ok", 1200)

    def test_duplicate_question_cannot_consume_calls_for_other_cases(self):
        def duplicate(cases, generator):
            generator(cases[0]["question"], ())
            generator(cases[0]["question"], ())
        with self.assertRaises(RuntimeError):
            run_micro(self.cases, duplicate, lambda q, e: "x", 1200)

    def test_existing_process_alarm_is_not_overwritten(self):
        import signal
        signal.setitimer(signal.ITIMER_REAL, 60)
        called = []
        def execute(c, g):
            called.append(True)
            return {}
        try:
            with self.assertRaises(ValueError):
                run_micro(self.cases, execute, lambda q, e: "x", 1200)
            self.assertEqual(called, [])
            self.assertGreater(signal.getitimer(signal.ITIMER_REAL)[0], 0)
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)

    def test_deadline_and_call_limit_fail_closed(self):
        with self.assertRaises(ValueError):
            run_micro(self.cases, lambda c, g: {}, lambda q, e: "x", 1201)
        with self.assertRaises(ValueError):
            run_micro(self.cases, lambda c, g: {}, lambda q, e: "x", 0)
        def extra(cases, generator):
            for _ in range(len(IDS) + 1):
                generator("SECRET QUESTION", ())
        with self.assertRaises(RuntimeError):
            run_micro(self.cases, extra, lambda q, e: "x", 1200)

    def test_wall_alarm_interrupts_blocked_executor(self):
        import signal
        import time
        with self.assertRaisesRegex(RuntimeError, "wall deadline exceeded"):
            run_micro(self.cases, lambda c, g: time.sleep(2), lambda q, e: "x", 1)
        self.assertEqual(signal.getitimer(signal.ITIMER_REAL)[0], 0)

    def test_direct_evidence_codes_not_speculative(self):
        self.assertEqual(classify_transport(http_status=503), "HTTP")
        self.assertEqual(classify_transport(timed_out=True), "TIMEOUT")
        self.assertEqual(classify_transport(raw=b"not-json"), "DECODE")
        raw = json.dumps({"choices": [{"message": {"content": "Uncited SECRET"}}]}).encode()
        self.assertEqual(classify_transport(raw=raw, failure=True, evidence_count=1), "CITATIONS")
        self.assertEqual(classify_transport(raw=raw, failure=False, evidence_count=1), "UNKNOWN")
        self.assertEqual(classify_transport(error_text="OOM context length exceeded"), "UNKNOWN")
        self.assertEqual(classify_transport(), "UNKNOWN")

    def test_instrumented_fake_transport_retains_raw_only_privately(self):
        raw = json.dumps({"choices": [{"message": {"content": "SECRET RESPONSE"},
                                       "finish_reason": "stop"}],
                          "usage": {"prompt_tokens": 9, "completion_tokens": 3}}).encode()
        transport = lambda request, *, timeout: raw
        generator = InstrumentedGenerator("http://127.0.0.1:8000/v1", "fixture", transport)
        with self.assertRaises(Exception):
            generator("SECRET QUESTION", ())
        self.assertEqual(generator.observations[0]["failure_code"], "CITATIONS")
        self.assertEqual(generator.observations[0]["usage"],
                         {"prompt_tokens": 9, "completion_tokens": 3})
        self.assertEqual(generator.observations[0]["raw_model_output"], "SECRET RESPONSE")
        generator.observations.clear()
        def execute(c, g):
            with self.assertRaises(Exception):
                g(c[0]["question"], ())
            return {"terminal_statuses": [
                {"case_id": case["case_id"], "status": "backend_error"} for case in c]}
        result = run_micro(self.cases, execute, generator, 1200)
        self.assertNotIn("SECRET", json.dumps(result["public"]))
        self.assertEqual(len(result["private"]["transport_observations"]), 1)
        self.assertEqual(result["private"]["call_timings"][0]["case_id"], IDS[0])

    def test_uncited_oversized_content_is_unknown_not_citation_cause(self):
        raw = json.dumps({"choices": [{"message": {"content": "SENSITIVE " * 3000}}]}).encode()
        generator = InstrumentedGenerator("http://127.0.0.1:8000/v1", "fixture",
                                          lambda request, *, timeout: raw)
        with self.assertRaises(Exception):
            generator("q", ())
        self.assertEqual(generator.observations[0]["failure_code"], "UNKNOWN")

    def test_http_and_timeout_are_direct_not_oom_guess(self):
        def http(request, *, timeout):
            raise HTTPError(request.full_url, 503, "SECRET OOM", {}, io.BytesIO(b"SECRET"))
        generator = InstrumentedGenerator("http://127.0.0.1:8000/v1", "fixture", http)
        with self.assertRaises(Exception):
            generator("secret", ())
        self.assertEqual(generator.observations[0]["failure_code"], "HTTP")
        self.assertEqual(generator.observations[0]["http_status"], 503)
        self.assertNotIn("OOM", json.dumps(generator.observations))
        def timed_out(request, *, timeout):
            raise TimeoutError("SECRET timeout")
        generator = InstrumentedGenerator("http://127.0.0.1:8000/v1", "fixture", timed_out)
        with self.assertRaises(Exception):
            generator("secret", ())
        self.assertEqual(generator.observations[0]["failure_code"], "TIMEOUT")
        self.assertIsNone(generator.observations[0]["raw_model_output"])

    def test_preflight_pins_real_inputs_without_contacting_endpoint(self):
        root = Path(__file__).resolve().parents[1]
        state = preflight_inputs(root)
        self.assertEqual(len(state["cases"]), len(IDS))
        self.assertEqual([x["case_id"] for x in state["cases"]], list(IDS))
        self.assertEqual(state["pins"]["dataset_sha256"],
                         "4613e8b3b84fb7b24ad66cf01329f40d95934bec189fe7f6cddf1eb751c767d4")
        self.assertFalse(state["go_live"])
        self.assertFalse(state["served_checkpoint_verified"])
        self.assertFalse(state["index_available"])
        self.assertEqual(state["historical_index_sha256"],
                         "1bc022a3d07e7ce2273e087c8df79d8f41dab005174d6f7ada4c3e979d5d5849")
        self.assertEqual(state["requested_model_revision"],
                         "a09a35458c702b33eeacc393d103063234e8bc28")
        with TemporaryDirectory(dir=Path.home()) as private:
            # A byte change to the manifest must fail before any model call.
            fixture = Path(private)
            (fixture / "manifests/gpu").mkdir(parents=True)
            (fixture / "manifests/gpu/g1-human-154.json").write_text("{}")
            with self.assertRaises(ValueError):
                preflight_inputs(fixture)

    def test_completed_private_report_and_public_stdout_are_separate(self):
        def execute(cases, generator):
            # A COMPLETE run: every frozen case reaches the generator, so the
            # report's derived `complete` is earned rather than asserted. The
            # records stay aligned on the frozen case order — a short or
            # misaligned `answer_records` must fail the run, not disarm a check.
            for case in cases:
                generator(case["question"], ())
            return {"terminal_statuses": [
                {"case_id": case["case_id"], "status": "backend_error"} for case in cases],
                "answer_records": [{"case_id": case["case_id"],
                                    "question": "SECRET QUESTION",
                                    "answer": "SECRET ANSWER"} for case in cases]}
        with TemporaryDirectory(dir=Path.home()) as private:
            path = Path(private) / "diagnostic.json"
            public = run_micro_to_private(self.cases, execute, lambda q, e: "SECRET ANSWER",
                                          path, 1200, metadata={"dataset_sha256": "a" * 64})
            self.assertNotIn("SECRET", json.dumps(public))
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            saved = json.loads(path.read_text())
            self.assertTrue(saved["complete"])
            self.assertEqual(saved["generator_call_count"], len(IDS))
            self.assertIn("SECRET ANSWER", json.dumps(saved))
            with self.assertRaises(FileExistsError):
                run_micro_to_private(self.cases, execute, lambda q, e: "x", path, 1200)

    def test_a_run_without_citation_evidence_is_reported_incomplete(self):
        """Absent `answer_records` leaves the citation stage unwitnessed.

        The report then has no right to call itself complete: completeness is
        DERIVED from the observed per-case stages, never asserted, so an
        executor that publishes an answer per case without citation evidence
        yields `complete=False` instead of a silently trusted summary.
        """
        def execute(cases, generator):
            for case in cases:
                generator(case["question"], ())
            return {"terminal_statuses": [
                {"case_id": case["case_id"], "status": "answered"} for case in cases]}
        result = run_micro(self.cases, execute, lambda q, e: "ok [S1]", 1200)
        self.assertEqual(result["public"]["generator_call_count"], len(IDS))
        self.assertFalse(result["private"]["complete"])

    def test_private_write_refuses_a_different_git_worktree(self):
        with TemporaryDirectory(dir=Path.home()) as private:
            foreign_repo = Path(private)
            (foreign_repo / ".git").mkdir()
            with self.assertRaises(ValueError):
                private_write(foreign_repo / "secret.json", b"SECRET")
            self.assertFalse((foreign_repo / "secret.json").exists())

    def test_private_write_is_exclusive_mode_0600_and_outside_repo(self):
        with TemporaryDirectory(dir=Path.home()) as private:
            path = Path(private) / "result.json"
            private_write(path, b"SECRET ANSWER")
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            with self.assertRaises(FileExistsError):
                private_write(path, b"overwrite")
        with self.assertRaises(ValueError):
            private_write(Path(__file__).parent / "forbidden.json", b"SECRET")


if __name__ == "__main__":
    unittest.main()
