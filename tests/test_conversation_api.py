"""Prototype conversationnel documentaire : contrat HTTP et isolation."""
from __future__ import annotations

import unittest
from threading import Event, Thread
from unittest.mock import patch

from rag_hermes.acl import AuthorizationContext
from rag_hermes.auth import TokenAuthenticator
from rag_hermes.http_api import make_app
from rag_hermes.answering import AnswerResponse
from rag_hermes.conversation import ConversationCapacityError, ConversationNotFound, ConversationService
from rag_hermes.service import RagService
from test_http_api import (
    ALICE_CONTEXT, ALPHA_ALICE_TOKEN, ALPHA_BOB_TOKEN, BETA_CAROL_TOKEN,
    SHARED_AUTHENTICATOR, _document, request,
)


class ConversationApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.app = make_app(RagService(), authenticator=SHARED_AUTHENTICATOR)
        status, _, _ = request(
            self.app, "POST", "/api/documents",
            {"document": _document(document_id="private-install", content="Installation Hermes avec pipx install hermes-agent.")},
        )
        self.assertEqual(status, "201 Created")

    def test_new_document_conversation_returns_citation_and_id(self) -> None:
        status, _, body = request(
            self.app, "POST", "/api/conversations",
            {"mode": "documents", "question": "Installation Hermes ?"},
        )
        self.assertEqual(status, "200 OK")
        self.assertEqual(body["mode"], "documents")
        self.assertTrue(body["conversation_id"])
        self.assertEqual(body["turn_index"], 1)
        self.assertEqual(body["response"]["citations"][0]["document_id"], "private-install")
        self.assertFalse(body["response"]["abstained"])

    def test_group_downgrade_cannot_reuse_same_user_history(self) -> None:
        low_token = "tok-alpha-alice-low-0123456789"
        low = AuthorizationContext("alpha", "alice", (), 0)
        auth = TokenAuthenticator.from_principals({
            ALPHA_ALICE_TOKEN: ALICE_CONTEXT, low_token: low,
        })
        app = make_app(RagService(), authenticator=auth)
        status, _, first = request(app, "POST", "/api/conversations", {
            "mode": "documents", "question": "Mon dossier privé concerne Solaris."},
            token=ALPHA_ALICE_TOKEN)
        self.assertEqual(status, "200 OK")
        status, _, denied = request(app, "POST", "/api/conversations", {
            "mode": "documents", "question": "Et ensuite ?", "follow_up": True,
            "conversation_id": first["conversation_id"],
        }, token=low_token)
        self.assertEqual(status, "404 Not Found")
        self.assertEqual(denied, {"error": "not_found"})

    def test_follow_up_explicit_rewrite_preserves_citation(self) -> None:
        status, _, first = request(self.app, "POST", "/api/conversations", {
            "mode": "documents", "question": "Comment installer Hermes ?"})
        self.assertEqual(status, "200 OK")
        status, _, second = request(self.app, "POST", "/api/conversations", {
            "mode": "documents", "question": "Et ce logiciel ?",
            "standalone_question": "Comment installer Hermes avec pipx ?",
            "conversation_id": first["conversation_id"], "follow_up": True,
        })
        self.assertEqual(status, "200 OK")
        self.assertEqual(second["turn_index"], 2)
        self.assertEqual(second["conversation_id"], first["conversation_id"])
        self.assertEqual(second["response"]["citations"][0]["document_id"], "private-install")

    def test_unrelated_prior_question_cannot_turn_valid_answer_into_abstention(self) -> None:
        status, _, _ = request(self.app, "POST", "/api/documents", {
            "document": _document(document_id="unique", content="uniqueword",
                                  source_uri="local://unique")})
        self.assertEqual(status, "201 Created")
        status, _, first = request(self.app, "POST", "/api/conversations", {
            "mode": "documents", "question": "alpha beta gamma delta epsilon zeta"})
        self.assertEqual(status, "200 OK")
        status, _, second = request(self.app, "POST", "/api/conversations", {
            "mode": "documents", "question": "uniqueword", "follow_up": True,
            "conversation_id": first["conversation_id"],
        })
        self.assertEqual(status, "200 OK")
        self.assertFalse(second["response"]["abstained"])
        self.assertEqual(second["response"]["citations"][0]["document_id"], "unique")

    def test_follow_up_never_passes_prior_question_to_service(self) -> None:
        seen = []

        class CaptureService:
            def answer(self, question, *, context):
                seen.append(question)
                return AnswerResponse("ok", False, ())

        app = make_app(CaptureService(), authenticator=SHARED_AUTHENTICATOR)  # type: ignore[arg-type]
        _, _, first = request(app, "POST", "/api/conversations", {
            "mode": "documents", "question": "SECRET_PRIVATE_QUESTION"})
        _, _, _ = request(app, "POST", "/api/conversations", {
            "mode": "documents", "question": "Et ensuite ?", "follow_up": True,
            "standalone_question": "Comment poursuivre ?",
            "conversation_id": first["conversation_id"],
        })
        self.assertEqual(seen, ["SECRET_PRIVATE_QUESTION", "Comment poursuivre ?"])

    def test_other_users_and_tenants_cannot_use_conversation(self) -> None:
        status, _, first = request(self.app, "POST", "/api/conversations", {
            "mode": "documents", "question": "Installation Hermes ?"})
        self.assertEqual(status, "200 OK")
        for token in (ALPHA_BOB_TOKEN, BETA_CAROL_TOKEN):
            status, _, denied = request(self.app, "POST", "/api/conversations", {
                "mode": "documents", "question": "Et ensuite ?", "follow_up": True,
                "conversation_id": first["conversation_id"],
            }, token=token)
            self.assertEqual(status, "404 Not Found")
            self.assertEqual(denied, {"error": "not_found"})

    def test_owner_can_close_session_and_cannot_reuse_it(self) -> None:
        status, _, first = request(self.app, "POST", "/api/conversations", {
            "mode": "documents", "question": "Installation Hermes ?"})
        self.assertEqual(status, "200 OK")
        status, _, closed = request(self.app, "POST", "/api/conversations/close", {
            "conversation_id": first["conversation_id"],
        })
        self.assertEqual(status, "200 OK")
        self.assertEqual(closed, {"closed": True})
        status, _, body = request(self.app, "POST", "/api/conversations", {
            "mode": "documents", "question": "Et ensuite ?",
            "conversation_id": first["conversation_id"],
        })
        self.assertEqual(status, "404 Not Found")
        self.assertEqual(body, {"error": "not_found"})

    def test_close_releases_capacity_without_waiting_for_eviction(self) -> None:
        conversations = ConversationService(RagService(), max_sessions=1,
                                            max_sessions_per_owner=1)
        first = conversations.ask("first", context=ALICE_CONTEXT, mode="documents")
        with self.assertRaises(ConversationCapacityError):
            conversations.ask("full", context=ALICE_CONTEXT, mode="documents")
        conversations.close(first.conversation_id, context=ALICE_CONTEXT)
        second = conversations.ask("second", context=ALICE_CONTEXT, mode="documents")
        self.assertNotEqual(first.conversation_id, second.conversation_id)

    def test_foreign_principal_cannot_close_or_probe_session(self) -> None:
        status, _, first = request(self.app, "POST", "/api/conversations", {
            "mode": "documents", "question": "Installation Hermes ?"})
        self.assertEqual(status, "200 OK")
        for token in (ALPHA_BOB_TOKEN, BETA_CAROL_TOKEN):
            status, _, body = request(self.app, "POST", "/api/conversations/close", {
                "conversation_id": first["conversation_id"],
            }, token=token)
            self.assertEqual(status, "404 Not Found")
            self.assertEqual(body, {"error": "not_found"})
        status, _, body = request(self.app, "POST", "/api/conversations/close", {
            "conversation_id": first["conversation_id"],
        }, token=None)
        self.assertEqual(status, "401 Unauthorized")
        status, _, continued = request(self.app, "POST", "/api/conversations", {
            "mode": "documents", "question": "Encore ?",
            "conversation_id": first["conversation_id"],
        })
        self.assertEqual(status, "200 OK")
        self.assertEqual(continued["turn_index"], 2)

    def test_active_session_close_refused_without_losing_id(self) -> None:
        entered, release = Event(), Event()
        calls = []

        class PausingService:
            def answer(self, question, *, context):
                if question == "blocked":
                    entered.set()
                    if not release.wait(5):
                        raise RuntimeError("timeout waiting for test release")
                return AnswerResponse("ok", False, ())

        app = make_app(PausingService(), authenticator=SHARED_AUTHENTICATOR)  # type: ignore[arg-type]
        _, _, first = request(app, "POST", "/api/conversations", {
            "mode": "documents", "question": "first"})
        worker = Thread(target=lambda: calls.append(request(app, "POST", "/api/conversations", {
            "mode": "documents", "question": "blocked",
            "conversation_id": first["conversation_id"],
        })))
        worker.start()
        try:
            self.assertTrue(entered.wait(5))
            status, _, body = request(app, "POST", "/api/conversations/close", {
                "conversation_id": first["conversation_id"],
            })
            self.assertEqual(status, "409 Conflict")
            self.assertEqual(body, {"error": "conversation_busy"})
        finally:
            release.set()
            worker.join(timeout=5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(calls[0][0], "200 OK")
        status, _, _ = request(app, "POST", "/api/conversations/close", {
            "conversation_id": first["conversation_id"],
        })
        self.assertEqual(status, "200 OK")

    def test_fresh_sessions_are_not_evicted_to_fund_spam(self) -> None:
        # Après huit créations récentes, Alice reçoit 429 ; Bob reste admis.
        for index in range(8):
            status, _, _ = request(self.app, "POST", "/api/conversations", {
                "mode": "documents", "question": f"Question {index} ?"})
            self.assertEqual(status, "200 OK")
        status, _, body = request(self.app, "POST", "/api/conversations", {
            "mode": "documents", "question": "Question supplémentaire ?"})
        self.assertEqual(status, "429 Too Many Requests")
        self.assertEqual(body, {"error": "conversation_limit"})
        status, _, bob = request(self.app, "POST", "/api/conversations", {
            "mode": "documents", "question": "Bonjour Bob ?"}, token=ALPHA_BOB_TOKEN)
        self.assertEqual(status, "200 OK")
        self.assertEqual(bob["turn_index"], 1)

    def test_fresh_id_survives_new_sessions_after_ask_returns(self) -> None:
        status, _, first = request(self.app, "POST", "/api/conversations", {
            "mode": "documents", "question": "First ?"})
        self.assertEqual(status, "200 OK")
        for index in range(7):
            status, _, _ = request(self.app, "POST", "/api/conversations", {
                "mode": "documents", "question": f"Other {index} ?"})
            self.assertEqual(status, "200 OK")
        status, _, _ = request(self.app, "POST", "/api/conversations", {
            "mode": "documents", "question": "Ninth ?"})
        self.assertEqual(status, "429 Too Many Requests")
        status, _, reply = request(self.app, "POST", "/api/conversations", {
            "mode": "documents", "question": "Follow-up ?",
            "conversation_id": first["conversation_id"],
        })
        self.assertEqual(status, "200 OK")
        self.assertEqual(reply["turn_index"], 2)

    def test_idle_old_session_can_be_evicted_after_grace_period(self) -> None:
        now = [100.0]
        with patch("rag_hermes.conversation.monotonic", side_effect=lambda: now[0]):
            conversations = ConversationService(RagService(), max_sessions=1,
                                                max_sessions_per_owner=1)
            first = conversations.ask("first", context=ALICE_CONTEXT, mode="documents")
            with self.assertRaises(ConversationCapacityError):
                conversations.ask("too soon", context=ALICE_CONTEXT, mode="documents")
            now[0] += 61.0
            second = conversations.ask("later", context=ALICE_CONTEXT, mode="documents")
            self.assertNotEqual(first.conversation_id, second.conversation_id)
            with self.assertRaises(ConversationNotFound):
                conversations.ask("old", context=ALICE_CONTEXT, mode="documents",
                                  conversation_id=first.conversation_id)

    def test_in_flight_conversation_is_not_evicted_before_its_id_is_returned(self) -> None:
        entered, release = Event(), Event()
        calls = []

        class PausingService:
            def answer(self, question, *, context):
                if question == "blocked":
                    entered.set()
                    if not release.wait(5):
                        raise RuntimeError("timeout waiting for test release")
                return AnswerResponse("ok", False, ())

        app = make_app(PausingService(), authenticator=SHARED_AUTHENTICATOR)  # type: ignore[arg-type]
        worker = Thread(target=lambda: calls.append(request(app, "POST", "/api/conversations", {
            "mode": "documents", "question": "blocked",
        })))
        worker.start()
        try:
            self.assertTrue(entered.wait(5))
            for index in range(7):
                status, _, _ = request(app, "POST", "/api/conversations", {
                    "mode": "documents", "question": f"other-{index}",
                })
                self.assertEqual(status, "200 OK")
            status, _, _ = request(app, "POST", "/api/conversations", {
                "mode": "documents", "question": "ninth",
            })
            self.assertEqual(status, "429 Too Many Requests")
        finally:
            release.set()
            worker.join(timeout=5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], "200 OK")
        original_id = calls[0][2]["conversation_id"]
        status, _, next_turn = request(app, "POST", "/api/conversations", {
            "mode": "documents", "question": "next", "conversation_id": original_id,
        })
        self.assertEqual(status, "200 OK")
        self.assertEqual(next_turn["turn_index"], 2)

    def test_explicit_general_mode_uses_only_configured_chat_backend(self) -> None:
        calls = []
        def general(question):
            calls.append(question)
            return "Bonjour, sans source documentaire."
        app = make_app(RagService(), authenticator=SHARED_AUTHENTICATOR,
                       general_generator=general)
        status, _, first = request(app, "POST", "/api/conversations", {
            "mode": "general", "question": "Bonjour"})
        self.assertEqual(status, "200 OK")
        self.assertEqual(first["mode"], "general")
        self.assertEqual(first["response"], {
            "answer": "Bonjour, sans source documentaire.",
            "abstained": False, "citations": [],
        })
        self.assertEqual(calls, ["Bonjour"])

    def test_general_backend_failure_is_never_a_client_error_or_reflected(self) -> None:
        def general(_question):
            raise ValueError("PRIVATE_PROVIDER_DETAIL")
        app = make_app(RagService(), authenticator=SHARED_AUTHENTICATOR,
                       general_generator=general)
        status, _, body = request(app, "POST", "/api/conversations", {
            "mode": "general", "question": "Bonjour"})
        self.assertEqual(status, "502 Bad Gateway")
        self.assertEqual(body, {"error": "generation_failed"})
        self.assertNotIn("PRIVATE_PROVIDER_DETAIL", str(body))

    def test_general_mode_refuses_document_style_citations(self) -> None:
        app = make_app(RagService(), authenticator=SHARED_AUTHENTICATOR,
                       general_generator=lambda _question: "Factuel [S1]")
        status, _, body = request(app, "POST", "/api/conversations", {
            "mode": "general", "question": "Bonjour"})
        self.assertEqual(status, "502 Bad Gateway")
        self.assertEqual(body, {"error": "generation_failed"})
        self.assertNotIn("Factuel", str(body))

    def test_general_mode_cannot_read_documents_or_reuse_document_session(self) -> None:
        calls = []
        def general(question):
            calls.append(question)
            return "Réponse sans document"
        app = make_app(RagService(), authenticator=SHARED_AUTHENTICATOR,
                       general_generator=general)
        status, _, first = request(app, "POST", "/api/conversations", {
            "mode": "documents", "question": "Mon dossier privé concerne Solaris."})
        self.assertEqual(status, "200 OK")
        status, _, denied = request(app, "POST", "/api/conversations", {
            "mode": "general", "question": "Continue",
            "conversation_id": first["conversation_id"],
        })
        self.assertEqual(status, "400 Bad Request")
        self.assertEqual(denied, {"error": "invalid_request"})
        self.assertEqual(calls, [])
        status, _, continued = request(app, "POST", "/api/conversations", {
            "mode": "documents", "question": "Installation ?",
            "conversation_id": first["conversation_id"],
        })
        self.assertEqual(status, "200 OK")
        self.assertEqual(continued["turn_index"], 2)

    def test_general_mode_refuses_follow_up_flag(self) -> None:
        """Stateless general chat must not imply prior turns are read."""
        calls = []
        def general(question):
            calls.append(question)
            return "Bonjour"
        app = make_app(RagService(), authenticator=SHARED_AUTHENTICATOR,
                       general_generator=general)
        status, _, first = request(app, "POST", "/api/conversations", {
            "mode": "general", "question": "Bonjour"})
        self.assertEqual(status, "200 OK")
        status, _, denied = request(app, "POST", "/api/conversations", {
            "mode": "general", "question": "Et ensuite ?", "follow_up": True,
            "conversation_id": first["conversation_id"]})
        self.assertEqual(status, "400 Bad Request")
        self.assertEqual(denied, {"error": "invalid_request"})
        self.assertEqual(calls, ["Bonjour"])

    def test_general_mode_does_not_send_prior_turn_or_documents_to_chat(self) -> None:
        seen = []
        def general(question):
            seen.append(question)
            return "Réponse générale"
        service = RagService()
        app = make_app(service, authenticator=SHARED_AUTHENTICATOR,
                       general_generator=general)
        status, _, _ = request(app, "POST", "/api/documents", {
            "document": _document(document_id="private-install",
                content="PRIVATE_DOCUMENT_CONTENT")})
        self.assertEqual(status, "201 Created")
        status, _, first = request(app, "POST", "/api/conversations", {
            "mode": "general", "question": "PRIVATE_FIRST_QUESTION"})
        self.assertEqual(status, "200 OK")
        status, _, second = request(app, "POST", "/api/conversations", {
            "mode": "general", "question": "Bonjour", "follow_up": False,
            "conversation_id": first["conversation_id"],
        })
        self.assertEqual(status, "200 OK")
        self.assertEqual(second["turn_index"], 2)
        self.assertEqual(seen, ["PRIVATE_FIRST_QUESTION", "Bonjour"])
        self.assertEqual(second["response"]["citations"], [])
        status, _, foreign = request(app, "POST", "/api/conversations", {
            "mode": "general", "question": "Quel historique ?",
            "conversation_id": first["conversation_id"],
        }, token=ALPHA_BOB_TOKEN)
        self.assertEqual(status, "404 Not Found")
        self.assertEqual(foreign, {"error": "not_found"})
        self.assertEqual(seen, ["PRIVATE_FIRST_QUESTION", "Bonjour"])

    def test_general_chat_does_not_fall_back_to_documents(self) -> None:
        status, _, body = request(self.app, "POST", "/api/conversations", {
            "mode": "general", "question": "Bonjour"})
        self.assertEqual(status, "400 Bad Request")
        self.assertEqual(body, {"error": "invalid_request"})

    def test_missing_authentication_rejected_before_session_creation(self) -> None:
        status, _, body = request(self.app, "POST", "/api/conversations", {
            "mode": "documents", "question": "Installation Hermes ?"}, token=None)
        self.assertEqual(status, "401 Unauthorized")
        self.assertEqual(body, {"error": "unauthorized"})

    def test_local_ui_exposes_document_conversation_without_general_chat(self) -> None:
        status, _, html = request(self.app, "GET", "/")
        js_status, _, javascript = request(self.app, "GET", "/app.js")
        self.assertEqual(status, "200 OK")
        self.assertEqual(js_status, "200 OK")
        self.assertIn('<input id="token" type="password"', html)
        self.assertIn('id="conversation-form"', html)
        self.assertIn("/api/conversations", javascript)
        self.assertIn("conversation_id", javascript)
        self.assertIn("follow_up", javascript)
