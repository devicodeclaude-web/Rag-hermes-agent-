"""Opt-in read-only web-search gateway.

Anti-SSRF by contract: the query is sent to the ONE configured search endpoint
(validated like every other backend: HTTPS anywhere, HTTP only on loopback). The
gateway NEVER fetches the URLs it returns and never follows arbitrary/
result-controlled URLs server-side, so a malicious result cannot drive a
server-side request. Results are bounded and treated as UNTRUSTED downstream.

Expected search-endpoint response shape (adapt your provider to it):
    {"results": [{"title": "...", "url": "https://...", "snippet": "..."}, ...]}
"""
from __future__ import annotations

from dataclasses import dataclass
from http.client import HTTPException
import json
from urllib.request import Request

from .generator import (
    GenerationError, Transport, _MAX_RESPONSE_BYTES, _default_transport, validate_endpoint,
)

_MAX_RESULTS = 8
_MAX_TITLE_CHARS = 512
_MAX_SNIPPET_CHARS = 2000
_MAX_URL_CHARS = 2048


@dataclass(frozen=True)
class SearchResult:
    title: str
    url: str
    snippet: str


def _clean(value, limit: int) -> str:
    if type(value) is not str:
        raise GenerationError("web search result field is invalid")
    text = value.strip()
    if not text or len(text) > limit:
        raise GenerationError("web search result field is empty or too large")
    return text


class WebSearchClient:
    def __init__(self, *, base_url: str, api_key: str = "", timeout: float = 30.0,
                 max_results: int = _MAX_RESULTS,
                 transport: Transport = _default_transport) -> None:
        self._url = validate_endpoint(base_url, api_key)
        if type(max_results) is not int or not 1 <= max_results <= _MAX_RESULTS:
            raise ValueError("max_results out of range")
        self._api_key = api_key
        self._timeout = timeout
        self._max_results = max_results
        self._transport = transport

    def __call__(self, query: str) -> tuple[SearchResult, ...]:
        if type(query) is not str or not query.strip() or len(query) > 1000:
            raise ValueError("invalid web search query")
        payload = {"query": query.strip(), "max_results": self._max_results}
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        try:
            encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        except UnicodeEncodeError as exc:
            raise GenerationError("web search query is invalid") from exc
        request = Request(self._url, data=encoded, headers=headers, method="POST")
        try:
            raw = self._transport(request, timeout=self._timeout)
        except (OSError, HTTPException) as exc:
            close = getattr(exc, "close", None)
            if callable(close):
                close()
            raise GenerationError("web search backend is unavailable") from exc
        if type(raw) is not bytes or len(raw) > _MAX_RESPONSE_BYTES:
            raise GenerationError("web search response is too large or invalid")
        try:
            body = json.loads(raw.decode("utf-8"))
            raw_results = body["results"]
        except (KeyError, TypeError, ValueError, UnicodeDecodeError) as exc:
            raise GenerationError("web search response is malformed") from exc
        if type(raw_results) is not list:
            raise GenerationError("web search response is malformed")
        results = []
        for item in raw_results[: self._max_results]:
            if type(item) is not dict:
                raise GenerationError("web search result is invalid")
            url = _clean(item.get("url"), _MAX_URL_CHARS)
            # Defense in depth: only http(s) URLs are ever surfaced.
            if not url.lower().startswith(("http://", "https://")):
                raise GenerationError("web search result url scheme is not allowed")
            results.append(SearchResult(
                _clean(item.get("title"), _MAX_TITLE_CHARS),
                url,
                _clean(item.get("snippet"), _MAX_SNIPPET_CHARS),
            ))
        return tuple(results)
