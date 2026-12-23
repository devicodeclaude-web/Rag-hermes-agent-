"""Exploratory paired generator benchmark on pinned human-154 public cases.

This is NOT G1 retrieval, a production verdict, or an independent holdout.
Answerable cases receive verified gold-span context; no-answer cases receive a
fixed lexical top-1 passage. The exact same windows are reused in both modes.
"""
from __future__ import annotations

from dataclasses import dataclass
from contextlib import ExitStack
import hashlib
import json
import math
import os
import re
import stat
from statistics import median
from time import perf_counter
from typing import Any, TextIO, cast
from pathlib import Path
from urllib.request import Request

from .acl import AuthorizationContext, Chunk
from .answering import _CITATION_MARKER_RE, answer_from_evidence
from .generator import (
    ABSTENTION_ANSWER, GenerationError, OpenAICompatibleGenerator, Transport,
    _default_transport, validate_endpoint,
)
from .ingestion import Document, chunk_document
from .retrieval import LexicalRetriever
from scripts.run_g1_campaign import (
    _check_human_154_cases, _evaluation_manifest, _load_cases,
)


@dataclass(frozen=True)
class BenchmarkCase:
    case_id: str
    question: str
    should_abstain: bool
    evidence: tuple[Chunk, ...]
    evidence_kind: str
    corpus_sha256: str
    dataset_sha256: str


def _span_chunk(document: Document, *, start: int, end: int, case_id: str) -> Chunk:
    text = document.content[start:end]
    return Chunk(
        chunk_id="oracle-" + case_id,
        document_id=document.document_id,
        text=text,
        tenant_id=document.tenant_id,
        visibility=document.visibility,
        allowed_groups=tuple(document.allowed_groups),
        allowed_users=tuple(document.allowed_users),
        owner_id=document.owner_id,
        classification=document.classification,
        doc_version=document.doc_version,
        source_sha=hashlib.sha256(document.content.encode("utf-8")).hexdigest(),
        source_uri=document.source_uri,
        start_offset=start,
        end_offset=end,
        acl_version=document.acl_version,
    )


def prepare_cases(dataset_bytes: bytes, corpus_bytes: bytes) -> tuple[BenchmarkCase, ...]:
    """Fail before any model request if the historical cases/corpus drift."""
    rows = _load_cases(dataset_bytes)
    _check_human_154_cases(rows)
    _evaluation_manifest(rows, corpus_bytes)
    documents: dict[str, Document] = {}
    for line in corpus_bytes.splitlines():
        if line.strip():
            row: dict[str, Any] = json.loads(line)
            document = Document(**row)
            if (document.visibility != "public" or document.tenant_id != "public"
                    or document.document_id in documents):
                raise ValueError("benchmark corpus must have unique public documents")
            documents[document.document_id] = document
    # One deterministic first passage per document keeps this CPU-only
    # distractor selection bounded; this is not production retrieval.
    chunks = [first[0] for document in documents.values()
              if (first := chunk_document(document))]
    if not chunks:
        raise ValueError("benchmark corpus has no passages")
    context = AuthorizationContext("public", "evaluator", (),
                                   max(document.classification for document in documents.values()))
    lexical = LexicalRetriever(chunks)
    dataset_sha = hashlib.sha256(dataset_bytes).hexdigest()
    corpus_sha = hashlib.sha256(corpus_bytes).hexdigest()
    cases = []
    for row in rows:
        case_id = row["case_id"]
        question = row["question"]
        should_abstain = row["should_abstain"]
        if type(question) is not str or not question or type(should_abstain) is not bool:
            raise ValueError("benchmark case has invalid question or abstention flag")
        spans = row["relevance_spans"]
        if should_abstain:
            if spans:
                raise ValueError("no-answer case has gold spans")
            hits = lexical.search(question, context=context, limit=1)
            if not hits:
                raise ValueError("no-answer case has no lexical evidence")
            evidence = (hits[0].chunk,)
            kind = "lexical_first_chunk_top1_no_answer"
        else:
            if type(spans) is not list or len(spans) != 1 or type(spans[0]) is not dict:
                raise ValueError("answerable case requires one verified gold span")
            span = spans[0]
            doc_id = span.get("document_id")
            document = documents.get(doc_id) if type(doc_id) is str else None
            start, end = span.get("start_char"), span.get("end_char")
            if (document is None or type(start) is not int or type(end) is not int
                    or not 0 <= start < end <= len(document.content)
                    or hashlib.sha256(document.content[start:end].encode("utf-8")).hexdigest()
                    != span.get("passage_sha256")):
                raise ValueError("benchmark gold span does not match pinned corpus")
            evidence = (_span_chunk(document, start=max(0, start - 200),
                                    end=min(len(document.content), end + 200),
                                    case_id=case_id),)
            kind = "gold_span_with_context"
        cases.append(BenchmarkCase(case_id, question, should_abstain, evidence,
                                   kind, corpus_sha, dataset_sha))
    return tuple(cases)


def strict_marker_window_count(cases: tuple[BenchmarkCase, ...]) -> int:
    """Count windows where the strict guard could reject an otherwise valid completion.

    The bundled legacy generator rejects missing/out-of-window markers before the
    strict guard; only an untrusted [Sn] in a cited source quote can differ for
    identical completions. A positive count is only an opportunity, not an
    identified effect (the server may return different completions).
    """
    return sum(any(_CITATION_MARKER_RE.search(chunk.text) is not None
                   for chunk in case.evidence) for case in cases)


def run_case(
    case: BenchmarkCase, *, strict: bool, base_url: str, model: str,
    api_key: str = "", transport: Transport = _default_transport,
) -> dict[str, object]:
    """One actual model request, preserving the raw completion before rejection."""
    if type(strict) is not bool:
        raise ValueError("strict must be boolean")
    raw: bytes | None = None

    def capture(request: Request, *, timeout: float) -> bytes:
        nonlocal raw
        data: bytes = transport(request, timeout=timeout)
        raw = data
        return data

    generator = OpenAICompatibleGenerator(
        base_url=base_url, model=model, api_key=api_key, transport=capture,
    )
    generation_succeeded = False

    def instrumented(question: str, evidence: tuple[Chunk, ...]) -> str:
        nonlocal generation_succeeded
        completion = generator(question, evidence)
        generation_succeeded = True
        return completion

    started = perf_counter()
    try:
        trace = answer_from_evidence(
            case.question, case.evidence, generator=instrumented, strict_citations=strict,
        )
    except GenerationError:
        status = "guard_rejected" if generation_succeeded else "generator_rejected"
        answer = None
        citations: list[str] = []
    else:
        status = "abstained" if trace.response.abstained else "answered"
        answer = trace.response.answer
        citations = [citation.document_id for citation in trace.response.citations]
    elapsed_ms = round((perf_counter() - started) * 1000, 3)
    try:
        if type(raw) is not bytes:
            raise ValueError("no raw model response")
        content = json.loads(raw.decode("utf-8"))["choices"][0]["message"]["content"]
        if type(content) is not str:
            raise ValueError("raw model content is not a string")
    except (UnicodeDecodeError, KeyError, IndexError, TypeError, ValueError) as exc:
        # A network/JSON failure must not be silently counted as an abstention
        # or a valid uncited response. An incomplete run gets NO metrics.
        raise RuntimeError("benchmark has no complete raw model content") from exc
    return {
        "case_id": case.case_id, "question": case.question,
        "should_abstain": case.should_abstain,
        "evidence_kind": case.evidence_kind,
        "evidence_document_id": case.evidence[0].document_id,
        "evidence_text": case.evidence[0].text,
        "raw_output": content, "status": status, "answer": answer,
        "cited_document_ids": citations, "latency_ms": elapsed_ms,
    }


_MARKER_RE = re.compile(r"\[S(\d+)\]")


def preflight_private_output(path: Path, *, repo_root: Path) -> None:
    """Check obvious mistakes before requests; descriptor open is authoritative."""
    if not path.is_absolute() or path.resolve(strict=False) != path:
        raise ValueError("output must be an absolute canonical path")
    if path.is_relative_to(repo_root.resolve(strict=True)):
        raise ValueError("raw model output must not be stored in the repository")
    current = path.parent
    while True:
        status = current.lstat()
        if stat.S_ISLNK(status.st_mode) or not stat.S_ISDIR(status.st_mode):
            raise ValueError("output directory must not contain symlinks")
        if current == current.parent:
            break
        current = current.parent
    parent_stat = path.parent.stat()
    if parent_stat.st_uid != os.geteuid() or parent_stat.st_mode & 0o077:
        raise ValueError("output directory must be accessible only to its owner")
    if path.exists() or path.is_symlink():
        raise ValueError("output already exists")


def open_private_output(path: Path, *, repo_root: Path) -> TextIO:
    preflight_private_output(path, repo_root=repo_root)
    directory_fd = _open_private_directory(path.parent, repo_root=repo_root)
    try:
        return _open_private_at(directory_fd, path.name)
    finally:
        os.close(directory_fd)


def _open_private_directory(directory: Path, *, repo_root: Path) -> int:
    """Descend from / via O_NOFOLLOW; never trust a checked path afterward."""
    if not directory.is_absolute() or directory.is_relative_to(repo_root.resolve(strict=True)):
        raise ValueError("private directory must be absolute and outside the repository")
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for component in directory.parts[1:]:
            if component in ("", ".", ".."):
                raise ValueError("private directory must be canonical")
            next_fd = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                              dir_fd=fd)
            os.close(fd)
            fd = next_fd
        info = os.fstat(fd)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise ValueError("private directory must be owned and accessible only by the caller")
        return fd
    except BaseException:
        os.close(fd)
        raise


def _open_private_at(directory_fd: int, name: str) -> TextIO:
    if not name or Path(name).name != name or name in (".", ".."):
        raise ValueError("invalid output filename")
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                 0o600, dir_fd=directory_fd)
    try:
        os.fchmod(fd, 0o600)
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("output is not a regular file")
        return os.fdopen(fd, "w", encoding="utf-8")
    except BaseException:
        os.close(fd)
        raise


def report_run(
    cases: tuple[BenchmarkCase, ...], records: list[dict[str, object]], *,
    strict: bool, model: str,
) -> dict[str, object]:
    """Report raw syntax separately from served answers and honest abstentions."""
    if not cases or len(cases) != len(records) or type(strict) is not bool:
        raise ValueError("benchmark run is incomplete or invalid")
    if len({case.case_id for case in cases}) != len(cases):
        raise ValueError("benchmark cases are not unique")
    if any((case.dataset_sha256, case.corpus_sha256)
           != (cases[0].dataset_sha256, cases[0].corpus_sha256) for case in cases):
        raise ValueError("benchmark cases do not share pinned corpus and dataset")
    raw_invalid = abstentions = false_abstentions = served_invalid = 0
    generator_rejections = guard_rejections = 0
    false_examples: list[dict[str, object]] = []
    latencies: list[float] = []
    for case, record in zip(cases, records):
        raw = record.get("raw_output")
        status = record.get("status")
        latency = record.get("latency_ms")
        numeric_latency = cast(float, latency)
        if (record.get("case_id") != case.case_id
                or record.get("question") != case.question
                or record.get("evidence_text") != case.evidence[0].text
                or type(raw) is not str
                or status not in ("answered", "abstained", "generator_rejected", "guard_rejected")
                or type(latency) not in (float, int)
                or not math.isfinite(numeric_latency) or numeric_latency < 0):
            raise ValueError("benchmark record does not match fixed case")
        latencies.append(float(numeric_latency))
        abstained_raw = raw.strip() == ABSTENTION_ANSWER
        if (status == "abstained") != abstained_raw and status not in (
                "generator_rejected", "guard_rejected"):
            raise ValueError("benchmark abstention disagrees with raw completion")
        markers = _MARKER_RE.findall(raw)
        allowed = {str(i) for i in range(1, len(case.evidence) + 1)}
        if not abstained_raw and (not markers or any(marker not in allowed for marker in markers)):
            raw_invalid += 1
        if status == "abstained":
            abstentions += 1
            if not case.should_abstain:
                false_abstentions += 1
                if len(false_examples) < 10:
                    false_examples.append({
                        "case_id": case.case_id,
                        "question": case.question,
                        "evidence_document_id": case.evidence[0].document_id,
                        "evidence_text": case.evidence[0].text,
                        "raw_output": raw,
                    })
        elif status == "generator_rejected":
            generator_rejections += 1
        elif status == "guard_rejected":
            guard_rejections += 1
        else:
            answer = record.get("answer")
            cited = _MARKER_RE.findall(answer) if type(answer) is str else []
            if not cited or any(marker not in allowed for marker in cited):
                served_invalid += 1
    n = len(cases)
    answerable = sum(not case.should_abstain for case in cases)
    if not answerable:
        raise ValueError("benchmark needs answerable questions")
    ordered = sorted(latencies)
    counts = {
        "total": n, "answerable": answerable,
        "raw_invalid_or_unsourced": raw_invalid,
        "served_invalid_or_unsourced": served_invalid,
        "abstentions": abstentions,
        "false_abstentions": false_abstentions,
        "generator_rejections": generator_rejections,
        "guard_rejections": guard_rejections,
    }
    return {
        "classification": "exploratory_oracle_window_not_g1_not_quality_eligible",
        "model_asserted": model, "model_identity_verified": False,
        "strict_citations": strict,
        "strict_marker_window_count": strict_marker_window_count(cases),
        "comparison_scope": "descriptive_only_no_causal_strict_effect_estimate",
        "dataset_sha256": cases[0].dataset_sha256,
        "corpus_sha256": cases[0].corpus_sha256,
        "counts": counts,
        "percent": {
            "raw_invalid_or_unsourced": round(100 * raw_invalid / n, 2),
            "served_invalid_or_unsourced": round(100 * served_invalid / n, 2),
            "abstentions": round(100 * abstentions / n, 2),
            "false_abstentions_on_answerable": round(100 * false_abstentions / answerable, 2),
            "generator_rejections": round(100 * generator_rejections / n, 2),
            "guard_rejections": round(100 * guard_rejections / n, 2),
        },
        "latency_ms": {
            "p50": round(float(median(ordered)), 3),
            "p95": round(ordered[math.ceil(0.95 * n) - 1], 3),
        },
        "examples_requested": 10,
        "examples_available": len(false_examples),
        "false_abstention_examples": false_examples,
    }


def run_pair(
    cases: tuple[BenchmarkCase, ...], *, base_url: str, model: str,
    output_dir: Path, repo_root: Path, api_key: str = "",
    transport: Transport = _default_transport,
) -> tuple[dict[str, object], dict[str, object]]:
    """Two complete runs, identical in-memory cases/model/settings except strict."""
    if not cases or not model:
        raise ValueError("benchmark needs cases and a model identifier")
    validate_endpoint(base_url, api_key)
    paths = (output_dir / "strict-off.jsonl", output_dir / "strict-on.jsonl")
    for path in paths:
        preflight_private_output(path, repo_root=repo_root)
    fingerprint = hashlib.sha256(json.dumps([
        [case.case_id, case.question, case.should_abstain,
         case.evidence_kind, case.evidence[0].document_id,
         hashlib.sha256(case.evidence[0].text.encode("utf-8")).hexdigest()]
        for case in cases
    ], ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()

    def write_event(stream: TextIO, kind: str, **fields: object) -> None:
        stream.write(json.dumps({"kind": kind, **fields}, ensure_ascii=False) + "\n")
        stream.flush()

    reports = []
    with ExitStack() as stack:
        directory_fd = _open_private_directory(output_dir, repo_root=repo_root)
        stack.callback(os.close, directory_fd)
        streams = [stack.enter_context(_open_private_at(directory_fd, path.name))
                   for path in paths]
        for strict, stream in zip((False, True), streams):
            write_event(stream, "header", complete=False, strict_citations=strict,
                        model_asserted=model, model_identity_verified=False,
                        dataset_sha256=cases[0].dataset_sha256,
                        corpus_sha256=cases[0].corpus_sha256,
                        case_window_order_sha256=fingerprint,
                        generation_settings={"temperature": 0, "max_tokens": 512},
                        classification="exploratory_oracle_window_not_g1_not_quality_eligible")
            records = []
            for case in cases:
                record = run_case(case, strict=strict, base_url=base_url,
                                  model=model, api_key=api_key, transport=transport)
                records.append(record)
                write_event(stream, "case", record=record)
            report = report_run(cases, records, strict=strict, model=model)
            write_event(stream, "complete", report=report,
                        case_window_order_sha256=fingerprint)
            os.fsync(stream.fileno())
            reports.append(report)
    return reports[0], reports[1]
