#!/usr/bin/env python3
"""Exploratory cited-generation pilot on fixed, public evidence windows.

This never queries Qdrant, measures retrieval, or produces a G1 receipt. The
recorded model answers require manual review; matching a citation is not proof
that a claim is supported. Requires an operator-provided model endpoint.
"""
from __future__ import annotations

from collections import Counter
import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
from typing import Callable

from rag_hermes.acl import Chunk
from rag_hermes.answering import answer_from_evidence
from rag_hermes.g1_audited_candidates import _failure_code
from rag_hermes.generator import (
    GenerationError, OpenAICompatibleGenerator, StructuredCitedGenerator,
    _default_transport,
)

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_FIXTURE = ROOT / "data/fixtures/g1-structured-window-pilot.json"
DEFAULT_CORPUS = ROOT / "data/generated/hermes_public_documents-human-154.jsonl"

class _CapturingTransport:
    """Keep only the model's text in memory, including text later rejected."""

    def __init__(self, transport: Callable[..., bytes]) -> None:
        self.transport = transport
        self.raw_model_output: str | None = None

    def __call__(self, request, *, timeout: float) -> bytes:
        self.raw_model_output = None
        raw = self.transport(request, timeout=timeout)
        if type(raw) is bytes and len(raw) <= 1_000_000:
            try:
                content = json.loads(raw.decode("utf-8"))["choices"][0]["message"]["content"]
            except (UnicodeDecodeError, ValueError, KeyError, IndexError, TypeError):
                pass
            else:
                if type(content) is str:
                    self.raw_model_output = content
        return raw

    def take(self) -> str | None:
        content, self.raw_model_output = self.raw_model_output, None
        return content

class _PilotGenerator:
    def __init__(self, generator: Callable, capture: _CapturingTransport) -> None:
        self.generator = generator
        self.capture = capture

    def __call__(self, question: str, evidence: tuple[Chunk, ...]) -> str:
        self.capture.take()  # A transport failure must not reuse the previous case.
        return self.generator(question, evidence)

    def take_raw_output(self) -> str | None:
        return self.capture.take()

def make_pilot_generator(generator_type, *, transport=_default_transport, **kwargs):
    capture = _CapturingTransport(transport)
    return _PilotGenerator(generator_type(transport=capture, **kwargs), capture)


def require_output_outside_repo(path: Path) -> Path:
    """Keep raw model answers out of the git working tree (including data/review)."""
    if not path.is_absolute():
        raise ValueError("pilot output requires an absolute path")
    if path.resolve().is_relative_to(ROOT.resolve()):
        raise ValueError("pilot output must be outside repository")
    return path


def _checked_parent_fd(path: Path) -> int:
    require_output_outside_repo(path)
    parent_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        mode = os.fstat(parent_fd)
        if mode.st_uid != os.geteuid() or stat.S_IMODE(mode.st_mode) & 0o077:
            raise ValueError("pilot output requires an owner-only private directory")
        actual_parent = Path(f"/proc/self/fd/{parent_fd}").resolve(strict=True)
        if (actual_parent.is_relative_to(ROOT.resolve())
                or actual_parent != path.parent.resolve(strict=True)):
            raise ValueError("pilot output must be outside repository")
        if any(os.stat(ancestor).st_mode & 0o022
               for ancestor in (actual_parent, *actual_parent.parents)):
            raise ValueError("pilot output has unsafe parent ancestry")
        return parent_fd
    except BaseException:
        os.close(parent_fd)
        raise


def write_private_result(path: Path, payload: bytes) -> None:
    """Create a new mode-0600 result under a private, non-symlink directory."""
    parent_fd = _checked_parent_fd(path)
    try:
        fd = os.open(
            path.name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600,
            dir_fd=parent_fd,
        )
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
    finally:
        os.close(parent_fd)


def run_pilot(
    fixture_path: Path,
    corpus_path: Path,
    generators: dict[str, Callable[[str, tuple[Chunk, ...]], str]],
    *,
    fixture_bytes: bytes | None = None,
) -> list[dict[str, object]]:
    """Use exactly the pinned excerpt per case, never raw Qdrant candidates."""
    if fixture_bytes is None:
        fixture_bytes = fixture_path.read_bytes()
    fixture = json.loads(fixture_bytes)
    corpus_bytes = corpus_path.read_bytes()
    if (fixture.get("scope") != "fixed_window_generation_only_not_retrieval_or_g1"
            or fixture.get("status") != "exploratory_llm_draft_not_quality_eligible"
            or fixture.get("corpus_sha256") != hashlib.sha256(corpus_bytes).hexdigest()):
        raise ValueError("pilot fixture or corpus identity mismatch")
    documents = {
        doc["document_id"]: doc
        for doc in (json.loads(line) for line in corpus_bytes.splitlines() if line.strip())
    }
    cases = fixture["cases"]
    if not cases or len({case["pilot_id"] for case in cases}) != len(cases):
        raise ValueError("pilot case identities are invalid")
    windows: list[tuple[dict, tuple[Chunk, ...]]] = []
    for case in cases:
        doc = documents.get(case["window_document_id"])
        excerpt = case["window_excerpt"]
        if (doc is None or doc["visibility"] != "public"
                or doc["tenant_id"] != "public" or not excerpt
                or excerpt not in doc["content"]
                or case["expected"] not in {"answered", "abstained"}):
            raise ValueError("pilot evidence window does not match public corpus")
        start = doc["content"].index(excerpt)
        window = (Chunk(
            chunk_id="fixed-window-" + case["pilot_id"],
            document_id=doc["document_id"], text=excerpt,
            tenant_id=doc["tenant_id"], visibility=doc["visibility"],
            owner_id=doc["owner_id"], allowed_groups=tuple(doc["allowed_groups"]),
            allowed_users=tuple(doc["allowed_users"]),
            classification=doc["classification"], doc_version=doc["doc_version"],
            source_sha=hashlib.sha256(doc["content"].encode("utf-8")).hexdigest(),
            source_uri=doc["source_uri"], start_offset=start,
            end_offset=start + len(excerpt),
        ),)
        windows.append((case, window))
    records: list[dict[str, object]] = []
    for generator_name, generator in generators.items():
        for case, evidence in windows:
            record: dict[str, object] = {
                "pilot_id": case["pilot_id"], "generator": generator_name,
                "expected": case["expected"], "status": "backend_error",
                "failure_code": None, "answer": None, "cited_document_ids": [],
                "raw_model_output": None,
            }
            try:
                trace = answer_from_evidence(
                    case["question"], evidence, generator=generator,
                    strict_citations=True,
                )
            except GenerationError as exc:
                # Local symptom code only, never raw model text or exception.
                record["failure_code"] = _failure_code(exc, evidence)
            else:
                record["status"] = "abstained" if trace.response.abstained else "answered"
                record["answer"] = trace.response.answer
                record["cited_document_ids"] = [c.document_id for c in trace.response.citations]
            take_raw = getattr(generator, "take_raw_output", None)
            if callable(take_raw):
                record["raw_model_output"] = take_raw()
            records.append(record)
    return records


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True, help="Trusted OpenAI-compatible endpoint")
    parser.add_argument("--model", required=True, help="Served model name, asserted by operator")
    parser.add_argument("--output", type=Path, required=True, help="New private JSON file; never overwritten")
    args = parser.parse_args(argv)
    parent_fd = _checked_parent_fd(args.output)
    try:
        try:
            os.stat(args.output.name, dir_fd=parent_fd, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise FileExistsError("pilot output already exists")
    finally:
        os.close(parent_fd)
    generators = {
        "legacy": make_pilot_generator(OpenAICompatibleGenerator,
            base_url=args.base_url, model=args.model,
            api_key=os.environ.get("RAG_GENERATOR_API_KEY", ""),
        ),
        "structured": make_pilot_generator(StructuredCitedGenerator,
            base_url=args.base_url, model=args.model,
            api_key=os.environ.get("RAG_GENERATOR_API_KEY", ""),
        ),
    }
    fixture_bytes = DEFAULT_FIXTURE.read_bytes()
    records = run_pilot(DEFAULT_FIXTURE, DEFAULT_CORPUS, generators, fixture_bytes=fixture_bytes)
    result = {
        "classification": "exploratory_fixed_window_not_g1_not_quality_eligible",
        "model_asserted": args.model,
        "fixture_sha256": hashlib.sha256(fixture_bytes).hexdigest(),
        "records": records,
    }
    payload = (json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
    write_private_result(args.output, payload)
    print(json.dumps({
        "classification": result["classification"],
        "counts": {name: dict(Counter(
            record["status"] for record in records if record["generator"] == name
        )) for name in generators},
        "output": str(args.output),
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
