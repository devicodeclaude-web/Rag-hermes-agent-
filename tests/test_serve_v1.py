from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import select
import signal
import subprocess
import sys
import time
import unittest
from urllib import request as urllib_request
from urllib import error as urllib_error

from scripts.serve_v1 import (
    build_attachment_answerer, build_general_generator, build_reformulator,
    build_web_search, validate_bind_host,
)


ROOT = Path(__file__).resolve().parents[1]


class ServeV1Tests(unittest.TestCase):
    def test_general_chat_requires_explicit_complete_configuration(self) -> None:
        self.assertIsNone(build_general_generator({}))
        for config in ({"RAG_CHAT_BASE_URL": "http://127.0.0.1:8000/v1"},
                       {"RAG_CHAT_MODEL": "local-chat"},
                       {"RAG_CHAT_API_KEY": "placeholder"}):
            with self.subTest(config=config), self.assertRaisesRegex(ValueError, "RAG_CHAT"):
                build_general_generator(config)
        chat = build_general_generator({
            "RAG_CHAT_BASE_URL": "http://127.0.0.1:8000/v1",
            "RAG_CHAT_MODEL": "local-chat",
        })
        self.assertIsNotNone(chat)
        self.assertEqual(chat._model, "local-chat")

    def test_reformulator_requires_explicit_complete_configuration(self) -> None:
        self.assertIsNone(build_reformulator({}))
        for config in ({"RAG_REFORMULATOR_BASE_URL": "http://127.0.0.1:8000/v1"},
                       {"RAG_REFORMULATOR_MODEL": "local-reform"},
                       {"RAG_REFORMULATOR_API_KEY": "placeholder"}):
            with self.subTest(config=config), self.assertRaisesRegex(ValueError, "RAG_REFORMULATOR"):
                build_reformulator(config)
        reform = build_reformulator({
            "RAG_REFORMULATOR_BASE_URL": "http://127.0.0.1:8000/v1",
            "RAG_REFORMULATOR_MODEL": "local-reform",
        })
        self.assertIsNotNone(reform)
        self.assertEqual(reform._model, "local-reform")

    def test_attachment_reader_requires_explicit_complete_configuration(self) -> None:
        self.assertIsNone(build_attachment_answerer({}))
        for config in ({"RAG_ATTACHMENT_BASE_URL": "http://127.0.0.1:8000/v1"},
                       {"RAG_ATTACHMENT_MODEL": "local-reader"},
                       {"RAG_ATTACHMENT_API_KEY": "placeholder"}):
            with self.subTest(config=config), self.assertRaisesRegex(ValueError, "RAG_ATTACHMENT"):
                build_attachment_answerer(config)
        reader = build_attachment_answerer({
            "RAG_ATTACHMENT_BASE_URL": "http://127.0.0.1:8000/v1",
            "RAG_ATTACHMENT_MODEL": "local-reader",
        })
        self.assertIsNotNone(reader)
        self.assertEqual(reader._model, "local-reader")

    def test_web_search_requires_both_endpoint_groups(self) -> None:
        self.assertEqual(build_web_search({}), (None, None))
        for config in ({"RAG_WEBSEARCH_BASE_URL": "http://127.0.0.1:8900/search"},
                       {"RAG_WEB_ANSWERER_BASE_URL": "http://127.0.0.1:8000/v1"},
                       {"RAG_WEB_ANSWERER_MODEL": "local-web"},
                       {"RAG_WEBSEARCH_BASE_URL": "http://127.0.0.1:8900/search",
                        "RAG_WEB_ANSWERER_BASE_URL": "http://127.0.0.1:8000/v1"}):
            with self.subTest(config=config), self.assertRaisesRegex(
                    ValueError, "RAG_WEBSEARCH_BASE_URL|RAG_WEB_ANSWERER"):
                build_web_search(config)
        search, answerer = build_web_search({
            "RAG_WEBSEARCH_BASE_URL": "http://127.0.0.1:8900/search",
            "RAG_WEB_ANSWERER_BASE_URL": "http://127.0.0.1:8000/v1",
            "RAG_WEB_ANSWERER_MODEL": "local-web",
        })
        self.assertIsNotNone(search)
        self.assertEqual(answerer._model, "local-web")

    def test_help_documents_local_host_and_port(self) -> None:
        completed = subprocess.run(
            [sys.executable, "scripts/serve_v1.py", "--help"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("--host", completed.stdout)
        self.assertIn("--port", completed.stdout)
        self.assertIn("127.0.0.1", completed.stdout)

    def test_bind_host_must_be_loopback(self) -> None:
        self.assertEqual(validate_bind_host("127.0.0.1"), "127.0.0.1")
        self.assertEqual(validate_bind_host("localhost"), "localhost")
        with self.assertRaisesRegex(argparse.ArgumentTypeError, "loopback"):
            validate_bind_host("0.0.0.0")

        completed = subprocess.run(
            [sys.executable, "scripts/serve_v1.py", "--host", "0.0.0.0"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 2)
        self.assertIn("loopback", completed.stderr)

    def test_real_server_import_question_citation_and_clean_sigterm(self) -> None:
        """Exercise the actual serve_v1 process over a real TCP socket."""
        env = os.environ.copy()
        for name in tuple(env):
            if name.startswith("RAG_GENERATOR_") or name.startswith("RAG_QDRANT_"):
                env.pop(name)

        process = subprocess.Popen(
            [sys.executable, "scripts/serve_v1.py", "--port", "0"],
            cwd=ROOT,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        startup = ""
        try:
            assert process.stdout is not None
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    break
                ready, _, _ = select.select([process.stdout], [], [], 0.2)
                if ready:
                    startup += process.stdout.readline()
                    if "http://" in startup:
                        break

            match = re.search(r"http://127\.0\.0\.1:(\d+)", startup)
            if match is None:
                stdout_tail, stderr = process.communicate(timeout=2)
                startup += stdout_tail
                self.fail(
                    f"server did not publish an ephemeral port; stdout={startup!r} "
                    f"stderr={stderr!r} rc={process.returncode}"
                )
            port = int(match.group(1))
            self.assertGreater(port, 0)

            # Le serveur imprime un jeton de DEV éphémère (aucun principals file).
            # L'identité est dérivée côté serveur de ce jeton, jamais du corps.
            token_match = re.search(r"Authorization: Bearer (\S+)", startup)
            self.assertIsNotNone(token_match, f"jeton de dev absent ; stdout={startup!r}")
            token = token_match.group(1)

            def post(path: str, payload: dict) -> tuple[int, dict, dict]:
                body = json.dumps(payload).encode("utf-8")
                req = urllib_request.Request(
                    f"http://127.0.0.1:{port}{path}",
                    data=body,
                    method="POST",
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": f"Bearer {token}",
                    },
                )
                with urllib_request.urlopen(req, timeout=5) as response:
                    return (
                        response.status,
                        dict(response.headers),
                        json.loads(response.read().decode("utf-8")),
                    )

            status, headers, imported = post(
                "/api/documents",
                {
                    "document": {
                        "document_id": "network-guide",
                        "content": "Hermes starts the local agent with the hermes command.",
                        "visibility": "private",
                        "allowed_groups": ["owners"],
                        "allowed_users": [],
                        "classification": 0,
                        "doc_version": 1,
                        "source_uri": "local://network-guide",
                    },
                },
            )
            self.assertEqual(status, 201)
            self.assertGreater(imported["chunk_count"], 0)
            self.assertEqual(headers["X-Frame-Options"], "DENY")

            # Sans jeton : 401 (aucun accès anonyme).
            unauth = urllib_request.Request(
                f"http://127.0.0.1:{port}/api/questions",
                data=json.dumps({"question": "ping"}).encode("utf-8"),
                method="POST",
                headers={"Content-Type": "application/json"},
            )
            with self.assertRaises(urllib_error.HTTPError) as caught:
                urllib_request.urlopen(unauth, timeout=5)
            self.assertEqual(caught.exception.code, 401)

            status, headers, answer = post(
                "/api/questions",
                {"question": "How does Hermes start the local agent?"},
            )
            self.assertEqual(status, 200)
            self.assertFalse(answer["abstained"])
            self.assertEqual(answer["citations"][0]["document_id"], "network-guide")
            self.assertEqual(headers["X-Content-Type-Options"], "nosniff")

            process.send_signal(signal.SIGTERM)
            stdout, stderr = process.communicate(timeout=8)
            startup += stdout
            self.assertEqual(process.returncode, 0, stderr)
            self.assertIn("Arrêt du serveur.", startup)
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate(timeout=5)


if __name__ == "__main__":
    unittest.main()
