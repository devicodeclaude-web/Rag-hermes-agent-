"""CPU-only G1 eight-case diagnostic core; not a model launcher or quality receipt.

The bound executor must be the existing audited G1 path, not an arbitrary answer
callback in production. This module deliberately has no endpoint CLI: live model,
index and cost preflight remain NO-GO until separately implemented and reviewed.
"""
from __future__ import annotations

from collections import Counter
import json
import os
import re
import signal
import time
from urllib.error import HTTPError
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from rag_hermes.generator import GenerationError, OpenAICompatibleGenerator, _default_transport
from scripts.run_g1_structured_window_pilot import write_private_result, _checked_parent_fd

IDS = (
    "m-004-en", "m-004-fr", "m-007-en", "m-007-fr", "m-028-fr",
    "m-064-en", "m-077-en", "m-130-fr",
)
MAX_SECONDS = 1200
STATUSES = frozenset({"answered", "abstained", "backend_error"})
# Historical receipt pins are alignment checks, not independent provenance proof.
_BASELINE_PINS = {
    "manifest_sha256": "68df1a8b766134182d6901d4ce949ebc8d4990829533ba2c59fb8f7cedc07f29",
    "dataset_sha256": "4613e8b3b84fb7b24ad66cf01329f40d95934bec189fe7f6cddf1eb751c767d4",
    "source_sha256": "af0631abbffaab14b180abc4531497665a6104d6685328d6abbe53a565c53866",
}


def preflight_inputs(root: Path) -> dict[str, object]:
    """CPU local-byte alignment only; no model, index, GPU or network probe."""
    from scripts.run_g1_campaign import (
        _load_cases, _check_human_154_cases, _evaluation_manifest,
    )
    from rag_hermes.abstention_calibration import read_repository_snapshot

    manifest_path = root / "manifests/gpu/g1-human-154.json"
    manifest_bytes, manifest_att = read_repository_snapshot(root, manifest_path)
    if manifest_att["sha256"] != _BASELINE_PINS["manifest_sha256"]:
        raise ValueError("G1 manifest differs from pinned historical input")
    manifest = json.loads(manifest_bytes)
    if manifest.get("generator", {}).get("decoding") != {"temperature": 0, "max_tokens": 512}:
        raise ValueError("G1 decoding differs from the audited profile")
    source_paths = manifest["corpus"]["documents"]
    if type(source_paths) is not list or len(source_paths) != 1:
        raise ValueError("G1 requires one canonical corpus source")
    dataset_bytes, dataset_att = read_repository_snapshot(root, root / manifest["corpus"]["questions"])
    source_bytes, source_att = read_repository_snapshot(root, root / source_paths[0])
    for key, att in (("dataset_sha256", dataset_att), ("source_sha256", source_att)):
        if att["sha256"] != _BASELINE_PINS[key]:
            raise ValueError("G1 source inputs differ from pinned historical bytes")
    cases = _load_cases(dataset_bytes)
    _check_human_154_cases(cases)
    _evaluation_manifest(cases, source_bytes)
    protocol_bytes, protocol_att = read_repository_snapshot(
        root, root / manifest["protocol"]["evaluation_protocol"]
    )
    return {
        "cases": select_cases([case for case in cases if case.get("case_id") in IDS]),
        "pins": {**_BASELINE_PINS, "protocol_sha256": protocol_att["sha256"]},
        "historical_protocol_sha256": "02d363367f28af388a5327c9dc59ec6aa573580b38f289a83ad48af25f8aa781",
        "historical_index_sha256": "1bc022a3d07e7ce2273e087c8df79d8f41dab005174d6f7ada4c3e979d5d5849",
        "requested_model_revision": manifest["generator"]["revision"],
        "go_live": False, "served_checkpoint_verified": False,
        "index_available": False,
        "limitations": "Local alignment only; historical receipt cannot attest current served checkpoint or index",
    }


def select_cases(cases: Sequence[Mapping[str, object]]) -> tuple[Mapping[str, object], ...]:
    """Accept ONLY the eight unique predeclared IDs, not an arbitrary subset."""
    if len(cases) != len(IDS):
        raise ValueError("micro diagnostic requires exactly eight cases")
    by_id = {}
    for case in cases:
        case_id = case.get("case_id")
        if type(case_id) is not str or case_id not in IDS or case_id in by_id:
            raise ValueError("micro diagnostic case ID is not in the unique whitelist")
        by_id[case_id] = case
    if set(by_id) != set(IDS):
        raise ValueError("micro diagnostic case whitelist is incomplete")
    return tuple(by_id[case_id] for case_id in IDS)


def classify_transport(*, http_status: int | None = None, timed_out: bool = False,
                       raw: bytes | None = None, failure: bool = False,
                       evidence_count: int | None = None,
                       error_text: str | None = None) -> str:
    """Direct observations only. Never infer OOM/context/ACL from free-form text."""
    if type(http_status) is int and 100 <= http_status <= 599:
        return "HTTP"
    if timed_out:
        return "TIMEOUT"
    if raw is not None:
        try:
            value = json.loads(raw.decode("utf-8"))
            content = value["choices"][0]["message"]["content"]
        except (UnicodeDecodeError, ValueError, TypeError, KeyError, IndexError):
            return "DECODE"
        if failure and type(content) is str and type(evidence_count) is int:
            markers = re.findall(r"\[S(\d+)\]", content)
            if content.strip() and (not markers or any(
                marker not in {str(n) for n in range(1, evidence_count + 1)}
                for marker in markers
            )):
                return "CITATIONS"
    return "UNKNOWN"


def bind_audited_executor(**runtime: Any) -> Callable[
    [Sequence[Mapping[str, object]], Callable], Mapping[str, object]
]:
    """Bind the REAL audited G1 path as the micro executor (no arbitrary callback).

    The returned closure owns nothing but the two things the micro core supplies:
    the eight whitelisted cases and the call-bounded generator. Every security
    guarantee (opening/closing Qdrant audit, provenance snapshot, ACL barrier,
    reserved CaseExecutionError, honest report body) stays inside
    `execute_g1_campaign` / `run_bound_audited_g1_campaign_with_records`; this
    seam adds none and relaxes none. Binding does NOT attest a live index or a
    served checkpoint: with fake clients this proves wiring only.
    """
    if {"cases", "generator"} & set(runtime):
        raise ValueError("bound executor owns the micro cases and the generator")
    if "answer_fn" in runtime:
        raise ValueError("the audited G1 path takes no arbitrary answer callback")

    def execute(cases: Sequence[Mapping[str, object]],
                generator: Callable) -> Mapping[str, object]:
        from scripts.run_g1_campaign import execute_g1_campaign

        # Re-check the whitelist at the seam: the executor must not be reusable
        # with any other case set, even if the core is called incorrectly.
        return execute_g1_campaign(
            cases=select_cases(cases), generator=generator, **runtime,
        )

    return execute


def _reject_git_ancestry(path: Path) -> None:
    if not path.is_absolute():
        raise ValueError("micro diagnostic output needs an absolute path")
    parent = path.parent.resolve(strict=True)
    if any((ancestor / ".git").exists() or (ancestor / ".git").is_symlink()
           for ancestor in (parent, *parent.parents)):
        raise ValueError("micro diagnostic output must be outside every Git worktree")


def private_write(path: Path, payload: bytes) -> None:
    """Existing pilot's dirfd/O_EXCL/0600 guard plus all-worktree exclusion."""
    _reject_git_ancestry(path)
    write_private_result(path, payload)


_JOURNAL_KINDS = frozenset({"call", "run_complete"})


class PrivateJournal:
    """Append-only, fsynced, mode-0600 private JSONL journal outside every repo.

    Durability is the point: each record is written with a single `os.write` on
    an O_APPEND descriptor and fsynced BEFORE the caller continues, so a kill,
    a deadline abort or a crash keeps every record already acknowledged. The
    file holds PRIVATE material (raw HTTP bodies, questions); it is never a
    public artifact and never an attestation of model or index behaviour.
    """

    def __init__(self, path: Path) -> None:
        _reject_git_ancestry(path)
        parent_fd = _checked_parent_fd(path)
        try:
            self._fd = os.open(
                path.name,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_APPEND,
                0o600, dir_fd=parent_fd,
            )
            os.fsync(parent_fd)  # the directory entry must survive a crash too
        finally:
            os.close(parent_fd)
        self.path = path
        self._keys: set[tuple[str, str, int]] = set()
        self._closed = False

    def append(self, record: Mapping[str, object]) -> None:
        """Write one canonical JSON record and fsync it before returning."""
        if self._closed:
            raise ValueError("micro diagnostic journal is closed")
        if type(record) is not dict:
            raise ValueError("micro diagnostic journal takes a plain dict record")
        kind = record.get("kind")
        if kind not in _JOURNAL_KINDS:
            raise ValueError("micro diagnostic journal record has an unknown kind")
        case_id = record.get("case_id", "")
        call = record.get("call", 0)
        if kind == "call" and (type(case_id) is not str or not case_id
                               or type(call) is not int or call < 1):
            raise ValueError("journal call record needs a case_id and a call index")
        key = (str(kind), case_id if type(case_id) is str else "", call if type(call) is int else 0)
        if key in self._keys:
            raise ValueError("micro diagnostic journal refuses a duplicate record")
        payload = (json.dumps(dict(record), ensure_ascii=False, sort_keys=True,
                              allow_nan=False) + "\n").encode("utf-8")
        written = 0
        while written < len(payload):
            written += os.write(self._fd, payload[written:])
        os.fsync(self._fd)
        self._keys.add(key)

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            os.close(self._fd)


def read_private_journal(path: Path) -> dict[str, object]:
    """Replay an interrupted journal: keep acknowledged records, flag the rest.

    A partially written trailing line is dropped and reported, never parsed.
    Duplicated records fail closed: a replayed or concatenated journal cannot
    be reconciled with a per-case run, and its counts must not be trusted.
    """
    lines = path.read_bytes().split(b"\n")
    truncated_tail = lines[-1] != b""
    records: list[dict[str, object]] = []
    keys: set[tuple[str, str, int]] = set()
    for line in lines[:-1]:
        if not line.strip():
            continue
        try:
            record = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise ValueError("micro diagnostic journal has a corrupt record") from None
        if type(record) is not dict or record.get("kind") not in _JOURNAL_KINDS:
            raise ValueError("micro diagnostic journal has an unknown record")
        call = record.get("call")
        key = (str(record.get("kind")), str(record.get("case_id", "")),
               call if type(call) is int else 0)
        if key in keys:
            raise ValueError("micro diagnostic journal has duplicate records")
        keys.add(key)
        records.append(record)
    return {
        "records": records,
        "truncated_tail": truncated_tail,
        "complete": any(record.get("kind") == "run_complete" for record in records),
        "call_case_ids": [record.get("case_id") for record in records
                          if record.get("kind") == "call"],
    }


def summarize_private_journal(path: Path) -> dict[str, object]:
    """Public-safe recap of a journal: COUNTS ONLY, never an identifier or text.

    Lets an operator report an interrupted run (or resume from the records
    already written) without publishing a case ID, a question, an answer, a
    quote or a raw body. The counts describe locally observed transport facts;
    they are not a cause, not a model verdict and not a quality measurement.
    """
    state = read_private_journal(path)
    records = [record for record in state["records"] if record.get("kind") == "call"]
    codes = Counter(str(record.get("failure_code")) for record in records
                    if type(record.get("failure_code")) is str)
    statuses = Counter(str(record.get("http_status")) for record in records
                       if type(record.get("http_status")) is int)
    return {
        "call_count": len(records),
        "failed_count": sum(1 for record in records if record.get("failed") is True),
        "failure_codes": dict(codes),
        "http_statuses": dict(statuses),
        "complete": state["complete"],
        "truncated_tail": state["truncated_tail"],
        "limitations": (
            "Counts of locally observed transport facts; no cause, no quality verdict"
        ),
    }


class InstrumentedGenerator:
    """Legacy G1 generator, unchanged prompt/decoding, observed at HTTP seam.

    Its records are PRIVATE. A status message or exception text is not proof of
    context/OOM/ACL and is never copied into any diagnostic code.
    """

    def __init__(self, base_url: str, model: str, transport: Callable = _default_transport,
                 *, api_key: str = "", timeout: float = 60.0) -> None:
        self.observations: list[dict[str, object]] = []
        self._event: dict[str, object] = {}

        def observe(request, *, timeout):
            try:
                raw = transport(request, timeout=timeout)
            except HTTPError as exc:
                self._event["http_status"] = exc.code
                raise
            except TimeoutError:
                self._event["timed_out"] = True
                raise
            if type(raw) is bytes and len(raw) <= 1_000_000:
                self._event["raw"] = raw
            return raw

        self._generator = OpenAICompatibleGenerator(
            base_url=base_url, model=model, api_key=api_key,
            timeout=timeout, transport=observe,
        )

    def __call__(self, question, evidence):
        self._event = {}  # no stale response on a transport failure
        started = time.monotonic()
        failed = False
        citation_failure = False
        try:
            return self._generator(question, evidence)
        except GenerationError as exc:
            failed = True
            citation_failure = (
                type(exc) is GenerationError and len(exc.args) == 1
                and exc.args[0] in (
                    "generator response is missing citations",
                    "generator response has out-of-window citations",
                )
            )
            raise
        finally:
            event = self._event
            raw = event.get("raw")
            response = None
            if type(raw) is bytes:
                try:
                    response = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, ValueError):
                    pass
            usage = response.get("usage") if type(response) is dict else None
            if type(usage) is not dict:
                usage = None
            else:
                usage = {key: value for key in ("prompt_tokens", "completion_tokens", "total_tokens")
                         if type(value := usage.get(key)) is int and value >= 0}
            choices = response.get("choices") if type(response) is dict else None
            choice = choices[0] if type(choices) is list and choices and type(choices[0]) is dict else {}
            message = choice.get("message") if type(choice.get("message")) is dict else {}
            content = message.get("content") if type(message.get("content")) is str else None
            code = classify_transport(
                http_status=event.get("http_status"), timed_out=event.get("timed_out") is True,
                raw=raw if type(raw) is bytes else None, failure=citation_failure,
                evidence_count=len(evidence),
            )
            self.observations.append({
                "failure_code": code if failed else None,
                "http_status": event.get("http_status"),
                "seconds": time.monotonic() - started,
                "usage": usage,
                "finish_reason": choice.get("finish_reason") if type(choice.get("finish_reason")) is str else None,
                "raw_model_output": content,
                "raw_http": raw.decode("utf-8", errors="replace") if type(raw) is bytes else None,
            })


class _Deadline(BaseException):
    pass


def _observation(generator: object) -> dict[str, object]:
    """Copy the generator's own last PRIVATE observation, or declare it absent.

    A plain callable keeps no HTTP seam, so the journal records `null` codes
    rather than inventing one: absence of evidence is never a cause.
    """
    fields = ("failure_code", "http_status", "usage", "finish_reason",
              "raw_model_output", "raw_http")
    observations = getattr(generator, "observations", None)
    last = observations[-1] if type(observations) is list and observations else None
    if type(last) is not dict:
        return {field: None for field in fields}
    return {field: last.get(field) for field in fields}


def _deadline_handler(_signum, _frame):
    raise _Deadline()


def run_micro(cases: Sequence[Mapping[str, object]],
              execute: Callable[[Sequence[Mapping[str, object]], Callable], Mapping],
              generator: Callable, max_seconds: int,
              *, metadata: Mapping[str, object] | None = None,
              journal: "PrivateJournal | None" = None) -> dict[str, object]:
    """Single audited campaign, no retry; private body and strictly redacted summary.

    `execute` must be the executor bound to the REAL audited G1 path
    (`bind_audited_executor`); this function does not attest an injected
    executor. SIGALRM is a process-wide Unix wall deadline, intentionally
    aborting without a partial/public report on expiration. Run only on the
    main thread.

    With a `journal`, one fsynced private record is persisted per generator
    call BEFORE the strict citation rejection reaches the audited adapter, so
    an interrupted run keeps every acknowledged record. A journal that cannot
    persist aborts the run rather than yielding undiagnosable results.
    """
    selected = select_cases(cases)
    if type(max_seconds) is not int or not 1 <= max_seconds <= MAX_SECONDS:
        raise ValueError("micro diagnostic wall limit must be 1..1200 seconds")
    if not callable(execute) or not callable(generator):
        raise ValueError("bound executor and generator are required")
    if metadata is not None and type(metadata) is not dict:
        raise ValueError("metadata must be an explicit plain dict")
    if journal is not None and type(journal) is not PrivateJournal:
        raise ValueError("micro diagnostic journal must be a PrivateJournal")
    if signal.getsignal(signal.SIGALRM) != signal.SIG_DFL or signal.getitimer(signal.ITIMER_REAL)[0] > 0:
        raise ValueError("micro diagnostic requires an unused SIGALRM")
    calls = 0
    elapsed: list[dict[str, object]] = []
    start = time.monotonic()
    expected_questions = [case.get("question") for case in selected]
    if any(type(q) is not str or not q for q in expected_questions) or len(set(expected_questions)) != len(IDS):
        raise ValueError("micro diagnostic questions must be nonempty and unique")
    question_ids = {case["question"]: case["case_id"] for case in selected}
    consumed: set[str] = set()

    def bounded_generator(question, evidence):
        nonlocal calls
        if question not in expected_questions or question in consumed:
            raise RuntimeError("micro diagnostic repeated or unknown question")
        if calls >= len(IDS):
            raise RuntimeError("micro diagnostic model call cap reached")
        if time.monotonic() - start >= max_seconds:
            raise _Deadline()
        consumed.add(question)
        calls += 1  # count failed attempts too, before calling the transport
        began = time.monotonic()
        failed = True
        try:
            answer = generator(question, evidence)
            failed = False
            return answer
        finally:
            seconds = time.monotonic() - began
            case_id = question_ids[question]
            elapsed.append({"case_id": case_id, "call": calls, "seconds": seconds})
            if journal is not None:
                journal.append({"kind": "call", "case_id": case_id, "call": calls,
                                "seconds": seconds, "failed": failed,
                                **_observation(generator)})

    prior = signal.signal(signal.SIGALRM, _deadline_handler)
    signal.setitimer(signal.ITIMER_REAL, max_seconds)
    try:
        body = execute(selected, bounded_generator)
    except _Deadline:
        raise RuntimeError("micro diagnostic wall deadline exceeded") from None
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, prior)
    if type(body) is not dict:
        raise ValueError("bound executor returned no valid body")
    terminal = body.get("terminal_statuses")
    if type(terminal) is not list or len(terminal) != len(IDS):
        raise ValueError("micro diagnostic requires eight terminal statuses")
    if any(type(row) is not dict or row.get("case_id") != case_id
           or type(row.get("status")) is not str or row["status"] not in STATUSES
           for case_id, row in zip(IDS, terminal)):
        raise ValueError("micro diagnostic terminal statuses are not unique and ordered")
    # Never publish the bound report: it contains questions, answers and quotes.
    private = {"classification": "exploratory_G1_micro_not_quality_eligible",
               "metadata": dict(metadata or {}), "body": body,
               "generator_call_count": calls, "call_timings": elapsed,
               "transport_observations": list(getattr(generator, "observations", [])),
               "journal_path": str(journal.path) if journal is not None else None,
               "complete": True}
    public = {"classification": private["classification"],
              "case_count": len(terminal), "generator_call_count": calls,
              "counts": dict(Counter(row["status"] for row in terminal)),
              "quality_gate_passed": False,
              "served_checkpoint_verified": False,
              "limitations": "CPU/fake transport is not model or index evidence; no quality verdict"}
    if journal is not None:
        # Only a record written here proves the campaign reached its end.
        journal.append({"kind": "run_complete", "generator_call_count": calls,
                        "counts": public["counts"]})
    return {"private": private, "public": public}


def run_micro_to_private(cases, execute, generator, private_path: Path,
                         max_seconds: int, *, metadata: Mapping[str, object] | None = None,
                         journal_path: Path | None = None):
    """Preflight output before calls; publish ONLY redacted counts after private write.

    With `journal_path`, a durable 0600 journal is created (O_EXCL) BEFORE the
    first call and keeps one fsynced record per generator call, so an aborted
    or killed run still leaves correlatable per-case evidence. The complete
    report is only written when the campaign finished: an interrupted run has
    the journal and NO report, and never a public summary.
    """
    _reject_git_ancestry(private_path)
    fd = _checked_parent_fd(private_path)
    try:
        try:
            os.stat(private_path.name, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise FileExistsError("micro diagnostic private output already exists")
    finally:
        os.close(fd)
    journal = PrivateJournal(journal_path) if journal_path is not None else None
    try:
        result = run_micro(cases, execute, generator, max_seconds,
                           metadata=metadata, journal=journal)
    finally:
        if journal is not None:
            journal.close()
    private_write(private_path, (json.dumps(result["private"], ensure_ascii=False,
                                    sort_keys=True, allow_nan=False) + "\n").encode("utf-8"))
    return result["public"]


def main() -> int:
    """Explicit NO-GO preflight command; no endpoint invocation is implemented."""
    root = Path(__file__).resolve().parents[1]
    try:
        state = preflight_inputs(root)
    except (ValueError, KeyError, TypeError, OSError):
        print(json.dumps({"go_live": False, "preflight": "failed"}))
        return 2
    print(json.dumps({"go_live": False, "preflight": "local_inputs_aligned",
                      "case_ids": [case["case_id"] for case in state["cases"]],
                      "pins": state["pins"],
                      "historical_protocol_sha256": state["historical_protocol_sha256"],
                      "historical_index_sha256": state["historical_index_sha256"],
                      "requested_model_revision": state["requested_model_revision"],
                      "served_checkpoint_verified": False, "index_available": False,
                      "model_calls": 0, "limitations": state["limitations"]}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
