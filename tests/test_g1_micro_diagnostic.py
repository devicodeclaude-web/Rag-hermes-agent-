"""CPU-only safety tests for the exploratory eight-case G1 diagnostic."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from scripts.run_g1_micro_diagnostic import (
    IDS, select_cases, run_micro, classify_transport, private_write,
    InstrumentedGenerator, preflight_inputs, run_micro_to_private,
)
from urllib.error import HTTPError
import io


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
        self.assertEqual(result["public"]["counts"], {"abstained": 8})
        self.assertNotIn("SECRET", json.dumps(result["public"]))
        self.assertIn("SECRET ANSWER", json.dumps(result["private"]))
        with self.assertRaises(ValueError):
            run_micro(self.cases, lambda c, g: {"terminal_statuses": [
                {"case_id": IDS[0], "status": "answered"}] * 8},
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
            for _ in range(9):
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
        self.assertEqual(len(state["cases"]), 8)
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
            generator(cases[0]["question"], ())
            return {"terminal_statuses": [
                {"case_id": case["case_id"], "status": "backend_error"} for case in cases],
                "answer_records": [{"question": "SECRET QUESTION", "answer": "SECRET ANSWER"}]}
        with TemporaryDirectory(dir=Path.home()) as private:
            path = Path(private) / "diagnostic.json"
            public = run_micro_to_private(self.cases, execute, lambda q, e: "SECRET ANSWER",
                                          path, 1200, metadata={"dataset_sha256": "a" * 64})
            self.assertNotIn("SECRET", json.dumps(public))
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            saved = json.loads(path.read_text())
            self.assertTrue(saved["complete"])
            self.assertIn("SECRET ANSWER", json.dumps(saved))
            with self.assertRaises(FileExistsError):
                run_micro_to_private(self.cases, execute, lambda q, e: "x", path, 1200)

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
