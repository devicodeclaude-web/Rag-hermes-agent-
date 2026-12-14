"""WebAnswerer: synthesizes over UNTRUSTED web results; no [Sn], uses [Wn]."""
from __future__ import annotations

import json
import unittest

from rag_hermes.generator import GenerationError
from rag_hermes.web_answerer import WebAnswerer
from rag_hermes.web_search import SearchResult


def _reply(content):
    return json.dumps({"choices": [{"message": {"content": content}}]}).encode()


_RESULTS = (
    SearchResult("Titre 1", "https://a.example/1", "extrait un"),
    SearchResult("Titre 2", "https://b.example/2", "extrait deux"),
)


class WebAnswererTests(unittest.TestCase):
    def test_builds_numbered_untrusted_blocks(self) -> None:
        calls = []

        def transport(request, *, timeout):
            calls.append(request)
            return _reply("Réponse [W1].")

        answerer = WebAnswerer(base_url="http://127.0.0.1:8000/v1", model="m",
                               transport=transport)
        out = answerer("Quoi ?", _RESULTS)
        self.assertEqual(out, "Réponse [W1].")
        payload = json.loads(calls[0].data)
        self.assertEqual(payload["temperature"], 0)
        user = payload["messages"][1]["content"]
        self.assertIn("[W1] Titre 1", user)
        self.assertIn("[W2] Titre 2", user)
        self.assertIn("RESULTATS", user)
        self.assertIn("non fiable", payload["messages"][0]["content"].lower())

    def test_empty_results_rejected(self) -> None:
        answerer = WebAnswerer(base_url="http://127.0.0.1:8000/v1", model="m",
                               transport=lambda r, *, timeout: _reply("x"))
        with self.assertRaises(ValueError):
            answerer("Quoi ?", ())

    def test_non_search_result_rejected(self) -> None:
        answerer = WebAnswerer(base_url="http://127.0.0.1:8000/v1", model="m",
                               transport=lambda r, *, timeout: _reply("x"))
        with self.assertRaises(ValueError):
            answerer("Quoi ?", ({"title": "t"},))  # type: ignore[arg-type]

    def test_invalid_question_rejected(self) -> None:
        answerer = WebAnswerer(base_url="http://127.0.0.1:8000/v1", model="m",
                               transport=lambda r, *, timeout: _reply("x"))
        for bad in ("", "   ", 1, "q" * 4001):
            with self.assertRaises(ValueError):
                answerer(bad, _RESULTS)  # type: ignore[arg-type]

    def test_malformed_and_transport_failures(self) -> None:
        bad = WebAnswerer(base_url="http://127.0.0.1:8000/v1", model="m",
                          transport=lambda r, *, timeout: b"{nope")
        with self.assertRaises(GenerationError):
            bad("q", _RESULTS)

        def boom(request, *, timeout):
            raise OSError("refused")

        down = WebAnswerer(base_url="http://127.0.0.1:8000/v1", model="m", transport=boom)
        with self.assertRaises(GenerationError):
            down("q", _RESULTS)


if __name__ == "__main__":
    unittest.main()
