"""CPU-only checks for explicit general chat; no provider or GPU contacted."""
from __future__ import annotations

import json
import unittest

from rag_hermes.general_chat import GeneralChatGenerator
from rag_hermes.generator import GenerationError


class GeneralChatGeneratorTests(unittest.TestCase):
    def test_sends_question_only_without_document_evidence(self) -> None:
        calls = []
        def transport(request, *, timeout):
            calls.append((request, timeout))
            return json.dumps({"choices": [{"message": {"content": "Bonjour !"}}]}).encode()
        generator = GeneralChatGenerator(
            base_url="http://127.0.0.1:8000/v1", model="local-chat",
            transport=transport,
        )
        self.assertEqual(generator("Bonjour"), "Bonjour !")
        self.assertEqual(len(calls), 1)
        payload = json.loads(calls[0][0].data)
        self.assertEqual(payload["model"], "local-chat")
        self.assertEqual(payload["temperature"], 0)
        self.assertEqual(payload["max_tokens"], 512)
        self.assertEqual(payload["messages"][1], {"role": "user", "content": "Bonjour"})
        self.assertEqual(len(payload["messages"]), 2)
        self.assertNotIn("sources", payload)
        self.assertNotIn("documents", payload)
        self.assertNotIn("citations", payload)
        self.assertEqual(calls[0][1], 60.0)
