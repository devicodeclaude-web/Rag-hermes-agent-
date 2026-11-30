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
    # state: a bad or duplicated entry must not leave a half-migrated
    # generation. Dedupe on (tenant_id, document_id); the per-document active
    # check below covers same-id collisions across tenants.
    seen: set[tuple[str, str]] = set()
    for document in batch:
        if type(document) is not Document:
            raise ValueError("each migration entry must be an exact Document")
        key = (document.tenant_id, document.document_id)
        if key in seen:
            raise ValueError("duplicate (tenant, document) in migration batch")
        seen.add(key)

    # Phase 2 — drive the coordinator per document. The live-registry check is
    # ADVISORY on a cooperative single host (the coordinator holds the
    # canonical+document leases during the write itself); it only spares the
    # operator an obvious duplicate line, it is not a concurrency guarantee.
    results: list[IngestionIntentReference] = []
    for document in batch:
        if registry.source(document.document_id) is not None:
            raise ValueError(
                "document already active in the canonical registry; a reingest "
                "would append a duplicate line — reconcile before migrating"
            )
        chunks = chunker(document)
        # An OriginalIngestionUncertain here propagates unchanged: the batch
        # stops, no retry, later documents are never ingested.
        results.append(coordinator.ingest(
            document, chunks, generation=generation,
            receipt_bytes=receipt_bytes, approved_sha256=approved_sha256,
        ))
    return tuple(results)
