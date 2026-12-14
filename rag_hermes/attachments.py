"""In-memory store for user-deposited files (read-only tool), bound to the owner.

A deposited file belongs ONLY to the principal (tenant, user, groups, clearance)
that uploaded it: another principal cannot read, answer over, or even learn of
its existence (foreign id -> AttachmentNotFound, identical to an unknown id).
Files are NOT documents: they never enter the ACL corpus or retrieval index.
Content is text-only, bounded, and treated as UNTRUSTED input downstream.

Prototype limits: in-memory per process (lost on restart, not shared between
workers), bounded per owner and in total. No persistence, no sharing.
"""
from __future__ import annotations

from dataclasses import dataclass
import secrets
from threading import Lock

from .acl import AuthorizationContext


class AttachmentNotFound(Exception):
    """Unknown id OR an id owned by a different principal (indistinguishable)."""


class AttachmentInvalid(Exception):
    """The deposited file is not valid text or exceeds a size bound."""


class AttachmentCapacityError(Exception):
    """Per-owner or global attachment budget is exhausted."""


_MAX_CONTENT_CHARS = 200_000
_MAX_FILENAME_CHARS = 256


@dataclass(frozen=True)
class Attachment:
    attachment_id: str
    filename: str


class AttachmentStore:
    def __init__(self, *, max_per_owner: int = 8, max_total: int = 256,
                 max_content_chars: int = _MAX_CONTENT_CHARS) -> None:
        if type(max_per_owner) is not int or max_per_owner < 1:
            raise ValueError("max_per_owner must be positive")
        if type(max_total) is not int or max_total < 1:
            raise ValueError("max_total must be positive")
        if type(max_content_chars) is not int or max_content_chars < 1:
            raise ValueError("max_content_chars must be positive")
        self._max_per_owner = max_per_owner
        self._max_total = max_total
        self._max_content_chars = max_content_chars
        # attachment_id -> (owner, filename, content)
        self._items: dict[str, tuple[tuple, str, str]] = {}
        self._lock = Lock()

    @staticmethod
    def _owner(context: AuthorizationContext) -> tuple:
        return (context.tenant_id, context.user_id, context.groups, context.clearance)

    def add(self, filename: str, content: str, *,
            context: AuthorizationContext) -> Attachment:
        if type(filename) is not str or not filename.strip() or len(filename) > _MAX_FILENAME_CHARS:
            raise AttachmentInvalid("filename is invalid")
        # Text-only: reject non-str and anything with NUL (binary smell).
        if type(content) is not str or "\x00" in content:
            raise AttachmentInvalid("content must be text")
        if not content.strip() or len(content) > self._max_content_chars:
            raise AttachmentInvalid("content is empty or too large")
        owner = self._owner(context)
        with self._lock:
            owned = sum(1 for item in self._items.values() if item[0] == owner)
            if owned >= self._max_per_owner or len(self._items) >= self._max_total:
                raise AttachmentCapacityError()
            attachment_id = secrets.token_urlsafe(24)
            while attachment_id in self._items:
                attachment_id = secrets.token_urlsafe(24)
            self._items[attachment_id] = (owner, filename.strip(), content)
        return Attachment(attachment_id, filename.strip())

    def read(self, attachment_id: str, *,
             context: AuthorizationContext) -> tuple[str, str]:
        """Return (filename, content) for the OWNER only; else AttachmentNotFound."""
        if type(attachment_id) is not str or not attachment_id:
            raise AttachmentNotFound()
        owner = self._owner(context)
        with self._lock:
            item = self._items.get(attachment_id)
            if item is None or item[0] != owner:
                raise AttachmentNotFound()
            return item[1], item[2]

    def delete(self, attachment_id: str, *,
               context: AuthorizationContext) -> None:
        if type(attachment_id) is not str or not attachment_id:
            raise AttachmentNotFound()
        owner = self._owner(context)
        with self._lock:
            item = self._items.get(attachment_id)
            if item is None or item[0] != owner:
                raise AttachmentNotFound()
            del self._items[attachment_id]
