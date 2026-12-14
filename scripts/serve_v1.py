#!/usr/bin/env python3
from __future__ import annotations

import argparse
import os
from pathlib import Path
import signal
import sys
from wsgiref.simple_server import make_server

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from rag_hermes.app_factory import build_service
from rag_hermes.auth import (
    generate_dev_authenticator,
    load_authenticator_from_file,
)
from rag_hermes.http_api import make_app
from rag_hermes.general_chat import GeneralChatGenerator
from rag_hermes.followup_reformulator import FollowupReformulator
from rag_hermes.attachment_reader import AttachmentReader
from rag_hermes.web_search import WebSearchClient
from rag_hermes.web_answerer import WebAnswerer


def build_general_generator(env):
    """Enable general chat only with an explicit endpoint AND model."""
    base_url = env.get("RAG_CHAT_BASE_URL", "").strip()
    model = env.get("RAG_CHAT_MODEL", "").strip()
    api_key = env.get("RAG_CHAT_API_KEY", "")
    if not base_url and not model and not api_key:
        return None
    if not base_url or not model:
        raise ValueError("RAG_CHAT_BASE_URL and RAG_CHAT_MODEL are required together")
    return GeneralChatGenerator(base_url=base_url, model=model, api_key=api_key)


def build_reformulator(env):
    """Enable the measured follow-up reformulator only when explicitly set.

    Uses its own RAG_REFORMULATOR_* endpoint/model; disabled by default so the
    follow-up path stays identical (explicit standalone question or raw turn)
    until an operator opts in.
    """
    base_url = env.get("RAG_REFORMULATOR_BASE_URL", "").strip()
    model = env.get("RAG_REFORMULATOR_MODEL", "").strip()
    api_key = env.get("RAG_REFORMULATOR_API_KEY", "")
    if not base_url and not model and not api_key:
        return None
    if not base_url or not model:
        raise ValueError(
            "RAG_REFORMULATOR_BASE_URL and RAG_REFORMULATOR_MODEL are required together")
    return FollowupReformulator(base_url=base_url, model=model, api_key=api_key)


def build_attachment_answerer(env):
    """Enable the deposited-file reading tool only when explicitly set.

    Uses its own RAG_ATTACHMENT_* endpoint/model; disabled by default so the
    attachment store, endpoints and mode stay entirely off until an operator
    opts in.
    """
    base_url = env.get("RAG_ATTACHMENT_BASE_URL", "").strip()
    model = env.get("RAG_ATTACHMENT_MODEL", "").strip()
    api_key = env.get("RAG_ATTACHMENT_API_KEY", "")
    if not base_url and not model and not api_key:
        return None
    if not base_url or not model:
        raise ValueError(
            "RAG_ATTACHMENT_BASE_URL and RAG_ATTACHMENT_MODEL are required together")
    return AttachmentReader(base_url=base_url, model=model, api_key=api_key)


def build_web_search(env):
    """Enable the read-only web-search gateway only when explicitly set.

    Requires a search endpoint (RAG_WEBSEARCH_*) AND a synthesizer model
    (RAG_WEB_ANSWERER_*); both groups must be complete and present together, else
    the web-search tool stays entirely off.
    """
    search_url = env.get("RAG_WEBSEARCH_BASE_URL", "").strip()
    search_key = env.get("RAG_WEBSEARCH_API_KEY", "")
    ans_url = env.get("RAG_WEB_ANSWERER_BASE_URL", "").strip()
    ans_model = env.get("RAG_WEB_ANSWERER_MODEL", "").strip()
    ans_key = env.get("RAG_WEB_ANSWERER_API_KEY", "")
    provided = any((search_url, search_key, ans_url, ans_model, ans_key))
    if not provided:
        return None, None
    if not search_url or not ans_url or not ans_model:
        raise ValueError(
            "RAG_WEBSEARCH_BASE_URL, RAG_WEB_ANSWERER_BASE_URL and "
            "RAG_WEB_ANSWERER_MODEL are required together")
    web_search = WebSearchClient(base_url=search_url, api_key=search_key)
    web_answerer = WebAnswerer(base_url=ans_url, model=ans_model, api_key=ans_key)
    return web_search, web_answerer


def validate_bind_host(value: str) -> str:
    host = value.strip().lower()
    if host not in {"127.0.0.1", "localhost"}:
        raise argparse.ArgumentTypeError("--host must be a loopback address")
    return host


def build_authenticator(env):
    """Résout l'authentificateur depuis l'environnement.

    - RAG_V1_PRINCIPALS_FILE défini : charge le registre de jetons (production
      locale / palier avant Keycloak). Aucun jeton de dev n'est imprimé.
    - sinon : génère un jeton de dev éphémère et l'imprime. Le serveur reste
      fail-closed (un jeton est toujours exigé), jamais d'accès anonyme.
    """
    principals_file = env.get("RAG_V1_PRINCIPALS_FILE", "").strip()
    if principals_file:
        return load_authenticator_from_file(principals_file)
    token, authenticator = generate_dev_authenticator()
    print(
        "Jeton de DEV (aucun RAG_V1_PRINCIPALS_FILE) — "
        f"Authorization: Bearer {token}",
        flush=True,
    )
    return authenticator


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Démarre la V1 locale du RAG Hermes en mémoire.",
    )
    parser.add_argument(
        "--host",
        type=validate_bind_host,
        default="127.0.0.1",
        help="adresse d'écoute locale (défaut : 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8080,
        help="port HTTP (défaut : 8080 ; 0 = port libre automatique)",
    )
    return parser.parse_args()


def _stop_on_signal(_signum, _frame) -> None:
    """Leave serve_forever cleanly when the process receives SIGTERM."""
    raise KeyboardInterrupt


def main() -> int:
    args = parse_args()
    if not 0 <= args.port <= 65535:
        raise SystemExit("--port doit être compris entre 0 et 65535")
    web_search, web_answerer = build_web_search(os.environ)
    app = make_app(
        build_service(env=os.environ),
        authenticator=build_authenticator(os.environ),
        general_generator=build_general_generator(os.environ),
        reformulator=build_reformulator(os.environ),
        attachment_answerer=build_attachment_answerer(os.environ),
        web_search=web_search,
        web_answerer=web_answerer,
    )
    with make_server(args.host, args.port, app) as server:
        backend = "Qdrant" if os.environ.get("RAG_QDRANT_URL", "").strip() else "mémoire"
        print(
            f"RAG Hermes V1 ({backend}) : http://{args.host}:{server.server_port}",
            flush=True,
        )
        previous_sigterm = signal.signal(signal.SIGTERM, _stop_on_signal)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nArrêt du serveur.", flush=True)
        finally:
            signal.signal(signal.SIGTERM, previous_sigterm)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
