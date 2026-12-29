"""CPU-only checks for the paired real-generator benchmark (never quality-eligible)."""
from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from typing import cast
import unittest
from unittest.mock import patch

from rag_hermes.acl import Chunk
from rag_hermes.generator import ABSTENTION_ANSWER
from rag_hermes.generator_strict_benchmark import (
    BenchmarkCase, prepare_cases, report_run, run_case,
    open_private_output, run_pair, strict_marker_window_count,
)
from scripts import run_generator_strict_ab as cli

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "data/benchmark/dataset-v2-human-154.jsonl"
CORPUS = ROOT / "data/generated/hermes_public_documents-human-154.jsonl"


class GeneratorStrictBenchmarkTests(unittest.TestCase):
    def example_case(self, *, should_abstain: bool = False) -> BenchmarkCase:
        evidence = (Chunk(
            chunk_id="c", document_id="d", text="L'installation utilise pipx.",
            tenant_id="public", visibility="public", allowed_groups=(),
            allowed_users=(), owner_id="a", classification=0, doc_version=1,
            source_sha="0" * 64,
        ),)
        return BenchmarkCase("case-1", "Comment installer ?", should_abstain,
                             evidence, "gold_span_with_context", "a" * 64, "b" * 64)

    def test_raw_unsourced_completion_is_preserved_when_generator_rejects(self) -> None:
        raw_text = "Réponse sans citation"
        def transport(_request, *, timeout):
            return json.dumps({"choices": [{"message": {"content": raw_text}}]}).encode()

        record = run_case(self.example_case(), strict=False,
                          base_url="http://127.0.0.1:8000/v1", model="mock",
                          transport=transport)
        self.assertEqual(record["status"], "generator_rejected")
        self.assertEqual(record["raw_output"], raw_text)
        self.assertIsNone(record["answer"])
        self.assertGreaterEqual(record["latency_ms"], 0)

    def test_summary_separates_raw_invalid_answers_from_false_abstentions(self) -> None:
        from dataclasses import replace
        first = self.example_case()
        second = replace(first, case_id="case-2")
        third = replace(first, case_id="case-3", should_abstain=True)
        records = [
            {"case_id": "case-1", "question": first.question,
             "raw_output": ABSTENTION_ANSWER, "status": "abstained",
             "latency_ms": 10.0, "evidence_text": first.evidence[0].text},
            {"case_id": "case-2", "question": second.question,
             "raw_output": "Réponse sans citation", "status": "generator_rejected",
             "latency_ms": 20.0, "evidence_text": second.evidence[0].text},
            {"case_id": "case-3", "question": third.question,
             "raw_output": "Réponse [S1]", "status": "answered",
             "latency_ms": 30.0, "evidence_text": third.evidence[0].text},
        ]
        report = report_run((first, second, third), records, strict=True, model="mock")
        self.assertEqual(report["counts"]["raw_invalid_or_unsourced"], 1)
        self.assertEqual(report["counts"]["abstentions"], 1)
        self.assertEqual(report["counts"]["false_abstentions"], 1)
        self.assertEqual(report["percent"]["raw_invalid_or_unsourced"], round(100 / 3, 2))
        self.assertEqual(report["percent"]["abstentions"], round(100 / 3, 2))
        self.assertEqual(report["percent"]["false_abstentions_on_answerable"], 50.0)
        self.assertEqual(report["latency_ms"], {"p50": 20.0, "p95": 30.0})
        self.assertEqual(report["false_abstention_examples"][0]["raw_output"],
                         ABSTENTION_ANSWER)
        self.assertEqual(report["examples_available"], 1)
        self.assertEqual(report["strict_marker_window_count"], 0)
        self.assertEqual(report["comparison_scope"],
                         "descriptive_only_no_causal_strict_effect_estimate")

    def test_strict_toggle_changes_only_post_generation_quote_gate(self) -> None:
        from dataclasses import replace
        case = self.example_case()
        case = replace(case, evidence=(replace(case.evidence[0],
                                               text="L'installation utilise pipx. [S42]"),))
        self.assertEqual(strict_marker_window_count((case,)), 1)
        raw_text = "L'installation utilise pipx [S1]."
        def transport(_request, *, timeout):
            return json.dumps({"choices": [{"message": {"content": raw_text}}]}).encode()

        off = run_case(case, strict=False, base_url="http://127.0.0.1:8000/v1",
                       model="mock", transport=transport)
        on = run_case(case, strict=True, base_url="http://127.0.0.1:8000/v1",
                      model="mock", transport=transport)
        self.assertEqual((off["status"], on["status"]), ("answered", "guard_rejected"))
        self.assertEqual(off["raw_output"], on["raw_output"])
        report = report_run((case,), [on], strict=True, model="mock")
        counts = cast(dict[str, int], report["counts"])
        self.assertEqual(counts["guard_rejections"], 1)
        self.assertEqual(counts["generator_rejections"], 0)

    def test_raw_transcript_is_exclusive_private_and_not_in_repository(self) -> None:
        with tempfile.TemporaryDirectory(dir=Path.home()) as temporary:
            path = Path(temporary) / "run.jsonl"
            with open_private_output(path, repo_root=ROOT) as output:
                output.write("private model output\n")
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            with self.assertRaises((FileExistsError, ValueError)):
                with open_private_output(path, repo_root=ROOT):
                    pass
            symlink = Path(temporary) / "alias"
            symlink.symlink_to(path)
            with self.assertRaises(ValueError):
                with open_private_output(symlink, repo_root=ROOT):
                    pass
        with self.assertRaises(ValueError):
            with open_private_output(ROOT / "raw-run.jsonl", repo_root=ROOT):
                pass

    def test_swapped_output_directory_is_not_followed(self) -> None:
        from unittest.mock import patch
        from rag_hermes import generator_strict_benchmark as benchmark
        with tempfile.TemporaryDirectory(dir=Path.home()) as temporary:
            parent = Path(temporary)
            private = parent / "private"
            private.mkdir(mode=0o700)
            destination = parent / "destination"
            destination.mkdir(mode=0o700)
            path = private / "run.jsonl"
            original = benchmark.preflight_private_output

            def swap(path, *, repo_root):
                original(path, repo_root=repo_root)
                private.rename(parent / "old-private")
                private.symlink_to(destination, target_is_directory=True)

            with patch.object(benchmark, "preflight_private_output", side_effect=swap):
                with self.assertRaises((ValueError, OSError)):
                    with open_private_output(path, repo_root=ROOT) as output:
                        output.write("sensitive\n")
            self.assertFalse((destination / "run.jsonl").exists())

    def test_network_failure_marks_transcript_incomplete_not_abstained(self) -> None:
        def disconnected(_request, *, timeout):
            raise OSError("offline")
        with tempfile.TemporaryDirectory(dir=Path.home()) as temporary:
            with self.assertRaises(RuntimeError):
                run_pair((self.example_case(),), base_url="http://127.0.0.1:8000/v1",
                         model="mock", output_dir=Path(temporary), repo_root=ROOT,
                         transport=disconnected)
            off = Path(temporary) / "strict-off.jsonl"
            events = [json.loads(line) for line in off.read_text().splitlines()]
            self.assertEqual([event["kind"] for event in events], ["header"])
            self.assertFalse(events[0]["complete"])

    def test_output_directory_handle_is_pinned_during_both_runs(self) -> None:
        from unittest.mock import patch
        from rag_hermes import generator_strict_benchmark as benchmark
        with tempfile.TemporaryDirectory(dir=Path.home()) as temporary:
            parent = Path(temporary)
            output_dir = parent / "original"
            output_dir.mkdir(mode=0o700)
            destination = parent / "destination"
            destination.mkdir(mode=0o700)
            original_run_case = benchmark.run_case
            def relocated(*args, **kwargs):
                if output_dir.is_dir() and not output_dir.is_symlink():
                    output_dir.rename(parent / "old-original")
                    output_dir.symlink_to(destination, target_is_directory=True)
                return original_run_case(*args, **kwargs)
            def transport(_request, *, timeout):
                return json.dumps({"choices": [{"message": {
                    "content": ABSTENTION_ANSWER,
                }}]}).encode()
            with patch.object(benchmark, "run_case", side_effect=relocated):
                run_pair((self.example_case(),), base_url="http://127.0.0.1:8000/v1",
                         model="mock", output_dir=output_dir, repo_root=ROOT,
                         transport=transport)
            self.assertEqual(list(destination.iterdir()), [])
            self.assertEqual(sorted(path.name for path in (parent / "old-original").iterdir()),
                             ["strict-off.jsonl", "strict-on.jsonl"])

    def test_run_pair_rejects_directory_swap_after_preflight(self) -> None:
        from unittest.mock import patch
        from rag_hermes import generator_strict_benchmark as benchmark
        with tempfile.TemporaryDirectory(dir=Path.home()) as temporary:
            parent = Path(temporary)
            output_dir = parent / "original"
            output_dir.mkdir(mode=0o700)
            destination = parent / "destination"
            destination.mkdir(mode=0o700)
            original_preflight = benchmark.preflight_private_output
            checked = 0

            def swap_after_both(path, *, repo_root):
                nonlocal checked
                original_preflight(path, repo_root=repo_root)
                checked += 1
                if checked == 2:
                    output_dir.rename(parent / "old-original")
                    output_dir.symlink_to(destination, target_is_directory=True)

            with patch.object(benchmark, "preflight_private_output", side_effect=swap_after_both):
                with self.assertRaises((ValueError, OSError)):
                    run_pair((self.example_case(),), base_url="http://127.0.0.1:8000/v1",
                             model="mock", output_dir=output_dir, repo_root=ROOT)
            self.assertEqual(checked, 2)
            self.assertEqual(list(destination.iterdir()), [])

    def test_second_run_failure_does_not_make_pair_complete(self) -> None:
        calls = 0

        def drops_second(_request, *, timeout):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("offline")
            return json.dumps({"choices": [{"message": {
                "content": ABSTENTION_ANSWER,
            }}]}).encode()

        with tempfile.TemporaryDirectory(dir=Path.home()) as temporary:
            with self.assertRaises(RuntimeError):
                run_pair((self.example_case(),), base_url="http://127.0.0.1:8000/v1",
                         model="mock", output_dir=Path(temporary), repo_root=ROOT,
                         transport=drops_second)
            off = [json.loads(line) for line in
                   (Path(temporary) / "strict-off.jsonl").read_text().splitlines()]
            on = [json.loads(line) for line in
                  (Path(temporary) / "strict-on.jsonl").read_text().splitlines()]
            self.assertEqual([event["kind"] for event in off],
                             ["header", "case", "complete"])
            self.assertEqual([event["kind"] for event in on], ["header"])
            self.assertEqual(calls, 2)

    def test_paired_runs_preserve_identical_case_order_and_raw_outputs(self) -> None:
        from dataclasses import replace
        first = self.example_case()
        cases = (first, replace(first, case_id="case-2"))
        seen_requests = []
        def transport(request, *, timeout):
            seen_requests.append(json.loads(request.data))
            return json.dumps({"choices": [{"message": {
                "content": ABSTENTION_ANSWER,
            }}]}).encode()

        with tempfile.TemporaryDirectory(dir=Path.home()) as temporary:
            off, on = run_pair(cases, base_url="http://127.0.0.1:8000/v1",
                               model="mock", output_dir=Path(temporary),
                               repo_root=ROOT, transport=transport)
            self.assertEqual(len(seen_requests), 4)
            self.assertEqual(seen_requests[:2], seen_requests[2:])
            self.assertTrue(all(request["temperature"] == 0
                                and request["max_tokens"] == 512
                                for request in seen_requests))
            self.assertEqual(off["strict_citations"], False)
            self.assertEqual(on["strict_citations"], True)
            self.assertEqual(on["counts"]["false_abstentions"], 2)
            self.assertEqual(on["examples_available"], 2)
            for mode in ("off", "on"):
                path = Path(temporary) / f"strict-{mode}.jsonl"
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                events = [json.loads(line) for line in path.read_text().splitlines()]
                self.assertEqual([event["kind"] for event in events],
                                 ["header", "case", "case", "complete"])
                self.assertEqual(events[1]["record"]["raw_output"], ABSTENTION_ANSWER)
            with self.assertRaises((FileExistsError, ValueError)):
                run_pair(cases, base_url="http://127.0.0.1:8000/v1", model="mock",
                         output_dir=Path(temporary), repo_root=ROOT, transport=transport)
            self.assertEqual(len(seen_requests), 4)


    def test_pinned_human_cases_have_verifiable_fixed_evidence(self) -> None:
        dataset = DATASET.read_bytes()
        corpus = CORPUS.read_bytes()
        cases = prepare_cases(dataset, corpus)
        self.assertEqual(len(cases), 154)
        self.assertEqual(sum(not case.should_abstain for case in cases), 122)
        self.assertEqual(sum(case.should_abstain for case in cases), 32)
        self.assertEqual(len({case.case_id for case in cases}), len(cases))
        self.assertTrue(all(len(case.evidence) == 1 for case in cases))
        self.assertTrue(all(case.evidence[0].visibility == "public" for case in cases))
        self.assertTrue(all(case.evidence[0].text for case in cases))
        self.assertTrue(all(case.evidence_kind == "gold_span_with_context"
                            for case in cases if not case.should_abstain))
        self.assertTrue(all(case.evidence_kind == "lexical_first_chunk_top1_no_answer"
                            for case in cases if case.should_abstain))
        self.assertEqual(hashlib.sha256(corpus).hexdigest(), cases[0].corpus_sha256)
        # No source passage can trigger the strict post-generation guard here.
        self.assertEqual(strict_marker_window_count(cases), 0)

    def test_cli_refuses_paid_pair_when_strict_guard_cannot_change_fixed_completions(self):
        with tempfile.TemporaryDirectory(dir=Path.home()) as directory:
            argv = ["run_generator_strict_ab.py", "--output-dir", directory,
                    "--base-url", "http://127.0.0.1:8000/v1", "--model", "mock"]
            with patch.object(sys, "argv", argv), \
                    patch.object(cli, "run_pair", side_effect=AssertionError("model called")) as pair, \
                    redirect_stderr(io.StringIO()) as stderr:
                with self.assertRaises(SystemExit) as stopped:
                    cli.main()
            self.assertEqual(stopped.exception.code, 2)
            pair.assert_not_called()
            self.assertIn("strict", stderr.getvalue().lower())
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_preflight_reports_zero_strict_marker_windows_without_model_calls(self):
        with tempfile.TemporaryDirectory(dir=Path.home()) as directory:
            argv = ["run_generator_strict_ab.py", "--output-dir", directory, "--preflight"]
            with patch.object(sys, "argv", argv), \
                    patch.object(cli, "run_pair", side_effect=AssertionError("model called")) as pair, \
                    redirect_stdout(io.StringIO()) as stdout:
                self.assertEqual(cli.main(), 0)
            pair.assert_not_called()
            report = json.loads(stdout.getvalue())
            self.assertEqual(report["strict_marker_window_count"], 0)
            self.assertEqual(report["model_requests"], 0)
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_explicit_descriptive_override_enters_pair_without_real_model(self):
        with tempfile.TemporaryDirectory(dir=Path.home()) as directory:
            argv = ["run_generator_strict_ab.py", "--output-dir", directory,
                    "--base-url", "http://127.0.0.1:8000/v1", "--model", "mock",
                    "--allow-descriptive-only"]
            mock_report = {"strict_marker_window_count": 0,
                           "comparison_scope": "descriptive_only_no_causal_strict_effect_estimate",
                           "false_abstention_examples": []}
            with patch.object(sys, "argv", argv), \
                    patch.object(cli, "run_pair", return_value=(mock_report, mock_report)) as pair, \
                    redirect_stdout(io.StringIO()) as stdout:
                self.assertEqual(cli.main(), 0)
            pair.assert_called_once()
            self.assertEqual(len(stdout.getvalue().splitlines()), 2)
            self.assertEqual(list(Path(directory).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
