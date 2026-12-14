"""Opt-in follow-up reformulator: rewrites a follow-up into a standalone query.

It only rewrites using the prior turns of the SAME conversation; it never
retrieves documents, answers the question, or injects identity. The caller
(ConversationService) still MEASURES the result and falls back to the raw turn
if the reformulation would cause a false abstention, so a bad rewrite can only
be ignored, never silently degrade a documentary request.
"""
from __future__ import annotations

from http.client import HTTPException
import json
from urllib.request import Request

from .generator import (
    GenerationError, Transport, _MAX_RESPONSE_BYTES,
    _default_transport, validate_endpoint,
)

_MAX_QUESTION_CHARS = 512

_SYSTEM_PROMPT = (
    "Tu reformules une question de suivi en UNE seule question autonome, "
    "compréhensible sans l'historique. Utilise le contexte des tours précédents "
    "uniquement pour résoudre les références implicites (pronoms, « et ensuite », "
    "« celui-ci »). N'invente aucun fait, n'ajoute pas de détails absents, ne "
    "concatène pas les questions précédentes et ne réponds pas : renvoie "
    "seulement la question reformulée, sans préambule ni guillemets."
)


class FollowupReformulator:
    def __init__(self, *, base_url: str, model: str, api_key: str = "",
                 timeout: float = 60.0, transport: Transport = _default_transport) -> None:
        self._url = validate_endpoint(base_url, api_key)
        if type(model) is not str or not model.strip():
            raise ValueError("a reformulator model is required")
        self._model = model
        self._api_key = api_key
        self._timeout = timeout
        self._transport = transport

    def __call__(self, prior_questions: tuple[str, ...], follow_up: str) -> str:
        if type(follow_up) is not str or not follow_up.strip() or len(follow_up) > 4000:
            raise ValueError("invalid follow-up question")
        if type(prior_questions) not in (tuple, list) or not all(
            type(q) is str for q in prior_questions
        ):
            raise ValueError("prior questions must be strings")
        history = "\n".join(
            f"- {q.strip()}" for q in prior_questions if q.strip()
        ) or "(aucun)"
        user_content = (
            f"Tours précédents :\n{history}\n\n"
            f"Question de suivi : {follow_up.strip()}\n\n"
            "Question reformulée autonome :"
        )
        payload = {
            "model": self._model, "temperature": 0, "max_tokens": 256,
            "messages": [
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": user_content},
            ],
        }
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        try:
            encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        except UnicodeEncodeError as exc:
            raise GenerationError("reformulator question is invalid") from exc
        request = Request(self._url, data=encoded, headers=headers, method="POST")
        try:
            raw = self._transport(request, timeout=self._timeout)
        except (OSError, HTTPException) as exc:
            close = getattr(exc, "close", None)
            if callable(close):
                close()
            raise GenerationError("reformulator is unavailable") from exc
        if type(raw) is not bytes or len(raw) > _MAX_RESPONSE_BYTES:
            raise GenerationError("reformulator response is too large or invalid")
        try:
            response = json.loads(raw.decode("utf-8"))
            content = response["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError, ValueError, UnicodeDecodeError) as exc:
            raise GenerationError("reformulator response is malformed") from exc
        if type(content) is not str or not content.strip():
            raise GenerationError("reformulator response content is invalid")
        standalone = content.strip()
        if len(standalone) > _MAX_QUESTION_CHARS:
            raise GenerationError("reformulator response content is too large")
        return standalone
