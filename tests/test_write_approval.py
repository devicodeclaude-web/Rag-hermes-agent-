"""WriteApprovalGate: nothing executes without explicit approval; at-most-once."""
from __future__ import annotations

import unittest

from rag_hermes.acl import AuthorizationContext
from rag_hermes.write_approval import (
    WriteAlreadyResolved, WriteApprovalGate, WriteCapacityError, WriteExecutionError,
    WriteInvalid, WriteNotFound,
)

ALICE = AuthorizationContext("alpha", "alice", (), 0)
BOB = AuthorizationContext("alpha", "bob", (), 0)
CAROL = AuthorizationContext("beta", "carol", (), 0)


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


class WriteApprovalGateTests(unittest.TestCase):
    def test_propose_does_not_execute(self) -> None:
        ex = _Recorder()
        gate = WriteApprovalGate(ex)
        proposed = gate.propose("send_note", {"to": "x"}, context=ALICE)
        self.assertEqual(proposed.status, "pending")
        self.assertTrue(proposed.action_id)
        self.assertEqual(ex.calls, [])  # nothing ran

    def test_approve_executes_once_and_returns_result(self) -> None:
        ex = _Recorder(result={"sent": 1})
        gate = WriteApprovalGate(ex)
        p = gate.propose("send_note", {"to": "x"}, context=ALICE)
        applied = gate.approve(p.action_id, context=ALICE)
        self.assertEqual(applied.status, "applied")
        self.assertEqual(applied.result, {"sent": 1})
        self.assertEqual(ex.calls, [("send_note", {"to": "x"})])

    def test_reapprove_is_refused_and_does_not_re_execute(self) -> None:
        ex = _Recorder()
        gate = WriteApprovalGate(ex)
        p = gate.propose("a", {}, context=ALICE)
        gate.approve(p.action_id, context=ALICE)
        with self.assertRaises(WriteAlreadyResolved):
            gate.approve(p.action_id, context=ALICE)
        self.assertEqual(len(ex.calls), 1)  # executed at most once

    def test_reject_never_executes_and_is_terminal(self) -> None:
        ex = _Recorder()
        gate = WriteApprovalGate(ex)
        p = gate.propose("a", {}, context=ALICE)
        rejected = gate.reject(p.action_id, context=ALICE)
        self.assertEqual(rejected.status, "rejected")
        self.assertEqual(ex.calls, [])
        with self.assertRaises(WriteAlreadyResolved):
            gate.approve(p.action_id, context=ALICE)
        self.assertEqual(ex.calls, [])

    def test_foreign_principal_cannot_see_or_resolve(self) -> None:
        ex = _Recorder()
        gate = WriteApprovalGate(ex)
        p = gate.propose("a", {}, context=ALICE)
        for ctx in (BOB, CAROL):
            with self.assertRaises(WriteNotFound):
                gate.approve(p.action_id, context=ctx)
            with self.assertRaises(WriteNotFound):
                gate.reject(p.action_id, context=ctx)
        self.assertEqual(ex.calls, [])
        # Still approvable by the real owner.
        self.assertEqual(gate.approve(p.action_id, context=ALICE).status, "applied")

    def test_unknown_id_is_not_found(self) -> None:
        gate = WriteApprovalGate(_Recorder())
        with self.assertRaises(WriteNotFound):
            gate.approve("nope", context=ALICE)

    def test_executor_failure_marks_failed_and_is_not_retried(self) -> None:
        ex = _Recorder(raises=RuntimeError("downstream 500"))
        gate = WriteApprovalGate(ex)
        p = gate.propose("a", {}, context=ALICE)
        with self.assertRaises(WriteExecutionError):
            gate.approve(p.action_id, context=ALICE)
        # Terminal failed state: re-approve refused, executor not called again.
        with self.assertRaises(WriteAlreadyResolved):
            gate.approve(p.action_id, context=ALICE)
        self.assertEqual(len(ex.calls), 1)

    def test_non_dict_executor_result_is_failure(self) -> None:
        gate = WriteApprovalGate(_Recorder(result="not a dict"))
        p = gate.propose("a", {}, context=ALICE)
        with self.assertRaises(WriteExecutionError):
            gate.approve(p.action_id, context=ALICE)

    def test_allowlist_restricts_proposals(self) -> None:
        gate = WriteApprovalGate(_Recorder(), allowed_actions={"send_note"})
        self.assertEqual(gate.propose("send_note", {}, context=ALICE).status, "pending")
        with self.assertRaises(WriteInvalid):
            gate.propose("rm_rf", {}, context=ALICE)

    def test_invalid_proposal_rejected(self) -> None:
        gate = WriteApprovalGate(_Recorder())
        for name, params in (("", {}), ("   ", {}), ("n" * 200, {}), ("ok", "notdict"),
                             ("ok", {"x": object()})):
            with self.assertRaises(WriteInvalid):
                gate.propose(name, params, context=ALICE)  # type: ignore[arg-type]

    def test_per_owner_pending_budget_and_isolation(self) -> None:
        gate = WriteApprovalGate(_Recorder(), max_pending_per_owner=2)
        gate.propose("a", {}, context=ALICE)
        gate.propose("b", {}, context=ALICE)
        with self.assertRaises(WriteCapacityError):
            gate.propose("c", {}, context=ALICE)
        # Bob has his own budget.
        self.assertEqual(gate.propose("a", {}, context=BOB).status, "pending")

    def test_rejects_non_callable_executor(self) -> None:
        with self.assertRaises(ValueError):
            WriteApprovalGate(object())


if __name__ == "__main__":
    unittest.main()
