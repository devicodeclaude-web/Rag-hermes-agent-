"""Prototype local de conversations documentaires (mémoire du processus uniquement).

Ni historique persistant, ni streaming, ni chat libre : chaque tour réutilise la
barrière ACL du service RAG avec le contexte authentifié de la requête courante.
"""
from __future__ import annotations

from dataclasses import dataclass
import secrets
from threading import Lock, RLock
from time import monotonic

from .acl import AuthorizationContext
from .answering import AnswerResponse
from .service import RagService


class ConversationNotFound(Exception):
    """Identifiant inconnu OU appartenant à un autre principal."""


class ConversationCapacityError(Exception):
    """Budget local de conversations ou de tours épuisé."""


class ConversationBusy(Exception):
    """Un tour est en cours ; fermer cette session casserait son identifiant."""


_MIN_EVICTION_IDLE_SECONDS = 60.0


@dataclass(frozen=True)
class ConversationReply:
    conversation_id: str
    mode: str
    turn_index: int
    response: AnswerResponse


class _Session:
    def __init__(self, owner: tuple[str, str, tuple[str, ...], int]) -> None:
        self.owner = owner
        self.questions: list[str] = []
        self.lock = RLock()
        # Protected from eviction from lookup until answer() returns.
        self.active = 0
        self.last_used = monotonic()


class ConversationService:
    def __init__(self, service: RagService, *, max_sessions: int = 128,
                 max_turns: int = 8, max_sessions_per_owner: int = 8) -> None:
        if type(max_sessions) is not int or max_sessions < 1:
            raise ValueError("max_sessions must be positive")
        if type(max_turns) is not int or max_turns < 1:
            raise ValueError("max_turns must be positive")
        if type(max_sessions_per_owner) is not int or max_sessions_per_owner < 1:
            raise ValueError("max_sessions_per_owner must be positive")
        self._service = service
        self._sessions: dict[str, _Session] = {}
        self._lock = Lock()
        self._max_sessions = max_sessions
        self._max_turns = max_turns
        self._max_sessions_per_owner = max_sessions_per_owner

    def close(self, conversation_id: str, *, context: AuthorizationContext) -> None:
        if type(conversation_id) is not str or not conversation_id:
            raise ValueError("conversation_id must be a non-empty string")
        owner = (context.tenant_id, context.user_id, context.groups, context.clearance)
        with self._lock:
            session = self._sessions.get(conversation_id)
            if session is None or session.owner != owner:
                raise ConversationNotFound()
            if session.active:
                raise ConversationBusy()
            del self._sessions[conversation_id]

    def ask(self, question: str, *, context: AuthorizationContext,
            mode: str, conversation_id: str | None = None,
            follow_up: bool = False,
            standalone_question: str | None = None) -> ConversationReply:
        if mode != "documents" or type(question) is not str or not question.strip() or len(question) > 4000:
            raise ValueError("invalid conversation request")
        if type(follow_up) is not bool:
            raise ValueError("follow_up must be boolean")
        if standalone_question is not None and (
            not follow_up or type(standalone_question) is not str
            or not standalone_question.strip() or len(standalone_question) > 4000
        ):
            raise ValueError("standalone_question requires a valid follow-up")
        owner = (context.tenant_id, context.user_id, context.groups, context.clearance)
        created = False
        with self._lock:
            if conversation_id is None:
                if follow_up:
                    raise ValueError("first turn cannot be follow-up")
                owned = [key for key, value in self._sessions.items()
                         if value.owner == owner]
                # Never evict a freshly returned ID, even while the HTTP
                # response is still being serialized or sent. Evict only an
                # idle, older conversation belonging to this principal.
                if len(owned) >= self._max_sessions_per_owner or (
                    owned and len(self._sessions) >= self._max_sessions
                ):
                    now = monotonic()
                    idle = next((key for key in owned
                                 if self._sessions[key].active == 0
                                 and now - self._sessions[key].last_used
                                 >= _MIN_EVICTION_IDLE_SECONDS), None)
                    if idle is None:
                        raise ConversationCapacityError()
                    self._sessions.pop(idle)
                if len(self._sessions) >= self._max_sessions:
                    raise ConversationCapacityError()
                conversation_id = secrets.token_urlsafe(24)
                while conversation_id in self._sessions:
                    conversation_id = secrets.token_urlsafe(24)
                session = _Session(owner)
                self._sessions[conversation_id] = session
                created = True
            else:
                if type(conversation_id) is not str:
                    raise ValueError("conversation_id must be a string")
                session = self._sessions.get(conversation_id)
                if session is None or session.owner != owner:
                    raise ConversationNotFound()
            # Reservation under the same lock as eviction. A waiter for the
            # per-session lock is still active and cannot disappear meanwhile.
            session.active += 1
        try:
            with session.lock:
                if len(session.questions) >= self._max_turns:
                    raise ConversationCapacityError()
                if follow_up and not session.questions:
                    raise ValueError("follow-up requires a prior turn")
                # Never concatenate an earlier question: unrelated terms can
                # dilute the retrieval score into a false abstention. A user
                # may supply a standalone rewrite explicitly; no model yet.
                retrieval_question = (standalone_question or question).strip()
                response = self._service.answer(retrieval_question, context=context)
                session.questions.append(question.strip())
                session.last_used = monotonic()
                return ConversationReply(conversation_id, mode, len(session.questions), response)
        except BaseException:
            if created:
                with self._lock:
                    self._sessions.pop(conversation_id, None)
            raise
        finally:
            with self._lock:
                session.active -= 1
