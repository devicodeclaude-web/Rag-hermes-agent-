"""Two-phase, human-approved write gate (mutation capability).

No write ever runs without an EXPLICIT human approval step: a proposal is stored
as `pending` and nothing executes; a separate approve call runs the injected
executor exactly once; a reject call closes it without executing. Proposals are
owner-bound (a foreign principal cannot see, approve or reject one — foreign id
-> WriteNotFound). A resolved action (applied/failed/rejected) is terminal: it
cannot be re-approved, so an executor failure is never silently retried.

The executor is a plain injected callable `(action_name, params) -> dict`,
disabled by default. An optional allowlist restricts which action names may be
proposed. In-memory per process (prototype): lost on restart, not shared.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import secrets
from threading import Lock

from .acl import AuthorizationContext


class WriteNotFound(Exception):
    """Unknown id OR owned by a different principal (indistinguishable)."""


class WriteInvalid(Exception):
    """The proposed write is malformed or its action name is not allowed."""


class WriteCapacityError(Exception):
    """Per-owner or global pending-write budget is exhausted."""


class WriteAlreadyResolved(Exception):
    """Approve/reject on an action that is no longer pending (terminal state)."""


class WriteExecutionError(Exception):
    """The injected executor failed; the action is marked failed, never retried."""


_MAX_ACTION_NAME_CHARS = 128
_MAX_PARAMS_BYTES = 100_000
_PENDING = "pending"
_APPLYING = "applying"
_APPLIED = "applied"
_FAILED = "failed"
_REJECTED = "rejected"


@dataclass(frozen=True)
class PendingWrite:
    action_id: str
    action_name: str
    status: str
    result: dict | None = None


class WriteApprovalGate:
    def __init__(self, executor, *, allowed_actions=None,
                 max_pending_per_owner: int = 16, max_total: int = 256) -> None:
        if not callable(executor):
            raise ValueError("executor must be callable")
        if allowed_actions is not None:
            allowed_actions = frozenset(allowed_actions)
            if not allowed_actions or not all(type(a) is str and a for a in allowed_actions):
                raise ValueError("allowed_actions must be non-empty strings")
        if type(max_pending_per_owner) is not int or max_pending_per_owner < 1:
            raise ValueError("max_pending_per_owner must be positive")
        if type(max_total) is not int or max_total < 1:
            raise ValueError("max_total must be positive")
        self._executor = executor
        self._allowed = allowed_actions
        self._max_pending_per_owner = max_pending_per_owner
        self._max_total = max_total
        # action_id -> {owner, action_name, params, status, result}
        self._items: dict[str, dict] = {}
        self._lock = Lock()

    @staticmethod
    def _owner(context: AuthorizationContext) -> tuple:
        return (context.tenant_id, context.user_id, context.groups, context.clearance)

    @staticmethod
    def _view(action_id: str, item: dict) -> PendingWrite:
        return PendingWrite(action_id, item["action_name"], item["status"], item["result"])

    def propose(self, action_name: str, params, *,
                context: AuthorizationContext) -> PendingWrite:
        if type(action_name) is not str or not action_name.strip() \
                or len(action_name) > _MAX_ACTION_NAME_CHARS:
            raise WriteInvalid("action_name is invalid")
        action_name = action_name.strip()
        if self._allowed is not None and action_name not in self._allowed:
            raise WriteInvalid("action is not allowed")
        if type(params) is not dict:
            raise WriteInvalid("params must be an object")
        try:
            if len(json.dumps(params).encode("utf-8")) > _MAX_PARAMS_BYTES:
                raise WriteInvalid("params are too large")
        except (TypeError, ValueError) as exc:
            raise WriteInvalid("params must be JSON-serializable") from exc
        owner = self._owner(context)
        with self._lock:
            pending = sum(1 for it in self._items.values()
                          if it["owner"] == owner and it["status"] == _PENDING)
            if pending >= self._max_pending_per_owner or len(self._items) >= self._max_total:
                raise WriteCapacityError()
            action_id = secrets.token_urlsafe(24)
            while action_id in self._items:
                action_id = secrets.token_urlsafe(24)
            # Stored as pending: NOTHING is executed at proposal time.
            self._items[action_id] = {
                "owner": owner, "action_name": action_name, "params": params,
                "status": _PENDING, "result": None,
            }
            return self._view(action_id, self._items[action_id])

    def _claim_pending(self, action_id: str, owner: tuple) -> dict:
        """Atomically move a pending action to `applying`; else raise."""
        with self._lock:
            item = self._items.get(action_id)
            if item is None or item["owner"] != owner:
                raise WriteNotFound()
            if item["status"] != _PENDING:
                raise WriteAlreadyResolved()
            item["status"] = _APPLYING
            return item

    def approve(self, action_id: str, *,
                context: AuthorizationContext) -> PendingWrite:
        if type(action_id) is not str or not action_id:
            raise WriteNotFound()
        owner = self._owner(context)
        item = self._claim_pending(action_id, owner)
        # Execute OUTSIDE the lock, exactly once. A concurrent approve already
        # saw `applying` and raised WriteAlreadyResolved.
        try:
            result = self._executor(item["action_name"], dict(item["params"]))
        except Exception as exc:
            with self._lock:
                item["status"] = _FAILED  # terminal: never retried
            raise WriteExecutionError("write executor failed") from exc
        if type(result) is not dict:
            with self._lock:
                item["status"] = _FAILED
            raise WriteExecutionError("write executor returned a non-object result")
        with self._lock:
            item["status"] = _APPLIED
            item["result"] = result
            return self._view(action_id, item)

    def reject(self, action_id: str, *,
               context: AuthorizationContext) -> PendingWrite:
        if type(action_id) is not str or not action_id:
            raise WriteNotFound()
        owner = self._owner(context)
        with self._lock:
            item = self._items.get(action_id)
            if item is None or item["owner"] != owner:
                raise WriteNotFound()
            if item["status"] != _PENDING:
                raise WriteAlreadyResolved()
            item["status"] = _REJECTED
            return self._view(action_id, item)
