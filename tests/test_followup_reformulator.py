"""CPU-only checks for the follow-up reformulator client; no GPU contacted."""
from __future__ import annotations

import json
import unittest

from rag_hermes.followup_reformulator import FollowupReformulator
from rag_hermes.generator import GenerationError


def _reply(content):
    return json.dumps({"choices": [{"message": {"content": content}}]}).encode()


class FollowupReformulatorTests(unittest.TestCase):
    def test_rewrites_follow_up_into_standalone_question(self) -> None:
        calls = []

        def transport(request, *, timeout):
            calls.append((request, timeout))
            return _reply("Comment installer Hermes avec pipx ?")

        reformulator = FollowupReformulator(
            base_url="http://127.0.0.1:8000/v1", model="local-reform",
            transport=transport)
        out = reformulator(("Comment installer Hermes ?",), "Et avec pipx ?")
        self.assertEqual(out, "Comment installer Hermes avec pipx ?")
        self.assertEqual(len(calls), 1)
        payload = json.loads(calls[0][0].data)
        self.assertEqual(payload["model"], "local-reform")
        self.assertEqual(payload["temperature"], 0)
        self.assertEqual(len(payload["messages"]), 2)
        # The prior turn is given as context for reference resolution only.
        self.assertIn("Comment installer Hermes ?", payload["messages"][1]["content"])
        self.assertIn("Et avec pipx ?", payload["messages"][1]["content"])

    def test_strips_whitespace_from_model_output(self) -> None:
        reformulator = FollowupReformulator(
            base_url="http://127.0.0.1:8000/v1", model="m",
            transport=lambda r, *, timeout: _reply("  Question nette ?  \n"))
        self.assertEqual(reformulator((), "suite"), "Question nette ?")

    def test_empty_model_output_is_generation_error(self) -> None:
        reformulator = FollowupReformulator(
            base_url="http://127.0.0.1:8000/v1", model="m",
            transport=lambda r, *, timeout: _reply("   "))
        with self.assertRaises(GenerationError):
            reformulator((), "suite")

    def test_oversized_model_output_is_generation_error(self) -> None:
        reformulator = FollowupReformulator(
            base_url="http://127.0.0.1:8000/v1", model="m",
            transport=lambda r, *, timeout: _reply("x" * 600))
        with self.assertRaises(GenerationError):
            reformulator((), "suite")

    def test_malformed_response_is_generation_error(self) -> None:
        reformulator = FollowupReformulator(
            base_url="http://127.0.0.1:8000/v1", model="m",
            transport=lambda r, *, timeout: b"{not json")
        with self.assertRaises(GenerationError):
            reformulator((), "suite")

    def test_transport_failure_is_generation_error(self) -> None:
        def transport(request, *, timeout):
            raise OSError("connection refused")

        reformulator = FollowupReformulator(
            base_url="http://127.0.0.1:8000/v1", model="m", transport=transport)
        with self.assertRaises(GenerationError):
            reformulator((), "suite")

    def test_invalid_follow_up_is_value_error(self) -> None:
        reformulator = FollowupReformulator(
            base_url="http://127.0.0.1:8000/v1", model="m",
            transport=lambda r, *, timeout: _reply("q"))
        for bad in ("", "   ", 123, "x" * 4001):
            with self.assertRaises(ValueError):
                reformulator((), bad)  # type: ignore[arg-type]

    def test_non_string_prior_questions_rejected(self) -> None:
        reformulator = FollowupReformulator(
            base_url="http://127.0.0.1:8000/v1", model="m",
            transport=lambda r, *, timeout: _reply("q"))
        with self.assertRaises(ValueError):
            reformulator((1, 2), "suite")  # type: ignore[arg-type]

    def test_requires_model(self) -> None:
        with self.assertRaises(ValueError):
            FollowupReformulator(
                base_url="http://127.0.0.1:8000/v1", model="  ",
                transport=lambda r, *, timeout: _reply("q"))


if __name__ == "__main__":
    unittest.main()
