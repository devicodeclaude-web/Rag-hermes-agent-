"""Web-search tool end to end: opt-in, read-only, untrusted results, sources shown."""
from __future__ import annotations

import unittest

from rag_hermes.http_api import make_app
from rag_hermes.service import RagService
from rag_hermes.web_search import SearchResult
from test_http_api import SHARED_AUTHENTICATOR, request

_RESULTS = (
    SearchResult("Titre 1", "https://a.example/1", "extrait un"),
    SearchResult("Titre 2", "https://b.example/2", "extrait deux"),
)


def _app(search=lambda q: _RESULTS, answerer=lambda q, r: "synthèse [W1]"):
    return make_app(RagService(), authenticator=SHARED_AUTHENTICATOR,
                    web_search=search, web_answerer=answerer)


def _ask(app, body):
    return request(app, "POST", "/api/conversations", body)


class WebSearchToolTests(unittest.TestCase):
    def test_websearch_synthesizes_and_exposes_sources(self) -> None:
        seen = {}
        app = _app(answerer=lambda q, r: seen.update(q=q, n=len(r)) or "synthèse [W1][W2]")
        status, _, body = _ask(app, {"mode": "websearch", "question": "météo demain ?"})
        self.assertEqual(status, "200 OK")
        self.assertEqual(body["resolved_mode"], "websearch")
        self.assertFalse(body["response"]["abstained"])
        self.assertEqual(body["response"]["answer"], "synthèse [W1][W2]")
        self.assertEqual(body["response"]["citations"], [])
        self.assertEqual(body["web_sources"], [
            {"title": "Titre 1", "url": "https://a.example/1"},
            {"title": "Titre 2", "url": "https://b.example/2"},
        ])
        self.assertEqual(seen, {"q": "météo demain ?", "n": 2})

    def test_no_results_is_abstention_not_free_chat(self) -> None:
        called = []
        app = _app(search=lambda q: (), answerer=lambda q, r: called.append(1) or "ne doit pas servir")
        status, _, body = _ask(app, {"mode": "websearch", "question": "introuvable"})
        self.assertEqual(status, "200 OK")
        self.assertEqual(body["resolved_mode"], "websearch")
        self.assertTrue(body["response"]["abstained"])
        self.assertEqual(body["web_sources"], [])
        self.assertEqual(called, [])  # the synthesizer is never called

    def test_forged_documentary_citation_is_blocked(self) -> None:
        app = _app(answerer=lambda q, r: "D'après [S1] ...")
        status, _, body = _ask(app, {"mode": "websearch", "question": "q"})
        self.assertEqual(status, "502 Bad Gateway")
        self.assertEqual(body, {"error": "generation_failed"})

    def test_search_backend_failure_is_backend_error(self) -> None:
        def boom(q):
            raise RuntimeError("provider down")

        app = _app(search=boom)
        status, _, body = _ask(app, {"mode": "websearch", "question": "q"})
        self.assertEqual(status, "502 Bad Gateway")
        self.assertEqual(body, {"error": "generation_failed"})

    def test_tool_disabled_without_configuration(self) -> None:
        app = make_app(RagService(), authenticator=SHARED_AUTHENTICATOR)
        status, _, body = _ask(app, {"mode": "websearch", "question": "q"})
        self.assertEqual(status, "400 Bad Request")
        self.assertEqual(body, {"error": "invalid_request"})

    def test_other_modes_report_no_web_sources(self) -> None:
        app = _app()
        status, _, body = _ask(app, {"mode": "documents", "question": "q"})
        self.assertEqual(status, "200 OK")
        self.assertIsNone(body["web_sources"])


if __name__ == "__main__":
    unittest.main()
