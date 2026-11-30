"""Opt-in offline reingestion driver; not wired to any service or endpoint.

Drives :class:`OriginalIngestionCoordinator` over a batch of operator-trusted
documents into a freshly provisioned generation. It adds ONLY orchestration
guards: batch validation, a cooperative refusal of a silent duplicate reimport,
and fail-closed propagation. All canonical/document/Qdrant safety lives in the
coordinator, registry and repository it calls.

It establishes NEITHER the documents' authenticity NOR the generation receipt's
independent custody — both remain operator obligations. The trusted documents
must come from a source independent of the index; never rebuild them from
Qdrant payloads. An :class:`OriginalIngestionUncertain` from any document means
that document's Qdrant state is ambiguous: the driver stops at once, never
retries, and leaves later documents untouched for the operator to reconcile.
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping

from .ingestion import Document
from .ingestion_events import IngestionIntentReference
from .original_ingestion import OriginalIngestionCoordinator


def migrate_documents(
    coordinator: OriginalIngestionCoordinator,
    documents: Iterable[Any],
    *,
    generation: Mapping[str, Any],
    receipt_bytes: bytes,
    approved_sha256: str,
) -> tuple[IngestionIntentReference, ...]:
    """Reingest each trusted document into the fresh generation, fail-closed."""
    if type(coordinator) is not OriginalIngestionCoordinator:
        raise ValueError("exact original-ingestion coordinator required")
    registry = coordinator._registry
    chunker = coordinator._chunker

    # Materialise once: a one-shot generator must not silently yield nothing on
    # a second pass, and the whole batch is validated before any write.
    batch = list(documents)
    if not batch:
        raise ValueError("no trusted documents to reingest")

    # Phase 1 — validate the ENTIRE batch before touching Qdrant or canonical
    # state: a bad entry, a duplicate, or an already-active document must not
    # leave a half-migrated generation. The canonical authority keys by
    # document_id alone, so dedupe and the already-active check both use it
    # (two tenants sharing a document_id are a duplicate here).
    #
    # The already-active check is ADVISORY on a cooperative single host and
    # covers only ACTIVE documents: a line left `pending_ingestion` by a prior
    # run that stopped on OriginalIngestionUncertain reads as absent here, and
    # the coordinator (holding the canonical+document leases, appending a new
    # line, never a retroactive confirmation) is what actually handles it. It
    # is not a concurrency guarantee.
    seen: set[str] = set()
    for document in batch:
        if type(document) is not Document:
            raise ValueError("each migration entry must be an exact Document")
        if document.document_id in seen:
            raise ValueError("duplicate document_id in migration batch")
        seen.add(document.document_id)
        if registry.source(document.document_id) is not None:
            raise ValueError(
                "document already active in the canonical registry; a reingest "
                "would append a duplicate line — reconcile before migrating"
            )

    # Phase 2 — drive the coordinator per document. A failure here is inherently
    # per-document (each document is its own atomic canonical line); an
    # OriginalIngestionUncertain propagates unchanged, stopping the batch with
    # no retry and leaving later documents untouched.
    results: list[IngestionIntentReference] = []
    for document in batch:
        chunks = chunker(document)
        results.append(coordinator.ingest(
            document, chunks, generation=generation,
            receipt_bytes=receipt_bytes, approved_sha256=approved_sha256,
        ))
    return tuple(results)
