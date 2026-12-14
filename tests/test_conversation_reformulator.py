"""Measured follow-up reformulation: never a silent documentary degradation."""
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
        self.contexts: list[object] = []
        self._abstain = set(abstain_on)

    def answer(self, question, *, context):
        self.seen.append(question)
        self.contexts.append(context)
        abstained = question in self._abstain
        return AnswerResponse("" if abstained else "réponse", abstained, ())


class _RecordingReformulator:
    def __init__(self, result) -> None:
        self.calls: list[tuple[tuple[str, ...], str]] = []
        self._result = result

    def __call__(self, prior, follow_up):
        self.calls.append((prior, follow_up))
        if isinstance(self._result, Exception):
            raise self._result
        return self._result


def _first_turn(app, question="Comment installer Hermes ?"):
    status, _, body = request(app, "POST", "/api/conversations",
                              {"mode": "documents", "question": question})
    assert status == "200 OK", status
    return body["conversation_id"]


class MeasuredReformulationTests(unittest.TestCase):
    def test_reformulation_used_when_it_retrieves(self) -> None:
        service = ScriptedService()
        reform = _RecordingReformulator("Comment installer Hermes avec pipx ?")
        app = make_app(service, authenticator=SHARED_AUTHENTICATOR, reformulator=reform)  # type: ignore[arg-type]
        cid = _first_turn(app)
        status, _, body = request(app, "POST", "/api/conversations", {
            "mode": "documents", "question": "Et avec pipx ?", "follow_up": True,
            "conversation_id": cid})
        self.assertEqual(status, "200 OK")
        self.assertFalse(body["response"]["abstained"])
        self.assertEqual(body["retrieval_question"], "Comment installer Hermes avec pipx ?")
        # Only the reformulation was searched on turn 2; the raw turn is not a
        # second retrieval because the reformulation did not abstain.
        self.assertEqual(service.seen,
                         ["Comment installer Hermes ?", "Comment installer Hermes avec pipx ?"])
        # The prior turn is handed to the reformulator, never concatenated into
        # the query itself.
        self.assertEqual(reform.calls, [(("Comment installer Hermes ?",), "Et avec pipx ?")])

    def test_false_abstention_falls_back_to_raw_turn(self) -> None:
        # The reformulation abstains but the raw follow-up retrieves: using the
        # reformulation would be a FALSE abstention, so the raw turn wins.
        service = ScriptedService(abstain_on={"MAUVAISE REFORMULATION"})
        reform = _RecordingReformulator("MAUVAISE REFORMULATION")
        app = make_app(service, authenticator=SHARED_AUTHENTICATOR, reformulator=reform)  # type: ignore[arg-type]
        cid = _first_turn(app)
        status, _, body = request(app, "POST", "/api/conversations", {
            "mode": "documents", "question": "question brute utile", "follow_up": True,
            "conversation_id": cid})
        self.assertEqual(status, "200 OK")
        self.assertFalse(body["response"]["abstained"])
        self.assertIsNone(body["retrieval_question"])
        self.assertEqual(service.seen[1:], ["MAUVAISE REFORMULATION", "question brute utile"])

    def test_both_abstain_keeps_reformulation_as_legitimate_abstention(self) -> None:
        service = ScriptedService(abstain_on={"REFORM", "question brute"})
        reform = _RecordingReformulator("REFORM")
        app = make_app(service, authenticator=SHARED_AUTHENTICATOR, reformulator=reform)  # type: ignore[arg-type]
        cid = _first_turn(app)
        status, _, body = request(app, "POST", "/api/conversations", {
            "mode": "documents", "question": "question brute", "follow_up": True,
            "conversation_id": cid})
        self.assertEqual(status, "200 OK")
        self.assertTrue(body["response"]["abstained"])
        self.assertEqual(body["retrieval_question"], "REFORM")
        self.assertEqual(service.seen[1:], ["REFORM", "question brute"])

    def test_reformulator_error_falls_back_to_raw_turn(self) -> None:
        service = ScriptedService()
        reform = _RecordingReformulator(RuntimeError("boom"))
        app = make_app(service, authenticator=SHARED_AUTHENTICATOR, reformulator=reform)  # type: ignore[arg-type]
        cid = _first_turn(app)
        status, _, body = request(app, "POST", "/api/conversations", {
            "mode": "documents", "question": "question brute", "follow_up": True,
            "conversation_id": cid})
        self.assertEqual(status, "200 OK")
        self.assertFalse(body["response"]["abstained"])
        self.assertIsNone(body["retrieval_question"])
        self.assertEqual(service.seen[1:], ["question brute"])

    def test_invalid_reformulation_output_falls_back_to_raw_turn(self) -> None:
        service = ScriptedService()
        reform = _RecordingReformulator("   ")
        app = make_app(service, authenticator=SHARED_AUTHENTICATOR, reformulator=reform)  # type: ignore[arg-type]
        cid = _first_turn(app)
        status, _, body = request(app, "POST", "/api/conversations", {
            "mode": "documents", "question": "question brute", "follow_up": True,
            "conversation_id": cid})
        self.assertEqual(status, "200 OK")
        self.assertIsNone(body["retrieval_question"])
        self.assertEqual(service.seen[1:], ["question brute"])

    def test_explicit_standalone_question_overrides_reformulator(self) -> None:
        service = ScriptedService()
        reform = _RecordingReformulator("NE DOIT PAS SERVIR")
        app = make_app(service, authenticator=SHARED_AUTHENTICATOR, reformulator=reform)  # type: ignore[arg-type]
        cid = _first_turn(app)
        status, _, body = request(app, "POST", "/api/conversations", {
            "mode": "documents", "question": "Et ça ?", "follow_up": True,
            "standalone_question": "Question autonome explicite ?",
            "conversation_id": cid})
        self.assertEqual(status, "200 OK")
        self.assertEqual(reform.calls, [])
        self.assertEqual(body["retrieval_question"], "Question autonome explicite ?")
        self.assertEqual(service.seen[1:], ["Question autonome explicite ?"])

    def test_reformulator_not_called_on_first_turn(self) -> None:
        service = ScriptedService()
        reform = _RecordingReformulator("NE DOIT PAS SERVIR")
        app = make_app(service, authenticator=SHARED_AUTHENTICATOR, reformulator=reform)  # type: ignore[arg-type]
        status, _, body = request(app, "POST", "/api/conversations",
                                  {"mode": "documents", "question": "Première question ?"})
        self.assertEqual(status, "200 OK")
        self.assertEqual(reform.calls, [])
        self.assertIsNone(body["retrieval_question"])
        self.assertEqual(service.seen, ["Première question ?"])

    def test_same_acl_context_on_every_measured_retrieval(self) -> None:
        service = ScriptedService(abstain_on={"REFORM"})
        reform = _RecordingReformulator("REFORM")
        app = make_app(service, authenticator=SHARED_AUTHENTICATOR, reformulator=reform)  # type: ignore[arg-type]
        cid = _first_turn(app)
        request(app, "POST", "/api/conversations", {
            "mode": "documents", "question": "brute", "follow_up": True,
            "conversation_id": cid})
        # Both measured retrievals ran under one principal's context.
        self.assertEqual(len(service.contexts), 3)
        self.assertEqual(len({(c.tenant_id, c.user_id) for c in service.contexts}), 1)

    def test_init_rejects_non_callable_reformulator(self) -> None:
        with self.assertRaises(ValueError):
            ConversationService(RagService(), reformulator=object())  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
