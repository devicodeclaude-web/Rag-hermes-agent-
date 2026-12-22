from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass, replace
import hashlib
from threading import RLock
from typing import Any, Callable

from .acl import AuthorizationContext, Chunk
from .answering import (
    ABSTENTION_ANSWER, AnswerResponse, AnswerTrace, Citation, answer_from_evidence,
)
from .generator import GenerationError
from .ingestion import Document, chunk_document
from .reranker_scores import RerankerScoreError, ensure_finite_scores
from .retrieval import CanonicalAclSearch, LexicalRetriever, SearchResult

# Citation, AnswerResponse, AnswerTrace et answer_from_evidence vivent dans
# `rag_hermes.answering` : la voie G1 doit pouvoir rendre une reponse citee sans
# importer ce service (donc sans cycle quand le cablage inverse arrivera).
# Ils restent reexportes ici pour les appelants historiques.


class ImportEvidenceError(ValueError):
    """The configured chunker contradicted the source document (server fault)."""


@dataclass(frozen=True)
class ImportResult:
    document_id: str
    chunk_count: int


def _memory_document_snapshot(document: Document) -> tuple[Document, str]:
    """Freeze the facts used to authorize an in-memory import before chunking."""
    if type(document) is not Document:
        raise ValueError("document must be a plain Document")
    for name in ("document_id", "content", "tenant_id", "visibility", "owner_id", "source_uri", "state"):
        if type(getattr(document, name)) is not str:
            raise ValueError(f"document {name} must be a plain string")
    for name in ("classification", "doc_version", "acl_version"):
        if type(getattr(document, name)) is not int:
            raise ValueError(f"document {name} must be a plain integer")
    for name in ("allowed_groups", "allowed_users"):
        value = getattr(document, name)
        if type(value) is not tuple or any(type(item) is not str for item in value):
            raise ValueError(f"document {name} must be a tuple of plain strings")
    try:
        digest = hashlib.sha256(document.content.encode("utf-8")).hexdigest()
    except UnicodeEncodeError as exc:
        raise ValueError("document content is not valid UTF-8") from exc
    return replace(document), digest


def _validated_memory_chunks(document: Document, digest: str, chunks: list[Chunk]) -> list[Chunk]:
    """Do not let an injected chunker write fabricated evidence to the local index."""
    verified = []
    seen_ids: set[str] = set()
    fields = ("document_id", "tenant_id", "visibility", "owner_id", "source_uri",
              "classification", "doc_version", "acl_version", "allowed_groups", "allowed_users")
    for chunk in chunks:
        if type(chunk) is not Chunk:
            raise ImportEvidenceError("chunk must be a plain Chunk")
        if any(type(getattr(chunk, name)) is not type(getattr(document, name))
               or getattr(chunk, name) != getattr(document, name) for name in fields):
            raise ImportEvidenceError("chunk conflicts with its source document")
        if any(type(getattr(chunk, name)) is not tuple
               or any(type(item) is not str for item in getattr(chunk, name))
               for name in ("allowed_groups", "allowed_users")):
            raise ImportEvidenceError("chunk ACL must contain plain strings")
        if any(type(getattr(chunk, name)) is not str for name in
               ("chunk_id", "text", "source_sha", "content_hash", "section",
                "tokenizer_name", "tokenizer_revision")):
            raise ImportEvidenceError("chunk string fields must be plain strings")
        if any(type(getattr(chunk, name)) is not int for name in
               ("start_offset", "end_offset", "token_count")):
            raise ImportEvidenceError("chunk offsets and token count must be plain integers")
        if (not chunk.chunk_id or chunk.chunk_id in seen_ids
            or chunk.source_sha != digest
            or chunk.content_hash not in ("", digest)
            or not 0 <= chunk.start_offset < chunk.end_offset <= len(document.content)
            or document.content[chunk.start_offset:chunk.end_offset] != chunk.text):
            raise ImportEvidenceError("chunk text or provenance does not match its source document")
        # Chunk is frozen, but an injected callback can still use object.__setattr__.
        # Store a separate object so later callback mutations cannot alter evidence.
        verified.append(replace(chunk))
        seen_ids.add(chunk.chunk_id)
    return verified


class RagService:
    """Application service for the local MVP.

    Without a repository it keeps chunks in memory (lexical search). With a
    repository (e.g. QdrantChunkRepository) it persists chunks and delegates
    search, while keeping the same tenant/owner authorization guards.
    """

    def __init__(
        self,
        *,
        minimum_score: float = 0.2,
        repository: Any | None = None,
        generator: Callable[[str, tuple[Chunk, ...]], str] | None = None,
        reranker: Callable[[str, tuple[Chunk, ...]], list[float]] | None = None,
        chunker: Callable[[Document], list[Chunk]] = chunk_document,
        retrieval_k: int | None = None,
        top_k: int = 1,
        strict_citations: bool = False,
    ) -> None:
        if not 0.0 < minimum_score <= 1.0:
            raise ValueError("minimum_score must be between 0 and 1")
        if top_k < 1:
            raise ValueError("top_k must be positive")
        # retrieval_k is how many candidates are fetched before reranking; it
        # defaults to top_k (no widening) and can never be smaller than top_k.
        if retrieval_k is None:
            retrieval_k = top_k
        if retrieval_k < top_k:
            raise ValueError("retrieval_k must be >= top_k")
        if isinstance(repository, CanonicalAclSearch) and repository.minimum_score != minimum_score:
            raise ValueError("repository and service minimum_score must match")
        if not callable(chunker):
            raise ValueError("chunker must be callable")
        if type(strict_citations) is not bool:
            raise ValueError("strict_citations must be a boolean")
        self._minimum_score = minimum_score
        self._repository = repository
        self._generator = generator
        self._reranker = reranker
        self._chunker = chunker
        self._retrieval_k = retrieval_k
        self._top_k = top_k
        self._strict_citations = strict_citations
        self._chunks: list[Chunk] = []
        self._document_owners: dict[tuple[str, str], str] = {}
        # Memory mode only: ownership check, chunking and publication share a
        # linearization boundary with readers of the in-process snapshot.
        self._memory_lock = RLock()

    def import_document(
        self,
        document: Document,
        *,
        context: AuthorizationContext,
    ) -> ImportResult:
        # A tombstone is never ingestible, even with an injected chunker or
        # repository that does not enforce canonical document state itself.
        # Reject before any callback, owner mutation or index publication.
        if type(document.state) is not str or document.state != "active":
            raise ValueError("only an active document can be imported")
        if document.tenant_id != context.tenant_id:
            raise PermissionError("document tenant must match authorization context")
        if document.owner_id != context.user_id:
            raise PermissionError("only the document owner can import it")
        document_key = (document.tenant_id, document.document_id)
        guard = self._memory_lock if self._repository is None else nullcontext()
        with guard:
            existing_owner = self._document_owners.get(document_key)
            if existing_owner is not None and existing_owner != context.user_id:
                raise PermissionError("only the existing document owner can replace it")
            snapshot = digest = None
            if self._repository is None:
                snapshot, digest = _memory_document_snapshot(document)
            try:
                chunks = self._chunker(document)
            except (KeyError, TypeError, ValueError) as exc:
                if self._repository is None:
                    # Parsed input is valid; a broken injected chunker is a server fault.
                    raise ImportEvidenceError("chunker failed during import") from exc
                raise
            if self._repository is None and type(chunks) is not list:
                raise ImportEvidenceError("an import must carry a list of passages")
            if not chunks:
                if self._repository is None and snapshot is not None and snapshot.content.strip():
                    raise ImportEvidenceError("chunker produced no passages for a nonempty document")
                raise ValueError("an import must carry at least one passage")
            if self._repository is not None:
                result = self._repository.replace_document(document, chunks)
                self._document_owners[document_key] = document.owner_id
                return ImportResult(result.document_id, result.chunk_count)
            if snapshot is None or digest is None:
                raise RuntimeError("memory import snapshot is missing")
            chunks = _validated_memory_chunks(snapshot, digest, chunks)
            # Construct the complete replacement before a single publication.
            self._chunks = [
                chunk for chunk in self._chunks
                if not (
                    chunk.document_id == snapshot.document_id
                    and chunk.tenant_id == snapshot.tenant_id
                )
            ] + chunks
            self._document_owners[document_key] = snapshot.owner_id
            return ImportResult(snapshot.document_id, len(chunks))

    def _search(
        self, question: str, *, context: AuthorizationContext
    ) -> list[SearchResult]:
        fetch = self._retrieval_k if self._reranker is not None else self._top_k
        if self._repository is not None:
            return self._repository.search(question, context=context, limit=fetch)
        with self._memory_lock:
            snapshot = self._chunks
        return LexicalRetriever(snapshot).search(
            question,
            context=context,
            limit=fetch,
        )

    def answer(
        self,
        question: str,
        *,
        context: AuthorizationContext,
    ) -> AnswerResponse:
        return self.answer_with_trace(question, context=context).response

    def answer_with_trace(
        self,
        question: str,
        *,
        context: AuthorizationContext,
    ) -> AnswerTrace:
        """Answer through the normal path and expose evidence for evaluation."""
        if isinstance(self._repository, CanonicalAclSearch):
            # Hold the same local shared lease across retrieval, reranking and
            # generation. The write-through takes its exclusive counterpart
            # across canonical publication AND Qdrant replacement.
            with self._repository.read_guard():
                return self._answer_with_trace_in_guard(question, context=context)
        return self._answer_with_trace_in_guard(question, context=context)

    def _answer_with_trace_in_guard(
        self, question: str, *, context: AuthorizationContext
    ) -> AnswerTrace:
        results = self._search(question, context=context)
        if not results or not any(
            result.effective_threshold_score >= self._minimum_score
            for result in results
        ):
            response = AnswerResponse(
                answer=ABSTENTION_ANSWER,
                abstained=True,
                citations=(),
            )
            return AnswerTrace(response, (), ())
        # Only chunks at or above the minimum score become authorized evidence.
        evidence = tuple(
            result.chunk
            for result in results
            if result.effective_threshold_score >= self._minimum_score
        )
        # Optional reranking: rescore the authorized candidates with the
        # injected cross-encoder, then keep the best top_k. The reranker never
        # widens authorization — it only reorders already-authorized chunks.
        if self._reranker is not None:
            scores = self._reranker(question, evidence)
            if not isinstance(scores, list):
                # An injected reranker returning malformed output is a server-side
                # generation-component failure, not a client request error, so it
                # must fail closed as GenerationError (mapped to 502) rather than a
                # bare ValueError that the HTTP layer would report as a 400.
                raise GenerationError(
                    "reranker must return one score per candidate chunk"
                )
            # Même garde que le chemin G1 (`g1_reranking`) : compte exact,
            # nombres réels, scores FINIS. Un NaN rendrait le tri non
            # transitif et ±inf épinglerait un candidat en tête.
            try:
                finite_scores = ensure_finite_scores(scores, len(evidence))
            except RerankerScoreError as exc:
                raise GenerationError(
                    "reranker must return one finite score per candidate chunk"
                ) from exc
            ordered = sorted(
                range(len(evidence)),
                key=lambda index: (-finite_scores[index], evidence[index].chunk_id),
            )
            evidence = tuple(evidence[index] for index in ordered[: self._top_k])
        else:
            evidence = evidence[: self._top_k]
        # V1 reste permissif par défaut pour compatibilité ; l'opérateur peut
        # activer le refus strict des marqueurs hors fenêtre sans changer G1.
        return answer_from_evidence(
            question, evidence, generator=self._generator,
            strict_citations=self._strict_citations,
        )
