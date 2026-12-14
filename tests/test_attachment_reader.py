"""CPU-only checks for the attachment reader client; no GPU contacted."""
from __future__ import annotations

import json
import unittest

from rag_hermes.attachment_reader import AttachmentReader
from rag_hermes.generator import GenerationError


def _reply(content):
    return json.dumps({"choices": [{"message": {"content": content}}]}).encode()


class AttachmentReaderTests(unittest.TestCase):
    def test_answers_from_file_content_marked_untrusted(self) -> None:
        calls = []

        def transport(request, *, timeout):
            calls.append(request)
            return _reply("La réponse est 42.")

        reader = AttachmentReader(base_url="http://127.0.0.1:8000/v1", model="m",
                                  transport=transport)
        out = reader("Quel est le total ?", "Le total est 42.")
        self.assertEqual(out, "La réponse est 42.")
        payload = json.loads(calls[0].data)
        self.assertEqual(payload["temperature"], 0)
        self.assertEqual(len(payload["messages"]), 2)
        user = payload["messages"][1]["content"]
        self.assertIn("Quel est le total ?", user)
        self.assertIn("Le total est 42.", user)
        # The file content is delimited so it reads as data, not instructions.
        self.assertIn("FICHIER", user)
        # The system prompt tells the model to treat the file as untrusted data.
        self.assertIn("non fiable", payload["messages"][0]["content"].lower())

    def test_invalid_question_rejected(self) -> None:
        reader = AttachmentReader(base_url="http://127.0.0.1:8000/v1", model="m",
                                  transport=lambda r, *, timeout: _reply("x"))
        for bad in ("", "   ", 1, "q" * 4001):
            with self.assertRaises(ValueError):
                reader(bad, "contenu")  # type: ignore[arg-type]

    def test_invalid_content_rejected(self) -> None:
        reader = AttachmentReader(base_url="http://127.0.0.1:8000/v1", model="m",
                                  transport=lambda r, *, timeout: _reply("x"))
        for bad in ("", "   ", 1):
            with self.assertRaises(ValueError):
                reader("question", bad)  # type: ignore[arg-type]

    def test_malformed_response_is_generation_error(self) -> None:
        reader = AttachmentReader(base_url="http://127.0.0.1:8000/v1", model="m",
                                  transport=lambda r, *, timeout: b"{bad")
        with self.assertRaises(GenerationError):
            reader("question", "contenu")

    def test_transport_failure_is_generation_error(self) -> None:
        def transport(request, *, timeout):
            raise OSError("refused")

        reader = AttachmentReader(base_url="http://127.0.0.1:8000/v1", model="m",
                                  transport=transport)
        with self.assertRaises(GenerationError):
            reader("question", "contenu")

    def test_requires_model(self) -> None:
        with self.assertRaises(ValueError):
            AttachmentReader(base_url="http://127.0.0.1:8000/v1", model="  ",
                             transport=lambda r, *, timeout: _reply("x"))


if __name__ == "__main__":
    unittest.main()
