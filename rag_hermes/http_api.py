from __future__ import annotations

from dataclasses import asdict
import json
import re
from typing import Any, Callable, Iterable

from .acl import AuthorizationContext
from .attachments import (
    AttachmentCapacityError, AttachmentInvalid, AttachmentNotFound, AttachmentStore,
)
from .auth import AuthenticationError
from .conversation import (
    ConversationBusy, ConversationCapacityError, ConversationNotFound, ConversationService,
)
from .generator import GenerationError
from .ingestion import Document
from .openai_shim import ShimError, chat_completion, error_body
from .qdrant_write_lock import DocumentWriteLockTimeout
from .write_approval import (
    WriteAlreadyResolved, WriteApprovalGate, WriteCapacityError, WriteExecutionError,
    WriteInvalid, WriteNotFound,
)
from .reranker_budget import RerankerBudgetExceeded
from .retrieval import CanonicalAclError
from .service import ImportEvidenceError, RagService
from .web_ui import APP_JS, INDEX_HTML

_MAX_BODY_BYTES = 1_000_000
_TRUSTED_HOST_RE = re.compile(
    r"^(?:(?:localhost|127\.0\.0\.1)(?::\d{1,5})?|\[::1\](?::\d{1,5})?)$"
)

# A strict Content-Security-Policy is only possible because the UI JavaScript is
# served from /app.js (no inline <script>): script-src 'self' with no
# 'unsafe-inline'. default-src 'none' denies everything not explicitly allowed.
_CSP = (
    "default-src 'none'; "
    "script-src 'self'; "
    "style-src 'unsafe-inline'; "
    "connect-src 'self'; "
    "img-src 'self'; "
    "base-uri 'none'; "
    "form-action 'none'; "
    "frame-ancestors 'none'"
)
# Baseline security headers applied to EVERY response (HTML, JS and JSON).
_SECURITY_HEADERS: tuple[tuple[str, str], ...] = (
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "no-referrer"),
    ("Cross-Origin-Opener-Policy", "same-origin"),
    ("Cross-Origin-Resource-Policy", "same-origin"),
    ("Content-Security-Policy", _CSP),
)


def _object(value: Any, field: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{field} must be a JSON object")
    return value


def _string(value: Any, field: str, *, preserve: bool = False) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    return value if preserve else value.strip()


def _integer(value: Any, field: str, *, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise ValueError(f"{field} must be an integer >= {minimum}")
    return value


def _string_list(value: Any, field: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ValueError(f"{field} must be a JSON array")
    return tuple(_string(item, field) for item in value)


def _document(raw: Any, context: AuthorizationContext) -> Document:
    value = _object(raw, "document")
    visibility = _string(value["visibility"], "document.visibility")
    if visibility not in {"public", "private"}:
        raise ValueError("document.visibility must be public or private")
    # tenant_id et owner_id ne sont JAMAIS pris dans le corps : ils sont fixés
    # par le principal authentifié. Un client ne peut pas se déclarer d'un autre
    # tenant ni s'attribuer un document au nom d'un autre utilisateur.
    return Document(
        document_id=_string(value["document_id"], "document.document_id"),
        content=_string(value["content"], "document.content", preserve=True),
        tenant_id=context.tenant_id,
        visibility=visibility,
        owner_id=context.user_id,
        allowed_groups=_string_list(
            value.get("allowed_groups", []), "document.allowed_groups"
        ),
        allowed_users=_string_list(
            value.get("allowed_users", []), "document.allowed_users"
        ),
        classification=_integer(
            value["classification"], "document.classification"
        ),
        doc_version=_integer(value["doc_version"], "document.doc_version", minimum=1),
        source_uri=_string(value["source_uri"], "document.source_uri"),
        acl_version=_integer(
            value.get("acl_version", 1), "document.acl_version", minimum=1
        ),
    )


def _json_response(
    start_response: Callable[..., Any],
    status: str,
    value: dict[str, Any],
    *,
    extra_headers: tuple[tuple[str, str], ...] = (),
) -> Iterable[bytes]:
    body = json.dumps(value, ensure_ascii=False).encode("utf-8")
    start_response(
        status,
        [
            ("Content-Type", "application/json; charset=utf-8"),
            ("Content-Length", str(len(body))),
            ("Cache-Control", "no-store"),
            *_SECURITY_HEADERS,
            *extra_headers,
        ],
    )
    return [body]


def _html_response(start_response: Callable[..., Any]) -> Iterable[bytes]:
    body = INDEX_HTML.encode("utf-8")
    start_response(
        "200 OK",
        [
            ("Content-Type", "text/html; charset=utf-8"),
            ("Content-Length", str(len(body))),
            ("Cache-Control", "no-store"),
            *_SECURITY_HEADERS,
        ],
    )
    return [body]


def _javascript_response(start_response: Callable[..., Any]) -> Iterable[bytes]:
    body = APP_JS.encode("utf-8")
    start_response(
        "200 OK",
        [
            ("Content-Type", "text/javascript; charset=utf-8"),
            ("Content-Length", str(len(body))),
            ("Cache-Control", "no-store"),
            *_SECURITY_HEADERS,
        ],
    )
    return [body]


def make_app(service: RagService, *, authenticator,
             general_generator: Callable[[str], str] | None = None,
             reformulator: Callable[[tuple[str, ...], str], str] | None = None,
             attachment_answerer: Callable[[str, str], str] | None = None,
             web_search: Callable[[str], tuple] | None = None,
             web_answerer: Callable[[str, tuple], str] | None = None,
             write_executor: Callable[[str, dict], dict] | None = None,
             allowed_write_actions=None):
    """Construit l'application WSGI.

    `authenticator` doit exposer `authenticate(environ) -> AuthorizationContext`
    et lever `AuthenticationError` si aucun jeton valide n'est présenté. Le
    contexte d'autorisation est TOUJOURS dérivé du jeton, jamais du corps.
    """

    # The deposited-file tool (store + endpoints + mode) activates ONLY with an
    # attachment reader configured; otherwise it stays entirely off (404/invalid).
    attachment_store = AttachmentStore() if attachment_answerer is not None else None
    conversations = ConversationService(
        service, general_generator=general_generator, reformulator=reformulator,
        attachment_store=attachment_store, attachment_answerer=attachment_answerer,
        web_search=web_search, web_answerer=web_answerer)
    # Mutation capability is OFF by default: the two-phase write-approval gate
    # (and its endpoints) exist only when an executor is injected in code. It is
    # deliberately not env-flippable, to avoid accidentally enabling writes.
    write_gate = (WriteApprovalGate(write_executor, allowed_actions=allowed_write_actions)
                  if write_executor is not None else None)

    def app(environ: dict[str, Any], start_response: Callable[..., Any]):
        method = str(environ.get("REQUEST_METHOD", "GET")).upper()
        path = str(environ.get("PATH_INFO", "/"))
        host_header = str(environ.get("HTTP_HOST", "")).strip().lower()
        if not _TRUSTED_HOST_RE.fullmatch(host_header):
            return _json_response(
                start_response,
                "400 Bad Request",
                {"error": "invalid_host"},
            )
        if method == "GET" and path == "/":
            return _html_response(start_response)
        if path == "/app.js":
            if method != "GET":
                return _json_response(
                    start_response,
                    "405 Method Not Allowed",
                    {"error": "method_not_allowed"},
                    extra_headers=(("Allow", "GET"),),
                )
            return _javascript_response(start_response)
        api_paths = {"/api/documents", "/api/questions", "/api/conversations", "/api/conversations/close", "/v1/chat/completions"}
        if attachment_store is not None:
            api_paths |= {"/api/attachments", "/api/attachments/delete"}
        if write_gate is not None:
            api_paths |= {"/api/writes", "/api/writes/approve", "/api/writes/reject"}
        if path in api_paths and method != "POST":
            return _json_response(
                start_response,
                "405 Method Not Allowed",
                {"error": "method_not_allowed"},
                extra_headers=(("Allow", "POST"),),
            )
        if path not in api_paths:
            return _json_response(start_response, "404 Not Found", {"error": "not_found"})
        content_type = str(environ.get("CONTENT_TYPE", "")).split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            return _json_response(
                start_response,
                "415 Unsupported Media Type",
                {"error": "unsupported_media_type"},
            )

        # Identité dérivée côté serveur du jeton porteur. Un échec ici n'expose
        # jamais la raison précise (évite d'aider un attaquant à deviner).
        try:
            context = authenticator.authenticate(environ)
        except AuthenticationError:
            return _json_response(
                start_response,
                "401 Unauthorized",
                {"error": "unauthorized"},
                extra_headers=(("WWW-Authenticate", "Bearer"),),
            )

        try:
            length = int(environ.get("CONTENT_LENGTH") or 0)
            if length > _MAX_BODY_BYTES:
                return _json_response(
                    start_response,
                    "413 Payload Too Large",
                    {"error": "payload_too_large"},
                )
            if length < 1:
                raise ValueError("request body size is invalid")
            raw = environ["wsgi.input"].read(length)
            payload = json.loads(raw.decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("JSON body must be an object")

            if path == "/v1/chat/completions":
                # OpenAI-compatible seam for external UIs. Identity is already
                # derived from the bearer token above; the body never carries
                # identity. Errors render in OpenAI's {"error":{...}} shape.
                try:
                    completion = chat_completion(conversations, payload, context=context)
                    return _json_response(start_response, "200 OK", completion)
                except ShimError as exc:
                    return _json_response(
                        start_response, exc.http_status,
                        error_body(exc.message, exc.err_type))
                except GenerationError:
                    return _json_response(
                        start_response, "502 Bad Gateway",
                        error_body("generation backend failed", "api_error"))
                except CanonicalAclError:
                    return _json_response(
                        start_response, "503 Service Unavailable",
                        error_body("index unavailable", "api_error"))
                except PermissionError:
                    return _json_response(
                        start_response, "403 Forbidden",
                        error_body("forbidden", "permission_error"))
                except (KeyError, TypeError, ValueError, json.JSONDecodeError):
                    return _json_response(
                        start_response, "400 Bad Request",
                        error_body("invalid request", "invalid_request_error"))

            if path == "/api/documents":
                result = service.import_document(
                    _document(payload["document"], context),
                    context=context,
                )
                return _json_response(start_response, "201 Created", asdict(result))

            if path == "/api/conversations/close":
                conversations.close(payload["conversation_id"], context=context)
                return _json_response(start_response, "200 OK", {"closed": True})
            if path == "/api/attachments":
                attachment = attachment_store.add(
                    _string(payload["filename"], "filename"),
                    _string(payload["content"], "content", preserve=True),
                    context=context)
                return _json_response(start_response, "201 Created", asdict(attachment))
            if path == "/api/attachments/delete":
                attachment_store.delete(payload["attachment_id"], context=context)
                return _json_response(start_response, "200 OK", {"deleted": True})
            if path == "/api/writes":
                proposed = write_gate.propose(
                    payload["action_name"], payload.get("params", {}), context=context)
                return _json_response(start_response, "201 Created", asdict(proposed))
            if path == "/api/writes/approve":
                applied = write_gate.approve(payload["action_id"], context=context)
                return _json_response(start_response, "200 OK", asdict(applied))
            if path == "/api/writes/reject":
                rejected = write_gate.reject(payload["action_id"], context=context)
                return _json_response(start_response, "200 OK", asdict(rejected))
            if path == "/api/conversations":
                result = conversations.ask(
                    payload["question"], context=context, mode=payload["mode"],
                    conversation_id=payload.get("conversation_id"),
                    follow_up=payload.get("follow_up", False),
                    standalone_question=payload.get("standalone_question"),
                    allow_general_fallback=payload.get("allow_general_fallback", False),
                    attachment_id=payload.get("attachment_id"),
                )
                return _json_response(start_response, "200 OK", asdict(result))
            question = _string(payload["question"], "question")
            result = service.answer(question, context=context)
            return _json_response(start_response, "200 OK", asdict(result))
        except (ConversationNotFound, AttachmentNotFound, WriteNotFound):
            return _json_response(start_response, "404 Not Found", {"error": "not_found"})
        except ConversationBusy:
            return _json_response(start_response, "409 Conflict", {"error": "conversation_busy"})
        except WriteAlreadyResolved:
            return _json_response(start_response, "409 Conflict", {"error": "write_already_resolved"})
        except WriteExecutionError:
            return _json_response(start_response, "502 Bad Gateway", {"error": "write_failed"})
        except ConversationCapacityError:
            return _json_response(start_response, "429 Too Many Requests", {"error": "conversation_limit"})
        except AttachmentCapacityError:
            return _json_response(start_response, "429 Too Many Requests", {"error": "attachment_limit"})
        except WriteCapacityError:
            return _json_response(start_response, "429 Too Many Requests", {"error": "write_limit"})
        except AttachmentInvalid:
            return _json_response(start_response, "400 Bad Request", {"error": "invalid_attachment"})
        except WriteInvalid:
            return _json_response(start_response, "400 Bad Request", {"error": "invalid_write"})
        except DocumentWriteLockTimeout:
            return _json_response(
                start_response,
                "503 Service Unavailable",
                {"error": "document_write_busy"},
                extra_headers=(("Retry-After", "1"),),
            )
        except GenerationError:
            return _json_response(
                start_response,
                "502 Bad Gateway",
                {"error": "generation_failed"},
            )
        except CanonicalAclError:
            # This is a stale/corrupt index or inconsistent canonical proof,
            # not a denied principal. It subclasses PermissionError, so this
            # branch must precede the ordinary 403 authorization handler.
            return _json_response(
                start_response,
                "503 Service Unavailable",
                {"error": "canonical_index_unavailable"},
            )
        except PermissionError:
            return _json_response(
                start_response,
                "403 Forbidden",
                {"error": "forbidden"},
            )
        except RerankerBudgetExceeded:
            # `RerankerBudgetExceeded` hérite de ValueError : sans cette clause
            # AVANT la famille ValueError, un dépassement de budget décidé par
            # le serveur (paire trop longue pour le cross-encodeur) serait rendu
            # « 400 invalid_request » et imputé au client.
            return _json_response(
                start_response,
                "502 Bad Gateway",
                {"error": "backend_error"},
            )
        except ImportEvidenceError:
            # Le chunker configuré a contredit le document source : panne du
            # composant serveur, jamais une requête client invalide.
            return _json_response(
                start_response,
                "502 Bad Gateway",
                {"error": "backend_error"},
            )
        except (KeyError, TypeError, ValueError, json.JSONDecodeError):
            return _json_response(
                start_response,
                "400 Bad Request",
                {"error": "invalid_request"},
            )
        except Exception:
            # Filet de sécurité : une panne imprévue (ex. RuntimeError « Qdrant
            # unavailable ») remontait à wsgiref, qui rend un 500 HTML SANS
            # `_SECURITY_HEADERS` et peut publier la trace. Elle devient un 500
            # JSON muet et en-têté. On attrape `Exception`, jamais
            # `BaseException` : KeyboardInterrupt/SystemExit doivent remonter.
            return _json_response(
                start_response,
                "500 Internal Server Error",
                {"error": "internal_error"},
            )

    return app
