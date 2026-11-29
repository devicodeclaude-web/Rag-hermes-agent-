"""Private opt-in original-ingestion confirmation; not wired to any service.

Receipt bytes and their approved digest MUST arrive from an external operator
custody channel. This code cannot establish that custody, provision date, or a
collection lifecycle freeze; an intent without confirmation is not success.
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping

from .canonical_registry import CanonicalDocumentRegistry
from .collection_generation import (
    CollectionGenerationObservation, match_operator_generation_receipt,
    observe_collection_generation,
)
from .ingestion import Document
from .ingestion_events import IngestionIntentReference
from .qdrant_repository import QdrantChunkRepository
from .token_chunking_profile import LockedTokenChunker


class OriginalIngestionUncertain(RuntimeError):
    """The intent persists; Qdrant may have applied a write. Do not retry."""


class OriginalIngestionCoordinator:
    """Single-host cooperative original-ingest path, deliberately opt-in."""

    def __init__(self, registry: CanonicalDocumentRegistry,
                 repository: QdrantChunkRepository, *,
                 chunker: LockedTokenChunker) -> None:
        if (type(registry) is not CanonicalDocumentRegistry
                or type(repository) is not QdrantChunkRepository
                or type(chunker) is not LockedTokenChunker):
            raise ValueError("exact registry, repository and verified chunker required")
        self._registry = registry
        self._repository = repository
        self._chunker = chunker

    def ingest(self, document: Document, chunks: Iterable[Any], *,
               generation: Mapping[str, Any], receipt_bytes: bytes,
               approved_sha256: str) -> IngestionIntentReference:
        """Confirm only the immediately adjacent, original Qdrant ingestion.

        The digest is a PIN provided by the operator, never calculated here as
        authority. An exception after the intent means uncertain Qdrant state;
        no automatic retry or retrospective confirmation exists.
        """
        if type(document) is not Document or type(generation) is not dict:
            raise ValueError("original document and generation are required")
        client = self._repository._client
        collection = self._repository._collection
        if generation.get("collection") != collection:
            raise ValueError("original physical collection mismatch")

        def verify_generation() -> CollectionGenerationObservation:
            original = match_operator_generation_receipt(
                client, receipt_bytes, approved_sha256=approved_sha256,
                intent_generation=generation,
            )
            observed = observe_collection_generation(client, collection, require_healthy=True)
            if observed != original:
                raise ValueError("collection generation or health changed")
            return original

        # Untrusted receipt bytes/digest must fail BEFORE canonical, document
        # lock-file creation, Qdrant write or intent publication.
        verify_generation()
        with self._registry.write_guard():
            with self._repository._document_write_lease(document.tenant_id, document.document_id):
                verify_generation()  # recheck under continuous canonical→document leases

                def confirm(fresh: Document, generated: list[Any]) -> None:
                    try:
                        self._repository._ingest_original_under_lease(fresh, generated)
                        verify_generation()  # final health + physical generation
                    except Exception as exc:
                        raise OriginalIngestionUncertain(
                            "original ingestion intent persists; Qdrant reconciliation required"
                        ) from exc

                return self._registry._register_original_ingestion(
                    document, chunks, chunker=self._chunker,
                    generation=generation, confirm_original=confirm,
                )
