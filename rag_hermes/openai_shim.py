"""OpenAI-compatible /v1/chat/completions shim over the ACL-bound conversation API.

Lets an external UI (Open WebUI, LibreChat, ...) reach the backend WITHOUT
bypassing the API or ACL: identity ALWAYS comes from the bearer token (resolved
by the HTTP layer), never from the body; the shim exposes only answers with
citations through the conversation service, never raw index or document access.

Stateless by contract: the LAST user message is the question; earlier messages
are NOT concatenated (anti-dilution) and no conversation session is stored.
Streaming is not supported. Citations ride in a dedicated `rag` object, never
faked into the assistant text.
"""
from __future__ import annotations

from dataclasses import asdict
import secrets
import time

# Recognized model name -> (conversation mode, allow_general_fallback).
# Unknown/missing model defaults to the most constrained documentary mode.
_MODEL_MODES = {
    "rag-documents": ("documents", False),
    "rag-auto": ("auto", False),
    "rag-general": ("general", False),
}
_DEFAULT_MODEL = "rag-documents"
_DEFAULT_MODE = ("documents", False)


class ShimError(Exception):
    """Client-visible shim error carrying an OpenAI-style error type."""

    def __init__(self, http_status: str, message: str,
                 err_type: str = "invalid_request_error") -> None:
        super().__init__(message)
        self.http_status = http_status
        self.message = message
        self.err_type = err_type


def error_body(message: str, err_type: str = "invalid_request_error") -> dict:
    return {"error": {"message": message, "type": err_type, "code": None}}


def _resolve_mode(model) -> tuple[str, bool]:
    if model is None:
        return _DEFAULT_MODE
    if type(model) is not str:
        raise ShimError("400 Bad Request", "model must be a string")
    return _MODEL_MODES.get(model.strip(), _DEFAULT_MODE)


def _last_user_question(messages) -> str:
    if type(messages) is not list or not messages:
        raise ShimError("400 Bad Request", "messages must be a non-empty array")
    question = None
    for item in messages:
        if type(item) is not dict:
            raise ShimError("400 Bad Request", "each message must be an object")
        role = item.get("role")
        content = item.get("content")
        if type(role) is not str or type(content) is not str:
            raise ShimError("400 Bad Request", "message role and content must be strings")
        if role == "user":
            question = content
    if question is None or not question.strip():
        raise ShimError("400 Bad Request", "a user message is required")
    if len(question) > 4000:
        raise ShimError("400 Bad Request", "user message is too long")
    return question.strip()


def chat_completion(conversations, payload, *, context) -> dict:
    """Map one OpenAI chat-completions request to one stateless answer.

    `conversations.answer_stateless` raises ValueError for a bad request (e.g.
    general mode without a configured backend) and GenerationError for a backend
    failure; both propagate to the HTTP layer, which renders them as shim errors.
    """
    if type(payload) is not dict:
        raise ShimError("400 Bad Request", "request body must be an object")
    if payload.get("stream"):
        raise ShimError("400 Bad Request",
                        "streaming is not supported; set stream=false")
    model = payload.get("model")
    mode, allow_general_fallback = _resolve_mode(model)
    question = _last_user_question(payload.get("messages"))
    reply = conversations.answer_stateless(
        question, context=context, mode=mode,
        allow_general_fallback=allow_general_fallback)
    answer = reply.response
    model_label = model.strip() if type(model) is str and model.strip() else _DEFAULT_MODEL
    return {
        "id": "chatcmpl-" + secrets.token_hex(12),
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model_label,
        "choices": [{
            "index": 0,
            "message": {"role": "assistant", "content": answer.answer},
            "finish_reason": "stop",
        }],
        "rag": {
            "resolved_mode": reply.resolved_mode,
            "abstained": answer.abstained,
            "retrieval_question": reply.retrieval_question,
            "citations": [asdict(c) for c in answer.citations],
        },
    }
