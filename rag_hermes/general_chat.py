"""Opt-in general-chat adapter: no retrieval, documents, or G0 evaluation."""
from __future__ import annotations

from http.client import HTTPException
import json
from urllib.request import Request

from .generator import (
    GenerationError, Transport, _MAX_ANSWER_CHARS, _MAX_RESPONSE_BYTES,
    _default_transport, validate_endpoint,
)

_SYSTEM_PROMPT = (
    "Tu es un assistant de conversation générale. Tu n'as accès à aucun document "
    "ni outil dans ce mode. Ne prétends pas avoir consulté des sources privées "
    "et ne produis pas de marqueurs de citation documentaire [Sn]. "
    "Si la question nécessite les documents de l'utilisateur, indique que le "
    "mode documentaire doit être choisi explicitement."
)


class GeneralChatGenerator:
    def __init__(self, *, base_url: str, model: str, api_key: str = "",
                 timeout: float = 60.0, transport: Transport = _default_transport) -> None:
        self._url = validate_endpoint(base_url, api_key)
        if type(model) is not str or not model.strip():
            raise ValueError("a general-chat model is required")
        self._model = model
        self._api_key = api_key
        self._timeout = timeout
        self._transport = transport

    def __call__(self, question: str) -> str:
        if type(question) is not str or not question.strip() or len(question) > 4000:
            raise ValueError("invalid general-chat question")
        payload = {
            "model": self._model, "temperature": 0, "max_tokens": 512,
            "messages": [
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": question.strip()},
            ],
        }
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        try:
            encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        except UnicodeEncodeError as exc:
            raise GenerationError("general chat question is invalid") from exc
        request = Request(self._url, data=encoded, headers=headers, method="POST")
        try:
            raw = self._transport(request, timeout=self._timeout)
        except (OSError, HTTPException) as exc:
            close = getattr(exc, "close", None)
            if callable(close):
                close()
            raise GenerationError("general chat generator is unavailable") from exc
        if type(raw) is not bytes or len(raw) > _MAX_RESPONSE_BYTES:
            raise GenerationError("general chat response is too large or invalid")
        try:
            response = json.loads(raw.decode("utf-8"))
            content = response["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError, ValueError, UnicodeDecodeError) as exc:
            raise GenerationError("general chat response is malformed") from exc
        if type(content) is not str or not content.strip():
            raise GenerationError("general chat response content is invalid")
        answer = content.strip()
        if len(answer) > _MAX_ANSWER_CHARS:
            raise GenerationError("general chat response content is too large")
        return answer
