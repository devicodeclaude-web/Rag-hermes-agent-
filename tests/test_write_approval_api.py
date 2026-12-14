"""Write-approval gate over HTTP: two-phase, ACL-bound, opt-in, at-most-once."""
from __future__ import annotations

import unittest

from rag_hermes.http_api import make_app
from rag_hermes.service import RagService
from test_http_api import ALPHA_ALICE_TOKEN, BETA_CAROL_TOKEN, SHARED_AUTHENTICATOR, request


class _Recorder:
    def __init__(self, result=None, raises=None) -> None:
        self.calls = []
        self._result = {"ok": True} if result is None else result
        self._raises = raises

    def __call__(self, action_name, params):
        self.calls.append((action_name, params))
        if self._raises is not None:
            raise self._raises
        return self._result


def _app(executor, allowed=None):
    return make_app(RagService(), authenticator=SHARED_AUTHENTICATOR,
                    write_executor=executor, allowed_write_actions=allowed)


class WriteApprovalApiTests(unittest.TestCase):
    def test_propose_then_approve_executes_once(self) -> None:
        ex = _Recorder(result={"sent": True})
        app = _app(ex)
        status, _, proposed = request(app, "POST", "/api/writes",
                                      {"action_name": "send_note", "params": {"to": "x"}})
        self.assertEqual(status, "201 Created")
        self.assertEqual(proposed["status"], "pending")
        self.assertEqual(ex.calls, [])  # proposing executes nothing
        status, _, applied = request(app, "POST", "/api/writes/approve",
                                     {"action_id": proposed["action_id"]})
        self.assertEqual(status, "200 OK")
        self.assertEqual(applied["status"], "applied")
        self.assertEqual(applied["result"], {"sent": True})
        self.assertEqual(ex.calls, [("send_note", {"to": "x"})])

    def test_double_approve_is_conflict_and_not_re_executed(self) -> None:
        ex = _Recorder()
        app = _app(ex)
        _, _, p = request(app, "POST", "/api/writes", {"action_name": "a", "params": {}})
        request(app, "POST", "/api/writes/approve", {"action_id": p["action_id"]})
        status, _, body = request(app, "POST", "/api/writes/approve",
                                  {"action_id": p["action_id"]})
        self.assertEqual(status, "409 Conflict")
        self.assertEqual(body, {"error": "write_already_resolved"})
        self.assertEqual(len(ex.calls), 1)

    def test_reject_never_executes(self) -> None:
        ex = _Recorder()
        app = _app(ex)
        _, _, p = request(app, "POST", "/api/writes", {"action_name": "a", "params": {}})
        status, _, body = request(app, "POST", "/api/writes/reject",
                                  {"action_id": p["action_id"]})
        self.assertEqual(status, "200 OK")
        self.assertEqual(body["status"], "rejected")
        self.assertEqual(ex.calls, [])

    def test_foreign_principal_cannot_approve(self) -> None:
        ex = _Recorder()
        app = _app(ex)
        _, _, p = request(app, "POST", "/api/writes", {"action_name": "a", "params": {}},
                          token=ALPHA_ALICE_TOKEN)
        status, _, body = request(app, "POST", "/api/writes/approve",
                                  {"action_id": p["action_id"]}, token=BETA_CAROL_TOKEN)
        self.assertEqual(status, "404 Not Found")
        self.assertEqual(body, {"error": "not_found"})
        self.assertEqual(ex.calls, [])

    def test_executor_failure_is_backend_error(self) -> None:
        ex = _Recorder(raises=RuntimeError("downstream"))
        app = _app(ex)
        _, _, p = request(app, "POST", "/api/writes", {"action_name": "a", "params": {}})
        status, _, body = request(app, "POST", "/api/writes/approve",
                                  {"action_id": p["action_id"]})
        self.assertEqual(status, "502 Bad Gateway")
        self.assertEqual(body, {"error": "write_failed"})

    def test_disallowed_action_is_invalid(self) -> None:
        app = _app(_Recorder(), allowed={"send_note"})
        status, _, body = request(app, "POST", "/api/writes",
                                  {"action_name": "rm_rf", "params": {}})
        self.assertEqual(status, "400 Bad Request")
        self.assertEqual(body, {"error": "invalid_write"})

    def test_tool_disabled_without_executor(self) -> None:
        app = make_app(RagService(), authenticator=SHARED_AUTHENTICATOR)
        for path in ("/api/writes", "/api/writes/approve", "/api/writes/reject"):
            status, _, body = request(app, "POST", path, {"action_name": "a", "params": {}})
            self.assertEqual(status, "404 Not Found", path)
            self.assertEqual(body, {"error": "not_found"})


if __name__ == "__main__":
    unittest.main()
