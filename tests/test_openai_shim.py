"""OpenAI-compatible shim: ACL-bound, stateless, no streaming, dedicated citations."""
from __future__ import annotations

import unittest

from rag_hermes.answering import AnswerResponse
from rag_hermes.http_api import make_app
from rag_hermes.service import RagService
from test_http_api import (
    ALPHA_ALICE_TOKEN, BETA_CAROL_TOKEN, SHARED_AUTHENTICATOR, _document, request,
)


def _chat(app, body, token=ALPHA_ALICE_TOKEN):
    return request(app, "POST", "/v1/chat/completions", body, token=token)


class OpenAiShimTests(unittest.TestCase):
    def setUp(self) -> None:
        self.app = make_app(RagService(), authenticator=SHARED_AUTHENTICATOR)
        status, _, _ = request(
            self.app, "POST", "/api/documents",
            {"document": _document(document_id="private-install",
                                   content="Installation Hermes avec pipx install hermes-agent.")},
            token=ALPHA_ALICE_TOKEN)
        self.assertEqual(status, "201 Created")

    def test_documents_mode_returns_openai_completion_with_citations(self) -> None:
        status, _, body = _chat(self.app, {
            "model": "rag-documents",
            "messages": [{"role": "user", "content": "Installation Hermes ?"}]})
        self.assertEqual(status, "200 OK")
        self.assertEqual(body["object"], "chat.completion")
        self.assertEqual(body["model"], "rag-documents")
        self.assertEqual(body["choices"][0]["message"]["role"], "assistant")
        self.assertTrue(body["choices"][0]["message"]["content"])
        self.assertEqual(body["choices"][0]["finish_reason"], "stop")
        self.assertEqual(body["rag"]["resolved_mode"], "documents")
        self.assertFalse(body["rag"]["abstained"])
        self.assertEqual(body["rag"]["citations"][0]["document_id"], "private-install")

    def test_identity_comes_from_token_not_body_acl_enforced(self) -> None:
        # Carol (tenant beta) must not see Alice's (tenant alpha) document, even
        # though the body carries no identity. Proves ACL is from the token.
        status, _, body = _chat(self.app, {
            "model": "rag-documents",
            "messages": [{"role": "user", "content": "Installation Hermes ?"}]},
            token=BETA_CAROL_TOKEN)
        self.assertEqual(status, "200 OK")
        self.assertEqual(body["rag"]["resolved_mode"], "documents")
        self.assertTrue(body["rag"]["abstained"])
        self.assertEqual(body["rag"]["citations"], [])

    def test_only_last_user_message_is_the_question(self) -> None:
        seen = []

        class CaptureService:
            def answer(self, question, *, context):
                seen.append(question)
                return AnswerResponse("ok", False, ())

        app = make_app(CaptureService(), authenticator=SHARED_AUTHENTICATOR)  # type: ignore[arg-type]
        status, _, _ = _chat(app, {"messages": [
            {"role": "system", "content": "tu es un assistant"},
            {"role": "user", "content": "PREMIERE question oubliée"},
            {"role": "assistant", "content": "réponse précédente"},
            {"role": "user", "content": "DERNIERE question réelle"},
        ]})
        self.assertEqual(status, "200 OK")
        # No concatenation: only the last user message reaches retrieval.
        self.assertEqual(seen, ["DERNIERE question réelle"])

    def test_stream_true_is_rejected(self) -> None:
        status, _, body = _chat(self.app, {
            "stream": True,
            "messages": [{"role": "user", "content": "Bonjour"}]})
        self.assertEqual(status, "400 Bad Request")
        self.assertEqual(body["error"]["type"], "invalid_request_error")

    def test_missing_user_message_is_rejected(self) -> None:
        status, _, body = _chat(self.app, {
            "messages": [{"role": "system", "content": "x"}]})
        self.assertEqual(status, "400 Bad Request")
        self.assertIn("error", body)

    def test_empty_messages_is_rejected(self) -> None:
        status, _, body = _chat(self.app, {"messages": []})
        self.assertEqual(status, "400 Bad Request")

    def test_unknown_model_defaults_to_documents(self) -> None:
        status, _, body = _chat(self.app, {
            "model": "some-ui-default",
            "messages": [{"role": "user", "content": "Installation Hermes ?"}]})
        self.assertEqual(status, "200 OK")
        self.assertEqual(body["rag"]["resolved_mode"], "documents")

    def test_general_model_requires_configured_backend(self) -> None:
        # No general backend on this app: general mode is an invalid request.
        status, _, body = _chat(self.app, {
            "model": "rag-general",
            "messages": [{"role": "user", "content": "Bonjour"}]})
        self.assertEqual(status, "400 Bad Request")
        self.assertEqual(body["error"]["type"], "invalid_request_error")

    def test_general_model_with_backend_returns_free_chat_without_citations(self) -> None:
        app = make_app(RagService(), authenticator=SHARED_AUTHENTICATOR,
                       general_generator=lambda q: "Réponse libre.")
        status, _, body = _chat(app, {
            "model": "rag-general",
            "messages": [{"role": "user", "content": "Bonjour"}]})
        self.assertEqual(status, "200 OK")
        self.assertEqual(body["rag"]["resolved_mode"], "general")
        self.assertEqual(body["choices"][0]["message"]["content"], "Réponse libre.")
        self.assertEqual(body["rag"]["citations"], [])

    def test_auto_model_is_documents_first_and_never_silently_degrades(self) -> None:
        # Auto via the shim offers no general-fallback channel: an unknown
        # question stays a documentary abstention even with a general backend.
        app = make_app(RagService(), authenticator=SHARED_AUTHENTICATOR,
                       general_generator=lambda q: "libre")
        status, _, _ = request(app, "POST", "/api/documents",
            {"document": _document(document_id="d", content="contenu alpha")},
            token=ALPHA_ALICE_TOKEN)
        self.assertEqual(status, "201 Created")
        status, _, body = _chat(app, {
            "model": "rag-auto",
            "messages": [{"role": "user", "content": "zzz question totalement hors sujet zzz"}]})
        self.assertEqual(status, "200 OK")
        self.assertEqual(body["rag"]["resolved_mode"], "documents")
        self.assertTrue(body["rag"]["abstained"])

    def test_forged_citation_from_general_is_blocked(self) -> None:
        app = make_app(RagService(), authenticator=SHARED_AUTHENTICATOR,
                       general_generator=lambda q: "Fausse source [S1].")
        status, _, body = _chat(app, {
            "model": "rag-general",
            "messages": [{"role": "user", "content": "Bonjour"}]})
        self.assertEqual(status, "502 Bad Gateway")
        self.assertEqual(body["error"]["type"], "api_error")

    def test_stateless_does_not_exhaust_session_budget(self) -> None:
        # Far more one-shot calls than max_sessions_per_owner: all must succeed,
        # proving the shim stores no session.
        for i in range(20):
            status, _, body = _chat(self.app, {
                "model": "rag-documents",
                "messages": [{"role": "user", "content": f"Installation Hermes ? {i}"}]})
            self.assertEqual(status, "200 OK", f"call {i}")


if __name__ == "__main__":
    unittest.main()
