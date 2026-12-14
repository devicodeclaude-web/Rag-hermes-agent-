"""Deposited-file tool end to end: ACL-bound, opt-in, untrusted content."""
from __future__ import annotations

import unittest

from rag_hermes.http_api import make_app
from rag_hermes.service import RagService
from test_http_api import ALPHA_ALICE_TOKEN, BETA_CAROL_TOKEN, SHARED_AUTHENTICATOR, request


def _app(answerer=lambda q, c: f"réponse sur: {c}"):
    return make_app(RagService(), authenticator=SHARED_AUTHENTICATOR,
                    attachment_answerer=answerer)


def _upload(app, content="Le code secret est 7421.", filename="notes.txt",
            token=ALPHA_ALICE_TOKEN):
    return request(app, "POST", "/api/attachments",
                   {"filename": filename, "content": content}, token=token)


class AttachmentToolTests(unittest.TestCase):
    def test_upload_then_answer_over_file(self) -> None:
        app = _app()
        status, _, up = _upload(app)
        self.assertEqual(status, "201 Created")
        self.assertTrue(up["attachment_id"])
        status, _, body = request(app, "POST", "/api/conversations", {
            "mode": "attachment", "question": "Quel est le code ?",
            "attachment_id": up["attachment_id"]})
        self.assertEqual(status, "200 OK")
        self.assertEqual(body["resolved_mode"], "attachment")
        self.assertFalse(body["response"]["abstained"])
        self.assertIn("7421", body["response"]["answer"])
        self.assertEqual(body["response"]["citations"], [])

    def test_answerer_receives_question_and_file_content(self) -> None:
        seen = []
        app = _app(lambda q, c: seen.append((q, c)) or "ok")
        _, _, up = _upload(app, content="contenu du fichier")
        request(app, "POST", "/api/conversations", {
            "mode": "attachment", "question": "résume", "attachment_id": up["attachment_id"]})
        self.assertEqual(seen, [("résume", "contenu du fichier")])

    def test_foreign_principal_cannot_use_attachment(self) -> None:
        app = _app()
        _, _, up = _upload(app, token=ALPHA_ALICE_TOKEN)
        status, _, body = request(app, "POST", "/api/conversations", {
            "mode": "attachment", "question": "Quel est le code ?",
            "attachment_id": up["attachment_id"]}, token=BETA_CAROL_TOKEN)
        self.assertEqual(status, "404 Not Found")
        self.assertEqual(body, {"error": "not_found"})

    def test_forged_documentary_citation_is_blocked(self) -> None:
        app = _app(lambda q, c: "D'après la source [S1], ...")
        _, _, up = _upload(app)
        status, _, body = request(app, "POST", "/api/conversations", {
            "mode": "attachment", "question": "Quel est le code ?",
            "attachment_id": up["attachment_id"]})
        self.assertEqual(status, "502 Bad Gateway")
        self.assertEqual(body, {"error": "generation_failed"})

    def test_attachment_mode_requires_attachment_id(self) -> None:
        app = _app()
        status, _, body = request(app, "POST", "/api/conversations", {
            "mode": "attachment", "question": "sans id"})
        self.assertEqual(status, "400 Bad Request")
        self.assertEqual(body, {"error": "invalid_request"})

    def test_attachment_id_rejected_in_other_modes(self) -> None:
        app = _app()
        _, _, up = _upload(app)
        status, _, body = request(app, "POST", "/api/conversations", {
            "mode": "documents", "question": "x", "attachment_id": up["attachment_id"]})
        self.assertEqual(status, "400 Bad Request")
        self.assertEqual(body, {"error": "invalid_request"})

    def test_tool_disabled_without_answerer(self) -> None:
        app = make_app(RagService(), authenticator=SHARED_AUTHENTICATOR)
        status, _, _ = request(app, "POST", "/api/attachments",
                               {"filename": "f.txt", "content": "x"})
        self.assertEqual(status, "404 Not Found")
        status, _, body = request(app, "POST", "/api/conversations", {
            "mode": "attachment", "question": "x", "attachment_id": "whatever"})
        self.assertEqual(status, "400 Bad Request")
        self.assertEqual(body, {"error": "invalid_request"})

    def test_delete_then_answer_fails(self) -> None:
        app = _app()
        _, _, up = _upload(app)
        status, _, body = request(app, "POST", "/api/attachments/delete",
                                  {"attachment_id": up["attachment_id"]})
        self.assertEqual(status, "200 OK")
        self.assertEqual(body, {"deleted": True})
        status, _, _ = request(app, "POST", "/api/conversations", {
            "mode": "attachment", "question": "x", "attachment_id": up["attachment_id"]})
        self.assertEqual(status, "404 Not Found")

    def test_binary_upload_is_rejected(self) -> None:
        app = _app()
        status, _, body = _upload(app, content="ab\x00cd")
        self.assertEqual(status, "400 Bad Request")
        self.assertEqual(body, {"error": "invalid_attachment"})


if __name__ == "__main__":
    unittest.main()
