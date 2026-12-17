"""CPU-only fixed-window pilot: never a G1 or retrieval benchmark."""
from __future__ import annotations

import json
import hashlib
import io
import os
import stat
import tempfile
from contextlib import redirect_stdout
from pathlib import Path
import unittest
from unittest.mock import patch

from rag_hermes.generator import (
    ABSTENTION_ANSWER, OpenAICompatibleGenerator, StructuredCitedGenerator,
)
from scripts import run_g1_structured_window_pilot as pilot
from scripts.run_g1_structured_window_pilot import (
    main, run_pilot, require_output_outside_repo, write_private_result,
)

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "data/fixtures/g1-structured-window-pilot.json"
CORPUS = ROOT / "data/generated/hermes_public_documents-human-154.jsonl"
# CI's default tempfile root is /tmp (world-writable), intentionally rejected
# by the pilot. Use the private Hermes scratch locally or the runner's home.
TEST_TMPDIR = Path(os.environ.get("TMPDIR", str(Path.home())))


class FixedWindowPilotTests(unittest.TestCase):
    def test_runs_fixed_public_windows_through_strict_citation_gate(self):
        fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
        expected = {case["pilot_id"]: case for case in fixture["cases"]}

        def generator(question, evidence):
            case = next(
                case for case in expected.values()
                if case["question"] == question
                and case["window_document_id"] == evidence[0].document_id
            )
            if case["expected"] == "abstained":
                return ABSTENTION_ANSWER
            return case["answer_anchor"] + " [S1]"

        records = run_pilot(FIXTURE, CORPUS, {"old": generator, "structured": generator})
        self.assertEqual(len(records), 8)
        for record in records:
            self.assertEqual(record["status"], expected[record["pilot_id"]]["expected"])
            if record["status"] == "answered":
                self.assertEqual(record["cited_document_ids"],
                                 [expected[record["pilot_id"]]["window_document_id"]])
            else:
                self.assertEqual(record["cited_document_ids"], [])

    def test_invalid_answer_is_backend_error_not_abstention(self):
        def ungrounded(question, evidence):
            return "Réponse sans citation"

        records = run_pilot(FIXTURE, CORPUS, {"old": ungrounded})
        self.assertEqual(len(records), 4)
        self.assertTrue(all(record["status"] == "backend_error" for record in records))
        self.assertTrue(all(record["failure_code"] == "zero_valid_citations" for record in records))
        self.assertTrue(all(record["answer"] is None for record in records))
        self.assertTrue(all(record["cited_document_ids"] == [] for record in records))

    def test_missing_citation_keeps_rejected_raw_model_text_for_private_review(self):
        raw_answer = "Réponse factuelle sans source reconnue"
        response = json.dumps({"choices": [{"message": {"content": raw_answer}}]}).encode()
        generator = pilot.make_pilot_generator(
            OpenAICompatibleGenerator, base_url="http://127.0.0.1:8000/v1",
            model="mock", transport=lambda request, *, timeout: response,
        )
        records = run_pilot(FIXTURE, CORPUS, {"legacy": generator})
        self.assertEqual(len(records), 4)
        self.assertTrue(all(r["status"] == "backend_error" for r in records))
        self.assertTrue(all(r["failure_code"] == "generator_missing_citations" for r in records))
        self.assertTrue(all(r["answer"] is None and r["cited_document_ids"] == []
                            for r in records))
        self.assertEqual([r["raw_model_output"] for r in records], [raw_answer] * 4)

    def test_transport_failure_does_not_reuse_previous_rejected_text(self):
        raw_answer = "Unique model output without citation"
        response = json.dumps({"choices": [{"message": {"content": raw_answer}}]}).encode()
        requests = 0

        def transport(request, *, timeout):
            nonlocal requests
            requests += 1
            if requests == 2:
                raise OSError("private transport detail")
            return response

        generator = pilot.make_pilot_generator(
            OpenAICompatibleGenerator, base_url="http://127.0.0.1:8000/v1",
            model="mock", transport=transport,
        )
        records = run_pilot(FIXTURE, CORPUS, {"legacy": generator})
        self.assertEqual([r["raw_model_output"] for r in records],
                         [raw_answer, None, raw_answer, raw_answer])
        self.assertEqual(records[1]["failure_code"], "generator_unavailable")

    def test_structured_rejection_keeps_exact_json_model_content(self):
        raw_answer = '{"abstain":false,"claims":[{"text":"Un fait","source_ids":["S9"]}]}'
        response = json.dumps({"choices": [{"finish_reason": "stop", "message": {"content": raw_answer}}]}).encode()
        generator = pilot.make_pilot_generator(
            StructuredCitedGenerator, base_url="http://127.0.0.1:8000/v1",
            model="mock", transport=lambda request, *, timeout: response,
        )
        causes = []
        classify = pilot._failure_code

        def observe_failure(exc, candidates):
            causes.append(str(exc))
            return classify(exc, candidates)

        with patch.object(pilot, "_failure_code", side_effect=observe_failure):
            records = run_pilot(FIXTURE, CORPUS, {"structured": generator})
        self.assertEqual(causes, ["structured claim cites a source outside the window"] * 4)
        self.assertTrue(all(r["status"] == "backend_error" and r["answer"] is None
                            for r in records))
        self.assertEqual([r["raw_model_output"] for r in records], [raw_answer] * 4)

    def test_cli_writes_rejected_raw_text_only_to_private_file(self):
        raw_answer = "SECRET model output without citation"
        response = json.dumps({"choices": [{"message": {"content": raw_answer}}]}).encode()
        original_factory = pilot.make_pilot_generator

        def fake_factory(generator_type, **kwargs):
            return original_factory(
                generator_type, **kwargs,
                transport=lambda request, *, timeout: response,
            )

        with tempfile.TemporaryDirectory(dir=TEST_TMPDIR) as tmp:
            output = Path(tmp) / "pilot-result.json"
            stdout = io.StringIO()
            with patch.object(pilot, "make_pilot_generator", side_effect=fake_factory), \
                    redirect_stdout(stdout):
                main(["--base-url", "http://127.0.0.1:8000/v1",
                      "--model", "mock", "--output", str(output)])
            result = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(len(result["records"]), 8)
            self.assertTrue(all(r["raw_model_output"] == raw_answer
                                for r in result["records"]))
            self.assertTrue(all(r["answer"] is None and r["status"] == "backend_error"
                                for r in result["records"]))
            self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)
            self.assertNotIn(raw_answer, stdout.getvalue())

    def test_refuses_raw_answer_output_inside_repository(self):
        with self.assertRaisesRegex(ValueError, "outside repository"):
            require_output_outside_repo(ROOT / "data/review/private-pilot.json")
        with self.assertRaisesRegex(ValueError, "outside repository"):
            require_output_outside_repo(ROOT / "some" / ".." / "pilot.json")
        self.assertEqual(
            require_output_outside_repo(Path("/root/.hermes/cache/scratch/pilot.json")),
            Path("/root/.hermes/cache/scratch/pilot.json"),
        )

    def test_creates_private_file_atomically_and_never_chmods_after_creation(self):
        with tempfile.TemporaryDirectory(dir=TEST_TMPDIR) as tmp:
            path = Path(tmp) / "answers.json"
            previous = os.umask(0)
            try:
                with patch("os.chmod", side_effect=AssertionError("late chmod")):
                    write_private_result(path, b"{}")
            finally:
                os.umask(previous)
            self.assertEqual(path.read_bytes(), b"{}")
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            with self.assertRaises(FileExistsError):
                write_private_result(path, b"changed")
            self.assertEqual(path.read_bytes(), b"{}")

    def test_private_output_rejects_public_parent_and_repo_symlink(self):
        with tempfile.TemporaryDirectory(dir=TEST_TMPDIR) as tmp:
            parent = Path(tmp)
            os.chmod(parent, 0o755)
            with self.assertRaisesRegex(ValueError, "private directory"):
                write_private_result(parent / "answers.json", b"{}")
            os.chmod(parent, 0o700)
            (parent / "repo-link").symlink_to(ROOT, target_is_directory=True)
            with self.assertRaises(ValueError):
                write_private_result(parent / "repo-link" / "answers.json", b"{}")
            self.assertFalse((ROOT / "answers.json").exists())

    def test_refuses_private_output_below_other_writable_ancestor(self):
        with tempfile.TemporaryDirectory(dir=TEST_TMPDIR) as tmp:
            outer = Path(tmp)
            inner = outer / "private"
            inner.mkdir(mode=0o700)
            os.chmod(outer, 0o777)
            try:
                with self.assertRaisesRegex(ValueError, "unsafe parent ancestry"):
                    write_private_result(inner / "answers.json", b"{}")
                self.assertFalse((inner / "answers.json").exists())
            finally:
                os.chmod(outer, 0o700)

    def test_cli_rejects_non_private_output_before_model_requests(self):
        with tempfile.TemporaryDirectory(dir=TEST_TMPDIR) as tmp:
            parent = Path(tmp)
            os.chmod(parent, 0o755)
            with patch("scripts.run_g1_structured_window_pilot.run_pilot") as run:
                with self.assertRaisesRegex(ValueError, "private directory"):
                    main(["--base-url", "http://127.0.0.1:8000/v1",
                          "--model", "mock", "--output", str(parent / "out.json")])
                run.assert_not_called()
            os.chmod(parent, 0o700)
            (parent / "out.json").write_bytes(b"old")
            with patch("scripts.run_g1_structured_window_pilot.run_pilot") as run:
                with self.assertRaises(FileExistsError):
                    main(["--base-url", "http://127.0.0.1:8000/v1",
                          "--model", "mock", "--output", str(parent / "out.json")])
                run.assert_not_called()

    def test_result_digest_binds_fixture_bytes_used_before_model_calls(self):
        with tempfile.TemporaryDirectory(dir=TEST_TMPDIR) as tmp:
            source = FIXTURE.read_bytes()
            fixture = Path(tmp) / "fixture.json"
            fixture.write_bytes(source)
            output = Path(tmp) / "pilot-result.json"
            captured = []

            def mutate_after_read(*args, **kwargs):
                captured.append(kwargs.get("fixture_bytes"))
                fixture.write_bytes(b"{}")
                return []

            with patch("scripts.run_g1_structured_window_pilot.DEFAULT_FIXTURE", fixture), \
                    patch("scripts.run_g1_structured_window_pilot.run_pilot",
                          side_effect=mutate_after_read):
                main(["--base-url", "http://127.0.0.1:8000/v1",
                      "--model", "mock", "--output", str(output)])
            result = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(captured, [source])
            self.assertEqual(result["fixture_sha256"], hashlib.sha256(source).hexdigest())

    def test_rejects_corpus_drift_before_model_call(self):
        called = []

        def generator(question, evidence):
            called.append(True)
            return ABSTENTION_ANSWER

        with self.assertRaisesRegex(ValueError, "corpus"):
            run_pilot(FIXTURE, Path(__file__), {"old": generator})
        self.assertEqual(called, [])


if __name__ == "__main__":
    unittest.main()
