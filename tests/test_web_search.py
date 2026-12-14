"""WebSearchClient: read-only gateway, bounded, http(s)-only, untrusted results."""
from __future__ import annotations

import json
import unittest

from rag_hermes.generator import GenerationError
from rag_hermes.web_search import SearchResult, WebSearchClient


def _reply(results):
    return json.dumps({"results": results}).encode()


class WebSearchClientTests(unittest.TestCase):
    def test_parses_results_and_sends_query(self) -> None:
        calls = []

        def transport(request, *, timeout):
            calls.append(request)
            return _reply([
                {"title": "T1", "url": "https://a.example/1", "snippet": "s1"},
                {"title": "T2", "url": "http://b.example/2", "snippet": "s2"},
            ])

        client = WebSearchClient(base_url="http://127.0.0.1:8900/search", transport=transport)
        results = client("quelle est la météo ?")
        self.assertEqual(results, (
            SearchResult("T1", "https://a.example/1", "s1"),
            SearchResult("T2", "http://b.example/2", "s2"),
        ))
        payload = json.loads(calls[0].data)
        self.assertEqual(payload["query"], "quelle est la météo ?")

    def test_truncates_to_max_results(self) -> None:
        many = [{"title": f"T{i}", "url": f"https://x/{i}", "snippet": "s"} for i in range(20)]
        client = WebSearchClient(base_url="http://127.0.0.1:8900/search", max_results=3,
                                 transport=lambda r, *, timeout: _reply(many))
        self.assertEqual(len(client("q")), 3)

    def test_non_http_url_is_rejected(self) -> None:
        client = WebSearchClient(base_url="http://127.0.0.1:8900/search",
                                 transport=lambda r, *, timeout: _reply(
                                     [{"title": "t", "url": "file:///etc/passwd", "snippet": "s"}]))
        with self.assertRaises(GenerationError):
            client("q")

    def test_missing_field_is_generation_error(self) -> None:
        client = WebSearchClient(base_url="http://127.0.0.1:8900/search",
                                 transport=lambda r, *, timeout: _reply(
                                     [{"title": "t", "url": "https://x"}]))
        with self.assertRaises(GenerationError):
            client("q")

    def test_malformed_response_is_generation_error(self) -> None:
        client = WebSearchClient(base_url="http://127.0.0.1:8900/search",
                                 transport=lambda r, *, timeout: b"{bad")
        with self.assertRaises(GenerationError):
            client("q")

    def test_transport_failure_is_generation_error(self) -> None:
        def transport(request, *, timeout):
            raise OSError("refused")

        client = WebSearchClient(base_url="http://127.0.0.1:8900/search", transport=transport)
        with self.assertRaises(GenerationError):
            client("q")

    def test_invalid_query_is_value_error(self) -> None:
        client = WebSearchClient(base_url="http://127.0.0.1:8900/search",
                                 transport=lambda r, *, timeout: _reply([]))
        for bad in ("", "   ", 5, "q" * 1001):
            with self.assertRaises(ValueError):
                client(bad)  # type: ignore[arg-type]

    def test_empty_results_list_is_allowed(self) -> None:
        client = WebSearchClient(base_url="http://127.0.0.1:8900/search",
                                 transport=lambda r, *, timeout: _reply([]))
        self.assertEqual(client("q"), ())


if __name__ == "__main__":
    unittest.main()
