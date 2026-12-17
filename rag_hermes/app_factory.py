from __future__ import annotations

from typing import Any, Callable, Mapping

from .closed_book import ClosedBookGenerator
from .canonical_registry import (
    CanonicalDocumentRegistry,
    wrap_repository_with_canonical_barrier,
)
from .generator import OpenAICompatibleGenerator, StructuredCitedGenerator
from .qdrant_preflight import verify_collection_ready
from .qdrant_identity import validate_service_tokens
from .qdrant_repository import QdrantChunkRepository
from .qdrant_rest import QdrantRestClient
from .qdrant_service_clients import QdrantRepositoryClients
from .service import RagService
from .token_chunking_profile import LockedTokenChunker

Embedder = Callable[[str], list[float]]

_DEFAULT_COLLECTION = "hermes_chunks_v1"
# `CanonicalAclSearch` refuse une fenêtre de scan > 128 : le vérifier à la
# construction plutôt qu'au milieu d'une requête.
_CANONICAL_SCAN_BUDGET = 128
_MINIMUM_SCORE = 0.2


def build_baseline_generator(
    *, env: Mapping[str, str]
) -> ClosedBookGenerator | None:
    """Build the closed-book (no-retrieval) baseline generator from env.

    Mirrors the RAG generator wiring: RAG_BASELINE_BASE_URL and
    RAG_BASELINE_MODEL are required together, RAG_BASELINE_API_KEY is optional.
    Returns None when no baseline endpoint is configured. The same network
    hardening as the RAG generator is enforced (loopback-only HTTP, HTTPS
    elsewhere, no credentials, visible-ASCII api_key).

    This is a SEPARATE campaign from RagService: the baseline answers without
    any retrieval, so it is never wired into RagService — callers drive it
    directly (e.g. the comparison harness).
    """
    base_url = env.get("RAG_BASELINE_BASE_URL", "").strip()
    model = env.get("RAG_BASELINE_MODEL", "").strip()
    if bool(base_url) != bool(model):
        raise ValueError(
            "baseline configuration requires both RAG_BASELINE_BASE_URL "
            "and RAG_BASELINE_MODEL"
        )
    if not base_url:
        return None
    return ClosedBookGenerator(
        base_url=base_url,
        model=model,
        api_key=env.get("RAG_BASELINE_API_KEY", ""),
    )


def build_service(
    *,
    env: Mapping[str, str],
    embed: Embedder | None = None,
    tokenizer: Any = None,
) -> RagService:
    """Build a RagService.

    - Without RAG_QDRANT_URL: in-memory lexical backend (development default).
    - With RAG_QDRANT_URL: a Qdrant-backed service. An `embed` callable is then
      mandatory — this module never chooses an embedding model implicitly.
    """
    generator_url = env.get("RAG_GENERATOR_BASE_URL", "").strip()
    generator_model = env.get("RAG_GENERATOR_MODEL", "").strip()
    if bool(generator_url) != bool(generator_model):
        raise ValueError(
            "generator configuration requires both RAG_GENERATOR_BASE_URL "
            "and RAG_GENERATOR_MODEL"
        )

    top_k_raw = env.get("RAG_TOP_K", "").strip()
    if top_k_raw:
        try:
            top_k = int(top_k_raw)
        except ValueError as exc:
            raise ValueError("RAG_TOP_K must be a positive integer") from exc
        if top_k < 1:
            raise ValueError("RAG_TOP_K must be a positive integer")
    else:
        top_k = 1

    retrieval_k_raw = env.get("RAG_RETRIEVAL_K", "").strip()
    if retrieval_k_raw:
        try:
            retrieval_k = int(retrieval_k_raw)
        except ValueError as exc:
            raise ValueError("RAG_RETRIEVAL_K must be a positive integer") from exc
        if retrieval_k < 1:
            raise ValueError("RAG_RETRIEVAL_K must be a positive integer")
    else:
        retrieval_k = top_k

    strict_raw = env.get("RAG_STRICT_CITATIONS", "0")
    if strict_raw not in ("0", "1"):
        raise ValueError("RAG_STRICT_CITATIONS must be 0 or 1")
    strict_citations = strict_raw == "1"

    # Operator-only opt-in. The structured renderer must not run with the
    # permissive citation path, nor silently become an extractive fallback.
    generator_format = env.get("RAG_GENERATOR_FORMAT", "legacy")
    if generator_format not in ("legacy", "structured"):
        raise ValueError("RAG_GENERATOR_FORMAT must be legacy or structured")
    if generator_format == "structured" and (not generator_url or not strict_citations):
        raise ValueError(
            "RAG_GENERATOR_FORMAT=structured requires a configured generator "
            "and RAG_STRICT_CITATIONS=1"
        )
    generator_type = (
        StructuredCitedGenerator if generator_format == "structured"
        else OpenAICompatibleGenerator
    )
    generator = (
        generator_type(
            base_url=generator_url,
            model=generator_model,
            api_key=env.get("RAG_GENERATOR_API_KEY", ""),
        )
        if generator_url else None
    )

    qdrant_url = env.get("RAG_QDRANT_URL", "").strip()
    if not qdrant_url:
        return RagService(
            generator=generator, top_k=top_k, retrieval_k=retrieval_k,
            strict_citations=strict_citations,
        )

    if embed is None:
        embed_lock = env.get("RAG_EMBED_LOCK", "").strip()
        if embed_lock:
            # Explicit operator opt-in to the pinned BGE-M3 checkpoint. The
            # model is loaded lazily on first use, so build stays offline-safe.
            from .embedding import LockedBgeM3Embedder

            embed = LockedBgeM3Embedder(lock_path=embed_lock)
        else:
            raise ValueError(
                "RAG_QDRANT_URL is set but no embedding function was provided; "
                "refusing to start a Qdrant-backed service without embeddings "
                "(pass embed=..., or set RAG_EMBED_LOCK to a pinned model lock)"
            )

    collection = env.get("RAG_QDRANT_COLLECTION", _DEFAULT_COLLECTION).strip()
    if not collection:
        raise ValueError("RAG_QDRANT_COLLECTION must not be empty")

    # SEC-01 : l'index Qdrant ne peut pas être sa propre autorité ACL. Un
    # service adossé à Qdrant exige donc un registre documentaire canonique
    # local, alimenté par les imports authentifiés et interrogé après le
    # classement, avant toute preuve exposée au générateur.
    store_dir = env.get("RAG_CANONICAL_STORE", "").strip()
    if not store_dir:
        raise ValueError(
            "RAG_QDRANT_URL is set but RAG_CANONICAL_STORE is missing; refusing "
            "to start a Qdrant-backed service whose only ACL authority would be "
            "the index itself (set RAG_CANONICAL_STORE to an existing absolute "
            "directory holding the canonical document store)"
        )
    tokenizer_lock = env.get("RAG_TOKENIZER_LOCK", "").strip()
    tokenizer_file = env.get("RAG_TOKENIZER_FILE", "").strip()
    if not tokenizer_lock or not tokenizer_file:
        raise ValueError(
            "Qdrant requires RAG_TOKENIZER_LOCK and RAG_TOKENIZER_FILE: "
            "refusing the legacy word chunker on the V1 persistent path"
        )
    chunker = LockedTokenChunker(
        lock_path=tokenizer_lock, tokenizer_path=tokenizer_file,
        tokenizer=tokenizer,
    )
    registry = CanonicalDocumentRegistry(store_dir)
    if retrieval_k > _CANONICAL_SCAN_BUDGET:
        raise ValueError(
            "RAG_RETRIEVAL_K must not exceed the canonical scan budget "
            f"({_CANONICAL_SCAN_BUDGET})"
        )

    if env.get("RAG_QDRANT_API_KEY", "").strip():
        raise ValueError(
            "RAG_QDRANT_API_KEY is refused: the service must not hold a Qdrant "
            "admin key. Set RAG_QDRANT_QUERY_API_KEY and RAG_QDRANT_WRITE_API_KEY "
            "to collection-scoped JWTs instead"
        )
    query_key = env.get("RAG_QDRANT_QUERY_API_KEY", "").strip()
    write_key = env.get("RAG_QDRANT_WRITE_API_KEY", "").strip()
    # Two differing strings are not two privilege levels: the tokens are parsed
    # and refused unless Qdrant will read them as read-only and points-write on
    # THIS collection. Qdrant still enforces them; this only bounds what the
    # service is willing to carry.
    validate_service_tokens(
        query_key=query_key, write_key=write_key, collection=collection
    )
    read_client = QdrantRestClient(qdrant_url, api_key=query_key)
    write_client = QdrantRestClient(qdrant_url, api_key=write_key)
    schema = verify_collection_ready(read_client, collection)
    client = QdrantRepositoryClients(read_client, write_client)
    repository = QdrantChunkRepository(
        client,
        collection=collection,
        embed=embed,
        vector_size=schema["vector_size"],
        lock_dir=env.get("RAG_QDRANT_LOCK_DIR"),
    )
    return RagService(
        repository=wrap_repository_with_canonical_barrier(
            repository, registry, minimum_score=_MINIMUM_SCORE, chunker=chunker
        ),
        chunker=chunker,
        generator=generator,
        minimum_score=_MINIMUM_SCORE,
        top_k=top_k,
        retrieval_k=retrieval_k,
        strict_citations=strict_citations,
    )
