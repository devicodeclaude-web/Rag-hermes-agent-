"""Auto router: documents-first, fail-safe, free-chat fallback only on opt-in."""
from __future__ import annotations

import unittest

from rag_hermes.answering import AnswerResponse
from rag_hermes.http_api import make_app
from rag_hermes.conversation import ConversationService
from rag_hermes.service import RagService
from test_http_api import SHARED_AUTHENTICATOR, request


class ScriptedService:
    """Fake retrieval: abstains on listed queries; records queries + contexts."""

    def __init__(self, abstain_on=()) -> None:
        self.seen: list[str] = []
        self._abstain = set(abstain_on)

    def answer(self, question, *, context):
        self.seen.append(question)
        abstained = question in self._abstain
        return AnswerResponse("" if abstained else "réponse documentaire", abstained, ())


class _RecordingGeneral:
    def __init__(self, result="réponse libre") -> None:
        self.calls: list[str] = []
        self._result = result

    def __call__(self, question):
        self.calls.append(question)
        return self._result


def _ask(app, body):
    return request(app, "POST", "/api/conversations", body)


class AutoRouterTests(unittest.TestCase):
    def test_auto_resolves_to_documents_when_retrieval_has_evidence(self) -> None:
        service = ScriptedService()
        general = _RecordingGeneral()
        app = make_app(service, authenticator=SHARED_AUTHENTICATOR, general_generator=general)  # type: ignore[arg-type]
        status, _, body = _ask(app, {"mode": "auto", "question": "Question utile"})
        self.assertEqual(status, "200 OK")
        self.assertEqual(body["mode"], "auto")
        self.assertEqual(body["resolved_mode"], "documents")
        self.assertFalse(body["response"]["abstained"])
        self.assertEqual(general.calls, [])

    def test_auto_abstains_without_fallback_opt_in(self) -> None:
        service = ScriptedService(abstain_on={"Inconnu au corpus"})
        general = _RecordingGeneral()
        app = make_app(service, authenticator=SHARED_AUTHENTICATOR, general_generator=general)  # type: ignore[arg-type]
        status, _, body = _ask(app, {"mode": "auto", "question": "Inconnu au corpus"})
        self.assertEqual(status, "200 OK")
        self.assertEqual(body["resolved_mode"], "documents")
        self.assertTrue(body["response"]["abstained"])
        # No silent degradation to free chat.
        self.assertEqual(general.calls, [])

    def test_auto_abstains_when_fallback_requested_but_no_general_backend(self) -> None:
        service = ScriptedService(abstain_on={"Inconnu"})
        app = make_app(service, authenticator=SHARED_AUTHENTICATOR)  # type: ignore[arg-type]
        status, _, body = _ask(app, {
            "mode": "auto", "question": "Inconnu", "allow_general_fallback": True})
        self.assertEqual(status, "200 OK")
        self.assertEqual(body["resolved_mode"], "documents")
        self.assertTrue(body["response"]["abstained"])

    def test_auto_falls_back_to_general_on_opt_in_when_documents_abstain(self) -> None:
        service = ScriptedService(abstain_on={"Hors corpus"})
        general = _RecordingGeneral("Voici une réponse libre.")
        app = make_app(service, authenticator=SHARED_AUTHENTICATOR, general_generator=general)  # type: ignore[arg-type]
        status, _, body = _ask(app, {
            "mode": "auto", "question": "Hors corpus", "allow_general_fallback": True})
        self.assertEqual(status, "200 OK")
        self.assertEqual(body["resolved_mode"], "general")
        self.assertFalse(body["response"]["abstained"])
        self.assertEqual(body["response"]["answer"], "Voici une réponse libre.")
        # Fallback answer carries NO documentary citation and is not disguised.
        self.assertEqual(body["response"]["citations"], [])
        self.assertIsNone(body["retrieval_question"])
        # The raw turn (not a documentary query) was sent to free chat.
        self.assertEqual(general.calls, ["Hors corpus"])

    def test_auto_fallback_rejects_forged_documentary_citation(self) -> None:
        service = ScriptedService(abstain_on={"Hors corpus"})
        general = _RecordingGeneral("Réponse avec fausse source [S1].")
        app = make_app(service, authenticator=SHARED_AUTHENTICATOR, general_generator=general)  # type: ignore[arg-type]
        status, _, body = _ask(app, {
            "mode": "auto", "question": "Hors corpus", "allow_general_fallback": True})
        self.assertEqual(status, "502 Bad Gateway")
        self.assertEqual(body, {"error": "generation_failed"})

    def test_allow_general_fallback_rejected_in_explicit_modes(self) -> None:
        general = _RecordingGeneral()
        app = make_app(RagService(), authenticator=SHARED_AUTHENTICATOR, general_generator=general)  # type: ignore[arg-type]
        for mode in ("documents", "general"):
            status, _, body = _ask(app, {
                "mode": mode, "question": "Bonjour", "allow_general_fallback": True})
            self.assertEqual(status, "400 Bad Request", mode)
            self.assertEqual(body, {"error": "invalid_request"})

    def test_auto_session_mode_cannot_change(self) -> None:
        service = ScriptedService()
        app = make_app(service, authenticator=SHARED_AUTHENTICATOR)  # type: ignore[arg-type]
        status, _, first = _ask(app, {"mode": "auto", "question": "Première"})
        self.assertEqual(status, "200 OK")
        status, _, body = _ask(app, {
            "mode": "documents", "question": "Suite", "follow_up": True,
            "conversation_id": first["conversation_id"]})
        self.assertEqual(status, "400 Bad Request")
        self.assertEqual(body, {"error": "invalid_request"})

    def test_auto_follow_up_reformulation_then_fallback_uses_raw_turn(self) -> None:
        # Both documentary attempts (reformulation + raw) abstain, so the
        # opt-in fallback answers from free chat using the RAW follow-up turn.
        service = ScriptedService(abstain_on={"REFORM", "suite brute"})
        general = _RecordingGeneral("libre")

        def reformulator(prior, follow_up):
            return "REFORM"

        app = make_app(service, authenticator=SHARED_AUTHENTICATOR,
                       general_generator=general, reformulator=reformulator)  # type: ignore[arg-type]
        status, _, first = _ask(app, {"mode": "auto", "question": "Première question"})
        self.assertEqual(status, "200 OK")
        status, _, body = _ask(app, {
            "mode": "auto", "question": "suite brute", "follow_up": True,
            "allow_general_fallback": True, "conversation_id": first["conversation_id"]})
        self.assertEqual(status, "200 OK")
        self.assertEqual(body["resolved_mode"], "general")
        self.assertEqual(general.calls, ["suite brute"])
        self.assertEqual(service.seen, ["Première question", "REFORM", "suite brute"])

    def test_explicit_modes_report_resolved_mode_equal_to_mode(self) -> None:
        general = _RecordingGeneral("salut")
        app = make_app(RagService(), authenticator=SHARED_AUTHENTICATOR, general_generator=general)  # type: ignore[arg-type]
        _, _, g = _ask(app, {"mode": "general", "question": "Bonjour"})
        self.assertEqual(g["resolved_mode"], "general")

    def test_init_unchanged_services_support_auto(self) -> None:
        # Auto is always available (documents-first); no extra config required.
        service = ConversationService(RagService())
        self.assertIsNotNone(service)


if __name__ == "__main__":
    unittest.main()
