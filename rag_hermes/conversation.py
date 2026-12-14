"""Prototype local de conversations documentaires et chat général explicite.

État en mémoire du processus : pas de persistance ni de streaming. Le mode
« documents » garde sa barrière ACL ; le mode « general » ne consulte aucun
document et exige un générateur configuré explicitement.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import re
import secrets
from threading import Lock, RLock
from time import monotonic

from .acl import AuthorizationContext
from .answering import AnswerResponse
from .generator import GenerationError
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
    # Query actually sent to retrieval when it differs from the user's turn
    # (explicit standalone question or a measured reformulation). None when the
    # raw turn was searched — keeps the reformulation visible, never hidden.
    retrieval_question: str | None = None
    # Concrete mode that produced this answer. Equals `mode` for explicit
    # documents/general; for `auto` it is the resolved "documents" or "general"
    # so a fallback to free chat is never disguised as a documentary answer.
    resolved_mode: str | None = None
    # Web-search sources ([{title, url}]) when mode=websearch produced the
    # answer; None otherwise. Sources are visible but are NOT document citations.
    web_sources: tuple | None = None


@dataclass(frozen=True)
class StatelessReply:
    """One-shot answer (no conversation_id, no stored session)."""
    response: AnswerResponse
    retrieval_question: str | None
    resolved_mode: str
    web_sources: tuple | None = None


class _Session:
    def __init__(self, owner: tuple[str, str, tuple[str, ...], int], mode: str) -> None:
        self.owner = owner
        self.mode = mode
        self.questions: list[str] = []
        self.lock = RLock()
        # Protected from eviction from lookup until answer() returns.
        self.active = 0
        self.last_used = monotonic()


class ConversationService:
    def __init__(self, service: RagService, *, max_sessions: int = 128,
                 max_turns: int = 8, max_sessions_per_owner: int = 8,
                 general_generator: Callable[[str], str] | None = None,
                 reformulator: Callable[[tuple[str, ...], str], str] | None = None,
                 attachment_store=None,
                 attachment_answerer: Callable[[str, str], str] | None = None,
                 web_search: Callable[[str], tuple] | None = None,
                 web_answerer: Callable[[str, tuple], str] | None = None) -> None:
        if general_generator is not None and not callable(general_generator):
            raise ValueError("general_generator must be callable")
        if reformulator is not None and not callable(reformulator):
            raise ValueError("reformulator must be callable")
        if attachment_answerer is not None and not callable(attachment_answerer):
            raise ValueError("attachment_answerer must be callable")
        if web_search is not None and not callable(web_search):
            raise ValueError("web_search must be callable")
        if web_answerer is not None and not callable(web_answerer):
            raise ValueError("web_answerer must be callable")
        if type(max_sessions) is not int or max_sessions < 1:
            raise ValueError("max_sessions must be positive")
        if type(max_turns) is not int or max_turns < 1:
            raise ValueError("max_turns must be positive")
        if type(max_sessions_per_owner) is not int or max_sessions_per_owner < 1:
            raise ValueError("max_sessions_per_owner must be positive")
        self._service = service
        self._general_generator = general_generator
        self._reformulator = reformulator
        # Reading deposited files is a tool available only when BOTH a store and
        # a reader are configured (opt-in), so it never silently activates.
        self._attachment_store = attachment_store
        self._attachment_answerer = attachment_answerer
        self._web_search = web_search
        self._web_answerer = web_answerer
        self._sessions: dict[str, _Session] = {}
        self._lock = Lock()
        self._max_sessions = max_sessions
        self._max_turns = max_turns
        self._max_sessions_per_owner = max_sessions_per_owner

    @property
    def _attachments_enabled(self) -> bool:
        return self._attachment_store is not None and self._attachment_answerer is not None

    @property
    def _websearch_enabled(self) -> bool:
        return self._web_search is not None and self._web_answerer is not None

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
            standalone_question: str | None = None,
            allow_general_fallback: bool = False,
            attachment_id: str | None = None) -> ConversationReply:
        if (type(mode) is not str or mode not in {"documents", "general", "auto", "attachment", "websearch"}
                or (mode == "general" and self._general_generator is None)
                or (mode == "attachment" and not self._attachments_enabled)
                or (mode == "websearch" and not self._websearch_enabled)
                or type(question) is not str or not question.strip()
                or len(question) > 4000):
            raise ValueError("invalid conversation request")
        if type(follow_up) is not bool:
            raise ValueError("follow_up must be boolean")
        if follow_up and mode not in {"documents", "auto"}:
            raise ValueError("follow_up is only valid in documentary modes")
        if standalone_question is not None and (
            mode not in {"documents", "auto"} or not follow_up
            or type(standalone_question) is not str
            or not standalone_question.strip() or len(standalone_question) > 4000
        ):
            raise ValueError("standalone_question requires a valid follow-up")
        if type(allow_general_fallback) is not bool:
            raise ValueError("allow_general_fallback must be boolean")
        if allow_general_fallback and mode != "auto":
            raise ValueError("allow_general_fallback is only valid in auto mode")
        if mode == "attachment":
            if type(attachment_id) is not str or not attachment_id:
                raise ValueError("attachment mode requires an attachment_id")
        elif attachment_id is not None:
            raise ValueError("attachment_id is only valid in attachment mode")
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
                session = _Session(owner, mode)
                self._sessions[conversation_id] = session
                created = True
            else:
                if type(conversation_id) is not str:
                    raise ValueError("conversation_id must be a string")
                session = self._sessions.get(conversation_id)
                if session is None or session.owner != owner:
                    raise ConversationNotFound()
                if session.mode != mode:
                    raise ValueError("conversation mode cannot change")
            # Reservation under the same lock as eviction. A waiter for the
            # per-session lock is still active and cannot disappear meanwhile.
            session.active += 1
        try:
            with session.lock:
                if len(session.questions) >= self._max_turns:
                    raise ConversationCapacityError()
                if follow_up and not session.questions:
                    raise ValueError("follow-up requires a prior turn")
                response, reply_retrieval_question, resolved_mode, web_sources = self._answer_turn(
                    question.strip(), mode, context,
                    prior=tuple(session.questions), follow_up=follow_up,
                    standalone_question=standalone_question,
                    allow_general_fallback=allow_general_fallback,
                    attachment_id=attachment_id)
                session.questions.append(question.strip())
                session.last_used = monotonic()
                return ConversationReply(
                    conversation_id, mode, len(session.questions), response,
                    reply_retrieval_question, resolved_mode, web_sources)
        except BaseException:
            if created:
                with self._lock:
                    self._sessions.pop(conversation_id, None)
            raise
        finally:
            with self._lock:
                session.active -= 1

    def answer_stateless(self, question: str, *, context: AuthorizationContext,
                         mode: str,
                         allow_general_fallback: bool = False) -> "StatelessReply":
        """One-shot answer with NO stored session (for the OpenAI shim).

        Same ACL-bound routing as a single turn, but it never creates or
        persists a conversation, so a stateless external UI cannot exhaust the
        session budget. No follow-up, no history injection, no concatenation.
        """
        if (type(mode) is not str or mode not in {"documents", "general", "auto"}
                or (mode == "general" and self._general_generator is None)
                or type(question) is not str or not question.strip()
                or len(question) > 4000):
            raise ValueError("invalid conversation request")
        if type(allow_general_fallback) is not bool:
            raise ValueError("allow_general_fallback must be boolean")
        if allow_general_fallback and mode != "auto":
            raise ValueError("allow_general_fallback is only valid in auto mode")
        response, retrieval_question, resolved_mode, web_sources = self._answer_turn(
            question.strip(), mode, context, prior=(), follow_up=False,
            standalone_question=None, allow_general_fallback=allow_general_fallback)
        return StatelessReply(response, retrieval_question, resolved_mode, web_sources)

    def _answer_turn(self, user_question: str, mode: str,
                     context: AuthorizationContext, *, prior: tuple[str, ...],
                     follow_up: bool, standalone_question: str | None,
                     allow_general_fallback: bool, attachment_id: str | None = None):
        """Compute one turn's answer; holds no session state.

        Returns (response, reply_retrieval_question, resolved_mode, web_sources).
        A previous question is NEVER auto-concatenated into the query (foreign
        terms dilute the score and cause false abstentions): the retrieval query
        is the explicit standalone question, else an opt-in MEASURED reformulation
        of a follow-up, else the raw turn.
        """
        reply_retrieval_question: str | None = None
        web_sources: tuple | None = None
        if mode == "attachment":
            response = self._attachment_answer(attachment_id, user_question, context)
            resolved_mode = "attachment"
        elif mode == "websearch":
            response, web_sources = self._websearch_answer(user_question)
            resolved_mode = "websearch"
        elif mode in {"documents", "auto"}:
            if standalone_question is not None:
                retrieval_question = standalone_question.strip()
                response = self._service.answer(retrieval_question, context=context)
            elif follow_up and self._reformulator is not None:
                retrieval_question, response = self._measured_documents_answer(
                    prior, user_question, context)
            else:
                retrieval_question = user_question
                response = self._service.answer(user_question, context=context)
            # Auto routing is documents-first and fail-safe: an empty retrieval
            # stays a documentary abstention. It degrades to free chat ONLY on
            # explicit opt-in AND a configured general backend, and is then
            # labeled general (no citation), never disguised as documentary.
            if (mode == "auto" and response.abstained
                    and allow_general_fallback
                    and self._general_generator is not None):
                response = self._general_answer(user_question)
                resolved_mode = "general"
            else:
                resolved_mode = "documents"
                if retrieval_question != user_question:
                    reply_retrieval_question = retrieval_question
        else:
            # Explicit general mode has no document retrieval, history injection
            # or citations. It is not a G0 evaluation run.
            response = self._general_answer(user_question)
            resolved_mode = "general"
        return response, reply_retrieval_question, resolved_mode, web_sources

    def _websearch_answer(self, question: str):
        """Read-only web search then synthesize over the UNTRUSTED results.

        The gateway only queries the configured search endpoint and never fetches
        the returned URLs (no SSRF). Results are untrusted data: a forged [Sn] in
        the answer is rejected. Returns (AnswerResponse, web_sources) where
        web_sources is a tuple of {title, url}; the answer carries no document
        citation (web results are not indexed documents).
        """
        try:
            results = self._web_search(question)
        except GenerationError:
            raise
        except Exception as exc:
            raise GenerationError("web search failed") from exc
        if type(results) not in (tuple, list) or not results:
            # No results is a legitimate abstention, not free chat.
            return AnswerResponse(
                "Aucun résultat de recherche web pour cette question.", True, ()), ()
        try:
            answer = self._web_answerer(question, tuple(results))
        except GenerationError:
            raise
        except Exception as exc:
            raise GenerationError("web answerer failed") from exc
        if (type(answer) is not str or not answer.strip()
                or len(answer) > 16_384):
            raise GenerationError("web answer is invalid")
        if re.search(r"\[S\d+\]", answer):
            raise GenerationError("web answer has document citations")
        sources = tuple({"title": r.title, "url": r.url} for r in results)
        return AnswerResponse(answer.strip(), False, ()), sources

    def _attachment_answer(self, attachment_id: str, question: str,
                           context: AuthorizationContext) -> AnswerResponse:
        """Answer from a deposited file the CURRENT principal owns.

        The store returns the file only to its owner (foreign/unknown id ->
        AttachmentNotFound), so ACL is re-checked each turn. The content is
        untrusted: a forged documentary marker [Sn] in the answer is rejected,
        and the result carries no citation (an attachment is not a document).
        """
        _filename, content = self._attachment_store.read(attachment_id, context=context)
        try:
            answer = self._attachment_answerer(question, content)
        except GenerationError:
            raise
        except Exception as exc:
            raise GenerationError("attachment reader failed") from exc
        if (type(answer) is not str or not answer.strip()
                or len(answer) > 16_384):
            raise GenerationError("attachment response is invalid")
        if re.search(r"\[S\d+\]", answer):
            raise GenerationError("attachment response has document citations")
        return AnswerResponse(answer.strip(), False, ())

    def _general_answer(self, question: str) -> AnswerResponse:
        """Explicit free chat: no retrieval, history, citation or identity.

        A provider failure becomes a backend failure without leaking detail; a
        forged documentary marker like [S1] is rejected. Shared by explicit
        general mode and the auto-router's opt-in fallback.
        """
        try:
            answer = self._general_generator(question)
        except GenerationError:
            raise
        except Exception as exc:
            raise GenerationError("general chat generator failed") from exc
        if (type(answer) is not str or not answer.strip()
                or len(answer) > 16_384):
            raise GenerationError("general chat response is invalid")
        if re.search(r"\[S\d+\]", answer):
            raise GenerationError("general chat response has document citations")
        return AnswerResponse(answer.strip(), False, ())

    def _measured_documents_answer(self, prior: tuple[str, ...],
                                   user_question: str, context):
        """Reformulate a follow-up, then MEASURE before trusting it.

        The reformulation is used only when it actually retrieves. If it
        abstains while the raw turn retrieves, the reformulation would have
        introduced a FALSE abstention, so the raw turn wins. When both abstain,
        the abstention is legitimate and the reformulation is kept. ACL is
        revalidated on every retrieval call through `context`.

        Caveat: this guards against false abstentions only. It cannot detect a
        reformulation that retrieves the WRONG document — that needs gold labels.
        """
        candidate = self._safe_reformulate(prior, user_question)
        if candidate is None:
            return user_question, self._service.answer(user_question, context=context)
        candidate_response = self._service.answer(candidate, context=context)
        if not candidate_response.abstained:
            return candidate, candidate_response
        raw_response = self._service.answer(user_question, context=context)
        if not raw_response.abstained:
            return user_question, raw_response
        return candidate, candidate_response

    def _safe_reformulate(self, prior: tuple[str, ...],
                          user_question: str) -> str | None:
        """Return a validated standalone question, or None to fall back.

        A misbehaving reformulator never crashes the turn and never degrades
        the query to empty/garbage: on any error or invalid output the caller
        falls back to the raw follow-up turn.
        """
        try:
            candidate = self._reformulator(prior, user_question)
        except Exception:
            return None
        if (type(candidate) is not str or not candidate.strip()
                or len(candidate) > 4000):
            return None
        return candidate.strip()
