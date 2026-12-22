"""One-shot G1 window bracketed by two Qdrant payload audits.

Two public entry points share one private engine: `run_audited_g1_candidate_window`
releases reranked candidates only, and `run_audited_g1_answer` additionally runs a
pilot cited-answer generation INSIDE the audited window (between the reranking and
the closing audit). Neither is a calibrated G1 receipt.

Neither audit freezes writes, checks vectors, or proves the query saw the same
snapshot. An empty candidate window is NOT an honest abstention verdict.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
import json
from pathlib import Path
from types import MappingProxyType

from .acl import AuthorizationContext, Chunk
from .acl_authority import CanonicalAclAuthority
from .canonical_snapshot import load_pinned_document_snapshot
from .g1_hybrid_candidates import CanonicalHybridCandidates
from .g1_reranking import RerankedCandidate, RerankedCandidateSource
from .index_integrity import AuditedIndexSession, IndexSnapshotReport
from .ingestion import Document
from .qdrant_repository import HybridCandidate, QdrantChunkRepository
from .qdrant_identity import validate_audit_tokens
from .qdrant_rest import QdrantAuditClient, QdrantRestClient
from .qdrant_store import chunk_to_point
from .redacted_repr import REDACTED, safe_count, safe_length
from .answering import AnswerResponse, AnswerTrace, Citation, answer_from_evidence
from .generator import GenerationError
from .evaluation import EvaluationReport
from .evaluation_runner import (
    CaseExecutionError,
    ContextFn,
    RetrievedChunk,
    run_audited_evaluation,
)


class G1ProvenanceError(ValueError):
    """A query/generator candidate diverged from the audited manifest."""


_GENERATION_FAILURE_MESSAGES = MappingProxyType({
    "generated answer resolved to zero valid citations": "zero_valid_citations",
    "generator response has invalid or missing citations": (
        "invalid_or_missing_citations"
    ),
    "generator response is missing citations": "generator_missing_citations",
    "generator response has out-of-window citations": (
        "generator_out_of_window_citations"
    ),
    "generated answer contains an invalid citation": "invalid_citation",
    "generator is unavailable": "generator_unavailable",
})
G1_FAILURE_CODES = frozenset({
    "empty_window", "other_generation_error",
    *_GENERATION_FAILURE_MESSAGES.values(),
})


def _failure_code(exc: GenerationError, candidates: Sequence[object]) -> str:
    """Classify fixed local messages only; never publish an exception's raw text.

    A component can raise a lookalike GenerationError, so this is diagnostic
    telemetry, not independent evidence that its reported cause is truthful.
    """
    if not candidates:
        return "empty_window"
    if type(exc) is not GenerationError or len(exc.args) != 1:
        return "other_generation_error"
    message = exc.args[0]
    if type(message) is not str:
        return "other_generation_error"
    return _GENERATION_FAILURE_MESSAGES.get(message, "other_generation_error")


@dataclass(frozen=True)
class G1AnswerRecord:
    """Per-case verbatim answer and citations captured during a bound campaign.

    `status` mirrors the scorer's terminal status: `answered` / `abstained` for
    cases the generator produced, `backend_error` for a case the campaign
    recorded as a technical failure (no answer text, no citations). The answer
    and citations are the material a blind human review needs; no offline metric
    scores their correctness. This dataclass is NOT an attestation.
    """

    case_id: str
    question: str
    status: str
    abstained: bool
    answer: str | None
    citations: tuple[Citation, ...]
    failure_code: str | None = None


def _audited_points(report: object) -> str:
    """Render an audit report's point count even when the report is forged.

    The exact type is checked before the attribute is read, and the attribute
    is read defensively: `object.__new__(IndexSnapshotReport)` passes the type
    check with no field set at all.
    """
    if type(report) is not IndexSnapshotReport:
        return REDACTED
    return safe_count(getattr(report, "point_count", None))


@dataclass(frozen=True)
class AuditedCandidateWindow:
    """Uncalibrated candidates, plus the two completed payload audit reports."""

    candidates: tuple[RerankedCandidate, ...]
    opening: IndexSnapshotReport
    closing: IndexSnapshotReport

    def __repr__(self) -> str:
        # Same representation policy as `AuditedG1Answer` and the divergence
        # plans, including their shared redaction helper: this window carries
        # the SAME authorized passages as the answer path, so an accidental
        # repr (log line, f-string, traceback) must not copy their text,
        # offsets or source digests. Every field is type-checked before being
        # interpolated, because this public dataclass can be rebuilt with
        # forged fields. Masking the repr is NOT a security boundary: the raw
        # attributes stay readable, and the elements keep their own revealing
        # reprs.
        return (
            "AuditedCandidateWindow("
            f"candidates={safe_length(getattr(self, 'candidates', None))}, "
            f"opening_points={_audited_points(getattr(self, 'opening', None))}, "
            f"closing_points={_audited_points(getattr(self, 'closing', None))})"
        )


@dataclass(frozen=True)
class AuditedG1Answer:
    """Pilot answer with structural citations; NOT a calibrated G1 receipt.

    `candidates` keeps the reranked window that produced the answer so a future
    receipt can reconstruct it. Like `AuditedCandidateWindow`, this dataclass is
    NOT an attestation: `object.__new__`, `dataclasses.replace`, `pickle` and
    `deepcopy` all rebuild it with arbitrary fields next to authentic-looking
    audit reports. Do not accept it as proof in a receipt without an
    independently recomputable digest over the trace and the manifest.
    """

    trace: AnswerTrace
    candidates: tuple[RerankedCandidate, ...]
    opening: IndexSnapshotReport
    closing: IndexSnapshotReport

    def __repr__(self) -> str:
        # Same representation policy as the divergence plans: an accidental
        # repr (log line, traceback) must not copy evidence or citation text.
        # The raw attributes stay available for controlled programmatic use.
        # Each field is type-checked before interpolation: this dataclass is
        # rebuildable with forged fields (see the class docstring), and a
        # hostile counter's `__format__` would otherwise print anything or
        # raise while a traceback is being formatted.
        trace = getattr(self, "trace", None)
        response = getattr(trace, "response", None) if type(trace) is AnswerTrace else None
        if type(response) is not AnswerResponse:
            # `AnswerTrace` is itself a dataclass, so an AUTHENTIC trace can
            # carry a forged `response`: `getattr(..., default)` only swallows
            # AttributeError, and a property raising anything else would put
            # its message — the passage — into the logged traceback.
            response = None
        abstained = getattr(response, "abstained", None)
        return (
            "AuditedG1Answer("
            f"abstained={abstained if type(abstained) is bool else REDACTED}, "
            f"citations={safe_length(getattr(response, 'citations', None))}, "
            f"candidates={safe_length(getattr(self, 'candidates', None))}, "
            f"opening_points={_audited_points(getattr(self, 'opening', None))}, "
            f"closing_points={_audited_points(getattr(self, 'closing', None))})"
        )


@dataclass(frozen=True)
class _AuditedG1Runtime:
    """One owned query path and the exact audit session that brackets it."""

    session: AuditedIndexSession
    stage: RerankedCandidateSource
    authority: CanonicalAclAuthority
    scoring_documents: Mapping[str, Mapping[str, object]] | None
    require_manifest_member: Callable[
        [HybridCandidate | RerankedCandidate], None
    ]


def _dense_only_disabled(_query: str) -> list[float]:
    raise ValueError("the audited G1 window requires a hybrid encoder")


def _build_audited_g1_runtime(
    *,
    base_url: str,
    collection: str,
    source_path: Path,
    expected_source_sha256: str,
    expected_manifest_sha256: str,
    chunker: Callable[[Document], list[Chunk]],
    embed_hybrid: Callable[[str], tuple[list[float], dict[str, float]]],
    reranker: object,
    tokenizer: object,
    audit_api_key: str,
    query_api_key: str,
    candidate_limit: int,
    top_k: int,
    max_length: int,
    batch_size: int,
    scoring_documents: Mapping[str, Mapping[str, object]] | None = None,
    stage_observer: Callable[[str, str, str, float], None] | None = None,
) -> _AuditedG1Runtime:
    """Build the query stage and its audit session from one owned configuration."""
    if type(base_url) is not str or not base_url.startswith(("http://", "https://")):
        raise ValueError("Qdrant base URL is required")
    if type(collection) is not str or not collection or collection != collection.strip():
        raise ValueError("one normalized Qdrant collection is required")
    if not callable(chunker) or not callable(embed_hybrid):
        raise ValueError("chunker and hybrid encoder are required")
    validate_audit_tokens(
        audit_key=audit_api_key, query_key=query_api_key, collection=collection
    )
    snapshot = load_pinned_document_snapshot(
        source_path, expected_sha256=expected_source_sha256,
    )
    frozen_scoring_documents = None
    if scoring_documents is not None:
        frozen: dict[str, Mapping[str, object]] = {}
        for document_id, scored in scoring_documents.items():
            canonical = snapshot.documents.get(document_id)
            if canonical is None:
                raise ValueError("scoring document is absent from pinned source")
            if (
                type(scored.get("content")) is not str
                or scored["content"] != canonical.content
                or type(scored.get("visibility")) is not str
                or scored["visibility"] != canonical.visibility
            ):
                raise ValueError("scoring document conflicts with pinned source")
            if "tenant_id" in scored and (
                type(scored["tenant_id"]) is not str
                or scored["tenant_id"] != canonical.tenant_id
            ):
                raise ValueError("scoring document conflicts with pinned source")
            frozen[document_id] = MappingProxyType({
                "content": canonical.content,
                "visibility": canonical.visibility,
                "tenant_id": canonical.tenant_id,
            })
        frozen_scoring_documents = MappingProxyType(frozen)
    expected_chunks = [
        chunk for document in snapshot.documents.values() for chunk in chunker(document)
    ]
    if not expected_chunks:
        raise ValueError("canonical source produced no chunks")
    audit_client = QdrantAuditClient(base_url, api_key=audit_api_key)
    query_client = QdrantRestClient(base_url, api_key=query_api_key)
    session = AuditedIndexSession(
        audit_client, collection, expected_chunks,
        expected_manifest_sha256=expected_manifest_sha256,
    )
    repository = QdrantChunkRepository(
        query_client, collection=collection, embed=_dense_only_disabled,
        embed_hybrid=embed_hybrid,
    )
    source = CanonicalHybridCandidates(
        repository, source_path, expected_sha256=expected_source_sha256,
    )
    manifest_points: dict[str, str] = {}
    for chunk in session.canonical_chunks:
        point = chunk_to_point(chunk, [1.0])
        if point["id"] in manifest_points:
            raise ValueError("duplicate point in canonical manifest")
        manifest_points[point["id"]] = json.dumps(
            point["payload"], sort_keys=True, allow_nan=False,
        )

    def require_manifest_member(
        candidate: HybridCandidate | RerankedCandidate,
    ) -> None:
        point = chunk_to_point(candidate.chunk, [1.0])
        payload = json.dumps(point["payload"], sort_keys=True, allow_nan=False)
        if manifest_points.get(point["id"]) != payload:
            raise G1ProvenanceError("observed candidate is not in audited manifest")

    stage = RerankedCandidateSource(
        source, reranker, tokenizer, candidate_limit=candidate_limit,
        top_k=top_k, max_length=max_length, batch_size=batch_size,
        candidate_guard=require_manifest_member,
        stage_observer=stage_observer,
    )
    return _AuditedG1Runtime(
        session, stage, snapshot.authority(), frozen_scoring_documents,
        require_manifest_member,
    )


def _candidate_identity(candidate: RerankedCandidate) -> str:
    point = chunk_to_point(candidate.chunk, [1.0])
    return json.dumps(
        {"id": point["id"], "payload": point["payload"]},
        sort_keys=True, allow_nan=False,
    )


def _snapshot_candidates(
    candidates: Sequence[RerankedCandidate],
    require_manifest_member: Callable[
        [HybridCandidate | RerankedCandidate], None
    ],
) -> tuple[RerankedCandidate, ...]:
    snapshots = []
    for candidate in candidates:
        require_manifest_member(candidate)
        snapshot = replace(candidate, chunk=replace(candidate.chunk))
        require_manifest_member(snapshot)
        snapshots.append(snapshot)
    return tuple(snapshots)


def _assert_candidates_unchanged(
    candidates: Sequence[RerankedCandidate],
    snapshots: Sequence[RerankedCandidate],
    require_manifest_member: Callable[
        [HybridCandidate | RerankedCandidate], None
    ],
) -> None:
    if len(candidates) != len(snapshots):
        raise G1ProvenanceError("generated evidence diverged from retrieved window")
    for candidate, snapshot in zip(candidates, snapshots):
        require_manifest_member(candidate)
        require_manifest_member(snapshot)
        if _candidate_identity(candidate) != _candidate_identity(snapshot):
            raise G1ProvenanceError(
                "generated evidence diverged from retrieved window"
            )


def _snapshot_answer_trace(
    question: str,
    candidates: Sequence[RerankedCandidate],
    snapshots: Sequence[RerankedCandidate],
    trace: AnswerTrace,
    require_manifest_member: Callable[
        [HybridCandidate | RerankedCandidate], None
    ],
) -> tuple[tuple[RerankedCandidate, ...], AnswerTrace]:
    """Publish only pre-generation copies of the exact retrieved candidates."""
    if type(trace) is not AnswerTrace:
        raise GenerationError("audited G1 answer path produced no answer trace")
    _assert_candidates_unchanged(
        candidates, snapshots, require_manifest_member,
    )
    answer_text = trace.response.answer
    rebuilt = answer_from_evidence(
        question, tuple(candidate.chunk for candidate in snapshots),
        generator=lambda _question, _evidence: answer_text,
        strict_citations=True,
    )
    return tuple(snapshots), rebuilt


def _run_audited_g1_window(
    *,
    base_url: str,
    collection: str,
    source_path: Path,
    expected_source_sha256: str,
    expected_manifest_sha256: str,
    chunker: Callable[[Document], list[Chunk]],
    embed_hybrid: Callable[[str], tuple[list[float], dict[str, float]]],
    reranker: object,
    tokenizer: object,
    question: str,
    context: AuthorizationContext,
    audit_api_key: str = "",
    query_api_key: str = "",
    candidate_limit: int = 20,
    top_k: int = 8,
    max_length: int = 512,
    batch_size: int = 1,
    answer_fn: Callable[[tuple[RerankedCandidate, ...]], AnswerTrace] | None = None,
) -> tuple[
    tuple[RerankedCandidate, ...], AnswerTrace | None,
    IndexSnapshotReport, IndexSnapshotReport,
]:
    """Shared engine of the two public entry points. PRIVATE on purpose.

    An answer callback on a PUBLIC signature would let any caller obtain both
    genuine audit reports around a fabricated answer while bypassing the
    pilot's own guards; each public wrapper below owns its guards and returns a
    single type.

    Order: schema preflight, opening audit, hybrid query, canonical barrier,
    manifest guard, reranking, THEN `answer_fn` when supplied, THEN the closing
    audit. The callback therefore sees the window BEFORE the closing audit has
    confirmed the index: nothing is released to the caller when that audit
    fails, but an injected generator will already have seen those passages.

    The two clients are constructed here from the SAME base URL and collection,
    but this is not a network identity proof (proxies and mutable indexes can
    change what they serve). The chunker and SHA pins must be approved by the
    operator independently, not computed from whichever index responds.

    The audit reader and the query client carry SEPARATE read-only credentials
    (`audit_api_key`, `query_api_key`): neither role writes, and keeping them
    distinct makes audit reads separable from user traffic server-side. Both
    may be empty only against an unauthenticated development instance.
    """
    runtime = _build_audited_g1_runtime(
        base_url=base_url, collection=collection, source_path=source_path,
        expected_source_sha256=expected_source_sha256,
        expected_manifest_sha256=expected_manifest_sha256, chunker=chunker,
        embed_hybrid=embed_hybrid, reranker=reranker, tokenizer=tokenizer,
        audit_api_key=audit_api_key, query_api_key=query_api_key,
        candidate_limit=candidate_limit, top_k=top_k,
        max_length=max_length, batch_size=batch_size,
    )
    opening = runtime.session.open()
    try:
        candidates = runtime.stage.candidates(question, context=context)
        snapshots = _snapshot_candidates(
            candidates, runtime.require_manifest_member,
        )
        trace = answer_fn(tuple(candidates)) if answer_fn is not None else None
        if trace is not None:
            # Snapshot BEFORE generation, then require the exact same retrieved
            # candidates afterwards. A generator may retain and mutate the
            # originals; only the pre-generation copies can be published.
            candidates, trace = _snapshot_answer_trace(
                question, candidates, snapshots, trace,
                runtime.require_manifest_member,
            )
        else:
            candidates = snapshots
        closing = runtime.session.close()
    except BaseException:
        # No second scroll on an abort or Ctrl-C, and no partial window escapes
        # to the CALLER (an `answer_fn` may already have seen it). The session
        # stays terminal: no retry can bless a later window with this audit.
        runtime.session.invalidate()
        raise
    return tuple(candidates), trace, opening, closing


def run_audited_g1_candidate_window(
    *,
    base_url: str,
    collection: str,
    source_path: Path,
    expected_source_sha256: str,
    expected_manifest_sha256: str,
    chunker: Callable[[Document], list[Chunk]],
    embed_hybrid: Callable[[str], tuple[list[float], dict[str, float]]],
    reranker: object,
    tokenizer: object,
    question: str,
    context: AuthorizationContext,
    audit_api_key: str = "",
    query_api_key: str = "",
    candidate_limit: int = 20,
    top_k: int = 8,
    max_length: int = 512,
    batch_size: int = 1,
) -> AuditedCandidateWindow:
    """Audit, retrieve and rerank, audit again, *then* release candidates.

    No answer, no citation and no abstention verdict: an empty window only
    means "no usable candidate in this bounded window".
    """
    candidates, _trace, opening, closing = _run_audited_g1_window(
        base_url=base_url, collection=collection, source_path=source_path,
        expected_source_sha256=expected_source_sha256,
        expected_manifest_sha256=expected_manifest_sha256, chunker=chunker,
        embed_hybrid=embed_hybrid, reranker=reranker, tokenizer=tokenizer,
        question=question, context=context, audit_api_key=audit_api_key,
        query_api_key=query_api_key, candidate_limit=candidate_limit,
        top_k=top_k, max_length=max_length, batch_size=batch_size,
    )
    return AuditedCandidateWindow(candidates, opening, closing)


def run_audited_g1_answer(
    *,
    base_url: str,
    collection: str,
    source_path: Path,
    expected_source_sha256: str,
    expected_manifest_sha256: str,
    chunker: Callable[[Document], list[Chunk]],
    embed_hybrid: Callable[[str], tuple[list[float], dict[str, float]]],
    reranker: object,
    tokenizer: object,
    question: str,
    context: AuthorizationContext,
    generator: Callable[[str, tuple[Chunk, ...]], str],
    audit_api_key: str = "",
    query_api_key: str = "",
    candidate_limit: int = 20,
    top_k: int = 8,
    max_length: int = 512,
    batch_size: int = 1,
) -> AuditedG1Answer:
    """CPU pilot: audit → canonical rerank → cited answer → closing audit.

    Never interpret an empty bounded candidate window as honest abstention.
    The generator's own abstention is not calibrated against a no-answer set.
    The generator runs BEFORE the closing audit, so it sees the passages even
    when that audit later refuses to release the answer.
    """
    if not callable(generator):
        raise ValueError("G1 answer generator must be callable")

    def answer(candidates: tuple[RerankedCandidate, ...]) -> AnswerTrace:
        return answer_from_evidence(
            question, tuple(candidate.chunk for candidate in candidates),
            generator=generator, strict_citations=True,
        )

    candidates, trace, opening, closing = _run_audited_g1_window(
        base_url=base_url, collection=collection, source_path=source_path,
        expected_source_sha256=expected_source_sha256,
        expected_manifest_sha256=expected_manifest_sha256, chunker=chunker,
        embed_hybrid=embed_hybrid, reranker=reranker, tokenizer=tokenizer,
        question=question, context=context, audit_api_key=audit_api_key,
        query_api_key=query_api_key, candidate_limit=candidate_limit, top_k=top_k,
        max_length=max_length, batch_size=batch_size, answer_fn=answer,
    )
    if type(trace) is not AnswerTrace:
        # Fail closed rather than assert: an `assert` disappears under
        # `python -O` and would let a non-answer escape typed as one.
        raise GenerationError("audited G1 answer path produced no answer trace")
    return AuditedG1Answer(trace, candidates, opening, closing)


def run_bound_audited_g1_campaign(
    *,
    base_url: str,
    collection: str,
    source_path: Path,
    expected_source_sha256: str,
    expected_manifest_sha256: str,
    chunker: Callable[[Document], list[Chunk]],
    embed_hybrid: Callable[[str], tuple[list[float], dict[str, float]]],
    reranker: object,
    tokenizer: object,
    generator: Callable[[str, tuple[Chunk, ...]], str],
    cases: Sequence[Mapping[str, object]],
    documents: Mapping[str, Mapping[str, object]],
    manifest: Mapping[str, object],
    context_for_case: ContextFn,
    k: int,
    audit_api_key: str = "",
    query_api_key: str = "",
    candidate_limit: int = 20,
    top_k: int = 8,
    max_length: int = 512,
    batch_size: int = 1,
) -> EvaluationReport:
    """Run one scored pilot through the exact query path bracketed by its audit.

    Unlike `run_audited_evaluation` with an arbitrary answer callback, this
    entry point owns the audit client, query client, collection, canonical
    source, hybrid stage, reranker and generator adapter. The opening audit
    therefore precedes every case and the closing audit must pass before the
    report escapes. This still does not freeze writes, verify vectors or create
    an execution receipt; it is a CPU-testable wiring proof, not a G1 result.

    Generation failures become terminal per-case statuses so the closing audit
    can still qualify the campaign, but injected components cannot emit the
    reserved `CaseExecutionError` themselves. ACL/provenance contradictions,
    transport, schema and harness failures abort the whole run, burn the session
    and publish no report: a query hit outside the audited manifest is not an ACL
    decision and must never be reduced to `acl_error`.
    """
    report, _records = run_bound_audited_g1_campaign_with_records(
        base_url=base_url, collection=collection, source_path=source_path,
        expected_source_sha256=expected_source_sha256,
        expected_manifest_sha256=expected_manifest_sha256, chunker=chunker,
        embed_hybrid=embed_hybrid, reranker=reranker, tokenizer=tokenizer,
        generator=generator, cases=cases, documents=documents, manifest=manifest,
        context_for_case=context_for_case, k=k, audit_api_key=audit_api_key,
        query_api_key=query_api_key, candidate_limit=candidate_limit,
        top_k=top_k, max_length=max_length, batch_size=batch_size,
    )
    return report


def run_bound_audited_g1_campaign_with_records(
    *,
    base_url: str,
    collection: str,
    source_path: Path,
    expected_source_sha256: str,
    expected_manifest_sha256: str,
    chunker: Callable[[Document], list[Chunk]],
    embed_hybrid: Callable[[str], tuple[list[float], dict[str, float]]],
    reranker: object,
    tokenizer: object,
    generator: Callable[[str, tuple[Chunk, ...]], str],
    cases: Sequence[Mapping[str, object]],
    documents: Mapping[str, Mapping[str, object]],
    manifest: Mapping[str, object],
    context_for_case: ContextFn,
    k: int,
    audit_api_key: str = "",
    query_api_key: str = "",
    candidate_limit: int = 20,
    top_k: int = 8,
    max_length: int = 512,
    batch_size: int = 1,
    stage_observer: Callable[[str, str, str, float], None] | None = None,
) -> tuple[EvaluationReport, tuple[G1AnswerRecord, ...]]:
    """Same bound campaign as `run_bound_audited_g1_campaign`, plus per-case records.

    The verbatim answer and citations of every answered/abstained case are
    captured for the mandatory blind human review and a future G1 receipt. A
    `backend_error` case gets a record with no answer and no citations. Records
    are ordered by the scorer's terminal-status order and only returned when the
    campaign completed (the closing audit passed); any provenance/ACL/harness
    divergence still aborts with no report and no records.
    """
    if not callable(generator):
        raise ValueError("G1 answer generator must be callable")
    runtime = _build_audited_g1_runtime(
        base_url=base_url, collection=collection, source_path=source_path,
        expected_source_sha256=expected_source_sha256,
        expected_manifest_sha256=expected_manifest_sha256, chunker=chunker,
        embed_hybrid=embed_hybrid, reranker=reranker, tokenizer=tokenizer,
        audit_api_key=audit_api_key, query_api_key=query_api_key,
        candidate_limit=candidate_limit, top_k=top_k,
        max_length=max_length, batch_size=batch_size,
        scoring_documents=documents,
        stage_observer=stage_observer,
    )
    answered_records: dict[str, G1AnswerRecord] = {}
    failure_codes: dict[str, str] = {}
    questions: dict[str, str] = {}

    def answer(
        question: str,
        _case: Mapping[str, object],
        context: AuthorizationContext,
    ) -> tuple[
        Sequence[RetrievedChunk], Sequence[RetrievedChunk], bool,
    ]:
        case_id = str(_case["case_id"])
        questions[case_id] = question
        try:
            candidates = runtime.stage.candidates(question, context=context)
        except CaseExecutionError as exc:
            raise RuntimeError(
                "G1 component raised reserved CaseExecutionError"
            ) from exc
        snapshots = _snapshot_candidates(
            candidates, runtime.require_manifest_member,
        )
        try:
            trace = answer_from_evidence(
                question, tuple(candidate.chunk for candidate in candidates),
                generator=generator, strict_citations=True,
            )
        except CaseExecutionError as exc:
            # This exception is reserved for this adapter. An injected model,
            # tokenizer or generator must not forge a trusted terminal status.
            _assert_candidates_unchanged(
                candidates, snapshots, runtime.require_manifest_member,
            )
            raise RuntimeError(
                "G1 component raised reserved CaseExecutionError"
            ) from exc
        except GenerationError as exc:
            # A generator must not hide a passage mutation behind an invalid
            # answer. Provenance wins over per-case backend classification.
            _assert_candidates_unchanged(
                candidates, snapshots, runtime.require_manifest_member,
            )
            failure_codes[case_id] = _failure_code(exc, candidates)
            raise CaseExecutionError(
                "backend_error", "generation backend failed"
            ) from exc
        _published, trace = _snapshot_answer_trace(
            question, candidates, snapshots, trace,
            runtime.require_manifest_member,
        )
        response = trace.response
        answered_records[case_id] = G1AnswerRecord(
            case_id=case_id, question=question,
            status="abstained" if response.abstained else "answered",
            abstained=response.abstained, answer=response.answer,
            citations=tuple(response.citations),
        )
        return (
            tuple(RetrievedChunk(chunk) for chunk in trace.retrieved_chunks),
            tuple(RetrievedChunk(chunk) for chunk in trace.cited_chunks),
            trace.response.abstained,
        )

    if runtime.scoring_documents is None:
        raise RuntimeError("bound G1 campaign requires pinned scoring documents")
    report = run_audited_evaluation(
        runtime.session, cases, runtime.scoring_documents, manifest, answer, k=k,
        context_for_case=context_for_case, authority=runtime.authority,
    )
    # Reconcile per-case records with the scorer's terminal statuses: a case the
    # closure recorded is answered/abstained; one it could not (backend_error)
    # gets a record with no answer and no citations. acl_error cannot occur on
    # this path (provenance/ACL divergences abort the whole run above).
    records: list[G1AnswerRecord] = []
    for case_id, status in report.terminal_statuses:
        record = answered_records.get(case_id)
        if record is None:
            record = G1AnswerRecord(
                case_id=case_id, question=questions.get(case_id, ""),
                status=status, abstained=False, answer=None, citations=(),
                failure_code=failure_codes.get(case_id),
            )
        records.append(record)
    return report, tuple(records)
