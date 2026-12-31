"""CPU-only G1 frozen-lot diagnostic core; not a model launcher or quality receipt.

The bound executor must be the existing audited G1 path, not an arbitrary answer
callback in production. This module deliberately has no endpoint CLI: live model,
index and cost preflight remain NO-GO until separately implemented and reviewed.
"""
from __future__ import annotations

from collections import Counter
from decimal import Decimal, InvalidOperation
import json
import os
import re
import signal
import stat
import time
from urllib.error import HTTPError
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence, cast

from rag_hermes.generator import GenerationError, OpenAICompatibleGenerator, _default_transport
from scripts.run_g1_structured_window_pilot import write_private_result, _checked_parent_fd

DIAGNOSTIC_IDS = (
    "m-004-en", "m-004-fr", "m-007-en", "m-007-fr", "m-028-fr",
    "m-064-en", "m-077-en", "m-130-fr",
)
# Témoins positifs. Les deux « contrôles répondus » historiques du lot
# (m-007-fr, m-077-en) ont répondu le 13/12 puis échoué le 14/12 : aucun des
# huit cas diagnostiqués n'a répondu dans LES DEUX campagnes. Sans témoin, un
# run tout-en-panne ne distingue pas une panne globale d'un échec propre à ces
# cas. Choix déterministe : premier ID par ordre lexicographique de chaque
# langue parmi les vingt cas `answered` dans les DEUX reçus (committé du 13/12
# et privé du 14/12). Sélection sur résultats historiques ⇒ exploratoire, et un
# témoin vert ne démontre aucune qualité.
POSITIVE_CONTROL_IDS = ("m-016-en", "m-014-fr")
# ORDRE D'ÉMISSION, pas un ordre choisi : le pipeline audité rend ses statuts
# terminaux triés par `case_id` (vérifié par un run réel de `_BoundFixture`,
# cf. tests/test_g1_micro_positive_control.py). Les huit IDs historiques
# étaient déjà triés, ce qui masquait ce couplage ; le tri explicite et son
# test de verrouillage évitent qu'un ID ajouté casse silencieusement les
# contrôles d'ordre qui comparent les observations à `IDS`.
IDS = tuple(sorted(DIAGNOSTIC_IDS + POSITIVE_CONTROL_IDS))
MAX_SECONDS = 1200
STATUSES = frozenset({"answered", "abstained", "backend_error"})
# Historical receipt pins are alignment checks, not independent provenance proof.
_BASELINE_PINS = {
    "manifest_sha256": "68df1a8b766134182d6901d4ce949ebc8d4990829533ba2c59fb8f7cedc07f29",
    "dataset_sha256": "4613e8b3b84fb7b24ad66cf01329f40d95934bec189fe7f6cddf1eb751c767d4",
    "source_sha256": "af0631abbffaab14b180abc4531497665a6104d6685328d6abbe53a565c53866",
}


def validate_spending_contract(contract: Mapping[str, object]) -> dict[str, object]:
    """CPU-only operator contract; never authorizes or guarantees live spending."""
    if type(contract) is not dict or set(contract) != {
        "max_usd", "gpu_usd_per_hour", "max_gpu_seconds", "startup_seconds",
        "storage_max_usd", "model_max_usd", "other_max_usd",
        "shutdown_enforced", "storage_cleanup_enforced",
    }:
        raise ValueError("incomplete spending contract")
    if (contract["shutdown_enforced"] is not True
            or contract["storage_cleanup_enforced"] is not True):
        raise ValueError("spending contract has no enforced shutdown and cleanup")
    prices = {}
    for field in ("max_usd", "gpu_usd_per_hour", "storage_max_usd",
                  "model_max_usd", "other_max_usd"):
        raw = contract[field]
        if type(raw) is not str:
            raise ValueError("spending contract needs decimal price strings")
        try:
            amount = Decimal(raw)
        except InvalidOperation:
            raise ValueError("invalid spending contract price") from None
        if not amount.is_finite() or amount < 0 or (field in {"max_usd", "gpu_usd_per_hour"} and amount == 0):
            raise ValueError("invalid spending contract price")
        prices[field] = amount
    for field in ("max_gpu_seconds", "startup_seconds"):
        value = contract[field]
        if type(value) is not int or value < (1 if field == "max_gpu_seconds" else 0):
            raise ValueError("invalid spending contract duration")
    ceiling = (prices["gpu_usd_per_hour"]
               * Decimal(contract["max_gpu_seconds"] + contract["startup_seconds"])
               / Decimal(3600) + prices["storage_max_usd"]
               + prices["model_max_usd"] + prices["other_max_usd"])
    if ceiling > prices["max_usd"]:
        raise ValueError("estimated ceiling exceeds spending contract")
    return {"max_usd": contract["max_usd"], "estimated_upper_usd": str(ceiling),
            "live_authorized": False}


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
    """Accept ONLY the unique predeclared `IDS`, not an arbitrary subset."""
    if len(cases) != len(IDS):
        raise ValueError(
            f"micro diagnostic requires exactly {len(IDS)} cases, the frozen lot"
        )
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
    the whitelisted cases of the frozen lot and the call-bounded generator. Every security
    guarantee (opening/closing Qdrant audit, provenance snapshot, ACL barrier,
    reserved CaseExecutionError, honest report body) stays inside
    `execute_g1_campaign` / `run_bound_audited_g1_campaign_with_records`; this
    seam adds none and relaxes none. Binding does NOT attest a live index or a
    served checkpoint: with fake clients this proves wiring only.
    """
    if {"cases", "generator", "stage_observer"} & set(runtime):
        raise ValueError("bound executor owns the micro cases and the generator")
    if "answer_fn" in runtime:
        raise ValueError("the audited G1 path takes no arbitrary answer callback")

    def execute(cases: Sequence[Mapping[str, object]],
                generator: Callable) -> Mapping[str, object]:
        from scripts.run_g1_campaign import execute_g1_campaign

        # Re-check the whitelist at the seam: the executor must not be reusable
        # with any other case set, even if the core is called incorrectly.
        return execute_g1_campaign(
            cases=select_cases(cases), generator=generator,
            stage_observer=getattr(execute, "stage_observer", None), **runtime,
        )

    execute.stage_observer = None  # installed only by run_micro; never from runtime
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

def _publish_private_report(path: Path, payload: bytes) -> None:
    """Stage privately; only link the finished report at its final name."""
    parent_fd = _checked_parent_fd(path)
    temporary = f".{path.name}.{os.getpid()}.{os.urandom(8).hex()}.partial"
    linked = False
    published = False
    temporary_exists = True
    try:
        private_write(path.with_name(temporary), payload)
        fd = os.open(temporary, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=parent_fd)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        os.link(temporary, path.name, src_dir_fd=parent_fd,
                dst_dir_fd=parent_fd, follow_symlinks=False)
        linked = True
        # All fallible staging cleanup belongs BEFORE the commit point.
        os.unlink(temporary, dir_fd=parent_fd)
        temporary_exists = False
        os.fsync(parent_fd)
        published = True
    finally:
        try:
            if linked and not published:
                os.unlink(path.name, dir_fd=parent_fd)
        finally:
            try:
                if temporary_exists:
                    try:
                        os.unlink(temporary, dir_fd=parent_fd)
                    except FileNotFoundError:
                        pass
            finally:
                try:
                    os.close(parent_fd)
                except OSError:
                    # The link and directory are already fsynced. On this
                    # Linux host close errors cannot retract a published file;
                    # a post-commit exception would falsely report failure.
                    if not published:
                        raise


_JOURNAL_KINDS = frozenset({"call", "stage", "run_complete"})
_STAGES = frozenset({"retrieval", "rerank", "budget", "generation", "citations"})

def _valid_call(record: Mapping[str, object]) -> bool:
    failed = record.get("failed")
    code = record.get("failure_code")
    return (type(failed) is bool and
            (code is None if not failed else
             type(code) is str and code in {"HTTP", "TIMEOUT", "DECODE", "CITATIONS", "UNKNOWN"}))

def _valid_counts(counts: object) -> bool:
    return (type(counts) is dict and
            all(type(k) is str and k in STATUSES and type(v) is int and v >= 0
                for k, v in counts.items()) and sum(counts.values()) == len(IDS))


def _journal_key(record: Mapping[str, object]) -> tuple[str, str, object]:
    """One call per case/index, but only one verdict per case/stage.

    A stage's `call` is an event sequence number, NOT its identity. Including
    it in the key would allow contradictory citation verdicts to coexist.
    """
    kind = str(record.get("kind"))
    case_id = str(record.get("case_id", ""))
    if kind == "stage":
        return (kind, case_id, record.get("stage"))
    call = record.get("call")
    return (kind, case_id, call if type(call) is int else 0)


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
        writer_fd = None
        try:
            try:
                writer_fd = os.open(
                    path.name,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_APPEND,
                    0o600, dir_fd=parent_fd,
                )
                os.fsync(parent_fd)  # the directory entry must survive a crash too
            finally:
                os.close(parent_fd)
        except BaseException:
            # __init__ never returned: no caller owns the writer descriptor.
            if writer_fd is not None:
                os.close(writer_fd)
            raise
        self._fd = writer_fd
        self.path = path
        self._keys: set[tuple[str, str, object]] = set()
        self._closed = False
        self._complete = False

    def append(self, record: Mapping[str, object]) -> None:
        """Write one canonical JSON record and fsync it before returning."""
        if self._closed:
            raise ValueError("micro diagnostic journal is closed")
        if self._complete:
            raise ValueError("micro diagnostic journal is already complete")
        if type(record) is not dict:
            raise ValueError("micro diagnostic journal takes a plain dict record")
        kind = record.get("kind")
        if type(kind) is not str or kind not in _JOURNAL_KINDS:
            raise ValueError("micro diagnostic journal record has an unknown kind")
        case_id = record.get("case_id", "")
        call = record.get("call", 0)
        if kind in ("call", "stage") and (type(case_id) is not str or not case_id
                                        or type(call) is not int or call < 1):
            raise ValueError("journal record needs a case_id and an index")
        if kind == "stage" and (record.get("stage") not in _STAGES
                                or record.get("status") not in {"ok", "error", "not_applicable"}):
            raise ValueError("invalid journal stage event")
        if kind == "call" and not _valid_call(record):
            raise ValueError("journal call requires a boolean verdict and coherent failure code")
        if kind == "run_complete" and (
            type(record.get("generator_call_count")) is not int
            or type(record.get("terminal_status_count")) is not int
            or record["terminal_status_count"] != len(IDS)
            or not _valid_counts(record.get("counts"))
        ):
            raise ValueError("invalid journal completion marker")
        key = _journal_key(record)
        if key in self._keys:
            raise ValueError("micro diagnostic journal refuses a duplicate record")
        payload = (json.dumps(dict(record), ensure_ascii=False, sort_keys=True,
                              allow_nan=False) + "\n").encode("utf-8")
        written = 0
        while written < len(payload):
            written += os.write(self._fd, payload[written:])
        os.fsync(self._fd)
        self._keys.add(key)
        if kind == "run_complete":
            self._complete = True

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            os.close(self._fd)

    def read_written(self) -> dict[str, object]:
        """Reopen below the checked parent and compare with the live writer inode."""
        if self._closed:
            raise ValueError("journal writer must remain open until verification")
        return read_private_journal(self.path, expected_fd=self._fd)


# Stages every finished case must have witnessed: the generator call itself and
# the citation verdict. A completion marker alone proves nothing — see
# `_journal_is_complete`.
_REQUIRED_CASE_STAGES = ("generation", "citations")
# Only the micro core's own generator seam may witness these two stages; the
# executor-side observer measures retrieval/budget/rerank and nothing else.
_SEAM_STAGES = frozenset(_REQUIRED_CASE_STAGES)
_OBSERVABLE_STAGES = _STAGES - _SEAM_STAGES


def _run_is_complete(call_records: Sequence[Mapping[str, object]],
                     stage_events: Sequence[Mapping[str, object]]) -> bool:
    """Derive completeness from what was OBSERVED, never from a constant.

    Mirrors `_journal_is_complete` for the in-process evidence: the frozen-lot
    frozen cases must each own a generator call, the call indices must run
    1..len(IDS) in the frozen `IDS` order, and every case must carry each required
    per-case stage verdict. A run that fails any check is reported INCOMPLETE;
    a report is never allowed to claim more than its own journal.
    """
    if [record.get("case_id") for record in call_records] != list(IDS):
        return False
    if [record.get("call") for record in call_records] != list(range(1, len(IDS) + 1)):
        return False
    return _consistent_stages(call_records, stage_events, None)


def _consistent_stages(calls: Sequence[Mapping[str, object]],
                       stages: Sequence[Mapping[str, object]],
                       counts: object) -> bool:
    """Check event indices and observed failures, not generator call numbers.

    Stage `call` is an independent, contiguous event index. Successful citation
    stages can be recorded after all generator calls (the audited report arrives
    only after closing the campaign), so do not equate the two indices.
    """
    if [event.get("call") for event in stages] != list(range(1, len(stages) + 1)):
        return False
    by_case: dict[str, dict[str, str]] = {case_id: {} for case_id in IDS}
    for event in stages:
        case_id, stage, status = (event.get("case_id"), event.get("stage"),
                                  event.get("status"))
        if (type(case_id) is not str or case_id not in by_case
                or type(stage) is not str or stage not in _STAGES
                or type(status) is not str
                or status not in {"ok", "error", "not_applicable"}
                or stage in by_case[case_id]
                or (stage == "citations" and "generation" not in by_case[case_id])
                or (stage in _OBSERVABLE_STAGES and "generation" in by_case[case_id])):
            return False
        by_case[case_id][stage] = status
    if not all(all(stage in by_case[case_id] for stage in _REQUIRED_CASE_STAGES)
               for case_id in IDS):
        return False
    # A failed generator or a locally witnessed citation failure can never be
    # republished as an answer or abstention. Conversely a citation success
    # cannot be claimed after a generator failure.
    answered = 0
    failures = 0
    for call in calls:
        case_id = call.get("case_id")
        # A partial/corrupt journal is a refusal, never an opaque KeyError —
        # true without relying on any caller-side identity invariant.
        if (type(case_id) is not str or case_id not in by_case
                or "generation" not in by_case[case_id]
                or "citations" not in by_case[case_id]):
            return False
        generation = by_case[case_id]["generation"]
        citations = by_case[case_id]["citations"]
        failed = call.get("failed")
        code = call.get("failure_code")
        if (not _valid_call(call)
                or (failed is True and generation != "error")
                or (failed is False and generation != "ok")
                or (failed is True and citations == "ok")
                or (code == "CITATIONS" and citations != "error")):
            return False
        if generation == "error" or citations == "error" or failed is True:
            failures += 1
        if citations == "ok":
            answered += 1
    if counts is None:
        return True
    if not _valid_counts(counts):
        return False
    return (counts.get("answered", 0) == answered
            and counts.get("backend_error", 0) >= failures)


def _journal_is_complete(records: Sequence[Mapping[str, object]],
                         truncated_tail: bool) -> bool:
    """A run is complete only if EVERY frozen case of `IDS` is accounted for.

    The trailing `run_complete` marker is a claim, not evidence: a journal with
    no call at all, with duplicated or reordered case IDs, with non-sequential
    call indices, or missing a per-case stage verdict would otherwise read as a
    finished frozen-lot run. Everything here is checked against the frozen `IDS`
    order; a journal that fails any check is reported INCOMPLETE rather than
    repaired or reinterpreted.
    """
    if truncated_tail or not records:
        return False
    marker = records[-1]
    if (marker.get("kind") != "run_complete"
            or type(marker.get("generator_call_count")) is not int
            or marker.get("terminal_status_count") != len(IDS)
            or not _valid_counts(marker.get("counts"))):
        return False
    calls = [record for record in records if record.get("kind") == "call"]
    if marker["generator_call_count"] != len(calls):
        return False
    if [record.get("case_id") for record in calls] != list(IDS):
        return False
    if [record.get("call") for record in calls] != list(range(1, len(IDS) + 1)):
        return False
    if any(record.get("kind") == "run_complete" for record in records[:-1]):
        return False
    generated: set[str] = set()
    for record in records[:-1]:
        if record.get("kind") == "stage" and record.get("stage") == "generation":
            if type(record.get("case_id")) is str:
                generated.add(record["case_id"])
        elif record.get("kind") == "call" and record.get("case_id") not in generated:
            return False
    return _consistent_stages(
        calls, [record for record in records if record.get("kind") == "stage"],
        marker.get("counts"),
    )

def _finished_shape(records: Sequence[Mapping[str, object]], truncated_tail: bool,
                    malformed: bool) -> bool:
    """Check local record shape, not a hypothetical pipeline transition graph."""
    if truncated_tail or malformed or not records:
        return False
    marker = records[-1]
    calls = [r for r in records if r.get("kind") == "call"]
    stages = [r for r in records if r.get("kind") == "stage"]
    # Validate untrusted identities before building a set or testing membership:
    # JSON arrays/objects are unhashable, but must be an interrupted journal.
    if any(type(r.get("case_id")) is not str or r["case_id"] not in IDS
           for r in calls + stages):
        return False
    called_cases = {r["case_id"] for r in calls}
    if (marker.get("kind") != "run_complete"
            or any(r.get("kind") == "run_complete" for r in records[:-1])
            or type(marker.get("terminal_status_count")) is not int
            or marker["terminal_status_count"] != len(IDS)
            or type(marker.get("generator_call_count")) is not int
            or not _valid_counts(marker.get("counts"))
            or marker.get("generator_call_count") != len(calls)
            or cast(dict[str, int], marker["counts"]).get("answered", 0) > sum(
                call["failed"] is False for call in calls)
            or [r.get("case_id") for r in calls] != list(IDS[:len(calls)])
            or [r.get("call") for r in calls] != list(range(1, len(calls) + 1))
            or [r.get("call") for r in stages] != list(range(1, len(stages) + 1))
            # No generator seam verdict without its call. A window that never
            # reached generation may still report citations=not_applicable.
            or any(r.get("stage") in _SEAM_STAGES
                   and r.get("case_id") not in called_cases
                   and (r.get("stage") != "citations"
                        or r.get("status") != "not_applicable")
                   for r in stages)):
        return False
    verdicts = {(r["case_id"], r["stage"]): r["status"] for r in stages}
    # A finished marker cannot claim more answers than citation successes
    # witnessed for generator calls, even when other cases never reached the
    # seam. This does not turn a partial journal into a complete campaign.
    witnessed_answers = sum(verdicts.get((call["case_id"], "citations")) == "ok"
                            for call in calls)
    if cast(dict[str, int], marker["counts"]).get("answered", 0) != witnessed_answers:
        return False
    for call in calls:
        case_id = call["case_id"]
        if ((case_id, "generation") not in verdicts
                or (case_id, "citations") not in verdicts
                or verdicts[case_id, "generation"] != ("error" if call["failed"] else "ok")
                or (call["failed"] and verdicts.get((case_id, "citations")) == "ok")
                or (call.get("failure_code") == "CITATIONS"
                    and verdicts.get((case_id, "citations")) != "error")):
            return False
    return True


def _read_journal_bytes(path: Path, expected_fd: int | None = None) -> bytes:
    _reject_git_ancestry(path)
    parent_fd = _checked_parent_fd(path)
    try:
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                     dir_fd=parent_fd)
        try:
            identity = os.fstat(fd)
            if not stat.S_ISREG(identity.st_mode) or stat.S_IMODE(identity.st_mode) & 0o077:
                raise ValueError("journal is not a private regular file")
            if expected_fd is not None:
                original = os.fstat(expected_fd)
                if (identity.st_dev, identity.st_ino) != (original.st_dev, original.st_ino):
                    raise ValueError("journal path no longer names the written inode")
            with os.fdopen(fd, "rb", closefd=False) as handle:
                return handle.read()
        finally:
            os.close(fd)
    finally:
        os.close(parent_fd)

def read_private_journal(path: Path, *, expected_fd: int | None = None) -> dict[str, object]:
    """Replay an interrupted journal: keep acknowledged records, flag the rest.

    A partially written trailing line is dropped and reported, never parsed.
    Duplicated records fail closed: a replayed or concatenated journal cannot
    be reconciled with a per-case run, and its counts must not be trusted.
    """
    lines = _read_journal_bytes(path, expected_fd).split(b"\n")
    truncated_tail = lines[-1] != b""
    records: list[dict[str, object]] = []
    malformed = False
    keys: set[tuple[str, str, object]] = set()
    for line in lines[:-1]:
        if not line.strip():
            continue
        try:
            record = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise ValueError("micro diagnostic journal has a corrupt record") from None
        if type(record) is not dict or type(record.get("kind")) is not str or record["kind"] not in _JOURNAL_KINDS:
            raise ValueError("micro diagnostic journal has an unknown record")
        if record["kind"] == "stage" and (
            type(record.get("stage")) is not str or record["stage"] not in _STAGES
            or type(record.get("status")) is not str
            or record["status"] not in {"ok", "error", "not_applicable"}
        ):
            raise ValueError("micro diagnostic journal has an invalid stage")
        if record["kind"] == "call" and not _valid_call(record):
            # Keep the partial observations, but do not validate the run.
            malformed = True
        if record["kind"] == "run_complete" and not _valid_counts(record.get("counts")):
            malformed = True
        key = _journal_key(record)
        if key in keys:
            raise ValueError("micro diagnostic journal has duplicate records")
        keys.add(key)
        records.append(record)
    complete = _journal_is_complete(records, truncated_tail) and not malformed
    finished = _finished_shape(records, truncated_tail, malformed)
    return {
        "records": records,
        "truncated_tail": truncated_tail,
        "complete": complete,
        "execution_state": "finished" if finished else "interrupted",
        "integrity_state": "verified" if finished and expected_fd is not None else "unverified",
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
    codes = Counter(record["failure_code"] if record.get("failure_code") in
                    {"HTTP", "TIMEOUT", "DECODE", "CITATIONS", "UNKNOWN"} else "UNKNOWN"
                    for record in records if type(record.get("failure_code")) is str)
    statuses = Counter(str(record["http_status"]) for record in records
                       if type(record.get("http_status")) is int
                       and 100 <= record["http_status"] <= 599)
    stage_counts: dict[str, dict[str, int]] = {}
    for record in state["records"]:
        if record.get("kind") == "stage":
            bucket = stage_counts.setdefault(record["stage"], {})
            bucket[record["status"]] = bucket.get(record["status"], 0) + 1
    measured = (bool(records) and all(type(record.get("transport_attempts")) is int
                                      and record["transport_attempts"] >= 0
                                      for record in records))
    return {
        "call_count": len(records),
        "model_request_count": (sum(record["transport_attempts"] for record in records)
                                if measured else None),
        "retry_request_count": (sum(max(0, record["transport_attempts"] - 1)
                                    for record in records) if measured else None),
        "failed_count": sum(1 for record in records if record.get("failed") is True),
        "failure_codes": dict(codes),
        "stage_counts": stage_counts,
        "http_statuses": dict(statuses),
        "complete": state["complete"],
        "execution_state": state["execution_state"],
        "observations_partial": not state["complete"],
        "integrity_state": "unverified",  # no writer inode to compare with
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
        self.transport_attempts = 0
        self.transport_responses = 0
        self._request_cap: int | None = None

        def observe(request, *, timeout):
            # Count BEFORE dispatch; failed requests and internal retries count.
            # The cap raises outside the transport: no request beyond the frozen lot.
            if self._request_cap is not None and self.transport_attempts >= self._request_cap:
                raise RuntimeError("micro diagnostic model request cap reached")
            self.transport_attempts += 1
            self._event["transport_attempts"] = self._event.get("transport_attempts", 0) + 1
            try:
                raw = transport(request, timeout=timeout)
            except HTTPError as exc:
                self._event["http_status"] = exc.code
                raise
            except TimeoutError:
                self._event["timed_out"] = True
                raise
            self.transport_responses += 1
            self._event["transport_responses"] = self._event.get("transport_responses", 0) + 1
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
                "transport_attempts": event.get("transport_attempts", 0),
                "transport_responses": event.get("transport_responses", 0),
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
              "raw_model_output", "raw_http", "transport_attempts", "transport_responses")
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
    instrumented = type(generator) is InstrumentedGenerator
    if instrumented:
        if generator._request_cap is not None or generator.observations:
            raise ValueError("instrumented generator already belongs to a run")
        generator.transport_attempts = 0
        generator.transport_responses = 0
        generator._request_cap = len(IDS)
    question_ids = {case["question"]: case["case_id"] for case in selected}
    consumed: set[str] = set()
    stage_events: list[dict[str, object]] = []
    seen_stages: set[tuple[object, str]] = set()
    # Cases whose citation verdict was already witnessed AND fsynced at the
    # generator seam; the post-campaign pass must not record a second event.
    citation_witnessed: dict[str, str] = {}

    def record_stage(question: str, stage: str, status: str, seconds: float | None) -> None:
        if (question not in question_ids or stage not in _STAGES
                or status not in {"ok", "error", "not_applicable"}):
            raise ValueError("unexpected micro stage observation")
        pair = (question_ids[question], stage)
        if pair in seen_stages:
            raise ValueError("micro diagnostic refuses a duplicate stage verdict")
        event = {"kind": "stage", "case_id": question_ids[question],
                 "call": len(stage_events) + 1, "stage": stage,
                 "status": status, "seconds": seconds}
        if journal is not None:
            journal.append(event)
        seen_stages.add(pair)
        stage_events.append(event)

    if hasattr(execute, "stage_observer"):
        def observe_stage(question: str, stage: str, status: str,
                          seconds: float | None) -> None:
            """Executor-side observer: retrieval/budget/rerank ONLY.

            `generation` and `citations` are witnessed by this module's own
            seam. Accepting them from the executor would let an executor that
            never calls the generator publish a green seam stage per case.
            """
            if stage not in _OBSERVABLE_STAGES:
                raise ValueError("executor may not witness a generator seam stage")
            record_stage(question, stage, status, seconds)

        execute.stage_observer = observe_stage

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
            record_stage(question, "generation", "error" if failed else "ok", seconds)
            case_id = question_ids[question]
            observation = _observation(generator)
            if failed and observation["failure_code"] is None:
                observation["failure_code"] = "UNKNOWN"
            # A citation rejection raised by the generator ITSELF is a direct
            # local observation: journal it before the next case can start (or
            # the run be killed), instead of waiting for the campaign to end.
            # A successful call proves nothing yet about the downstream strict
            # barrier, so no citation verdict is invented here.
            if failed and observation.get("failure_code") == "CITATIONS":
                record_stage(question, "citations", "error", None)
                citation_witnessed[case_id] = "error"
            elapsed.append({"case_id": case_id, "call": calls, "seconds": seconds,
                            "failed": failed, "failure_code": observation.get("failure_code")})
            if journal is not None:
                journal.append({"kind": "call", "case_id": case_id, "call": calls,
                                "seconds": seconds, "failed": failed,
                                **observation})

    prior = signal.signal(signal.SIGALRM, _deadline_handler)
    signal.setitimer(signal.ITIMER_REAL, max_seconds)
    try:
        body = execute(selected, bounded_generator)
    except _Deadline:
        raise RuntimeError("micro diagnostic wall deadline exceeded") from None
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, prior)
        if instrumented:
            generator._request_cap = None
    if type(body) is not dict:
        raise ValueError("bound executor returned no valid body")
    terminal = body.get("terminal_statuses")
    if type(terminal) is not list or len(terminal) != len(IDS):
        raise ValueError(
            f"micro diagnostic requires {len(IDS)} terminal statuses, one per frozen case"
        )
    if any(type(row) is not dict or row.get("case_id") != case_id
           or type(row.get("status")) is not str or row["status"] not in STATUSES
           for case_id, row in zip(IDS, terminal)):
        raise ValueError("micro diagnostic terminal statuses are not unique and ordered")
    # A status returned by an injected executor cannot erase an observed failed
    # invocation, including HTTP/timeout failures (not only citation failures).
    if len(elapsed) == len(IDS) and [call["case_id"] for call in elapsed] != list(IDS):
        raise ValueError("micro diagnostic generator calls contradict frozen case order")
    for call in elapsed:
        if call["failed"] and terminal[IDS.index(call["case_id"])]["status"] != "backend_error":
            raise ValueError("micro diagnostic generator failure contradicts the terminal status")
    successful_cases = {call["case_id"] for call in elapsed if not call["failed"]}
    if any(row["status"] == "answered" and row["case_id"] not in successful_cases
           for row in terminal):
        raise ValueError("micro diagnostic answered status without a successful generator call")
    # The citation stage is observed from the bound report's exact local code;
    # UNKNOWN backend errors are not speculatively assigned to citations.
    records = body.get("answer_records")
    # An optional field supplied by the executor must never be able to DISARM a
    # fail-closed check: a malformed `answer_records` fails the run instead of
    # silently skipping the contradiction guard below.
    if records is not None and (type(records) is not list or len(records) != len(IDS)):
        raise ValueError("micro diagnostic answer records are not aligned")
    # The seam verdict is authoritative and INDEPENDENT of `answer_records`:
    # the seam saw the generator refuse its own citations, so any non-error
    # terminal status for that case is a forged or drifted status. A failure
    # observed here stays a failure: it is never republished as an answer, and
    # never recoded as an abstention.
    for case, row in zip(selected, terminal):
        if (citation_witnessed.get(case["case_id"]) == "error"
                and row["status"] != "backend_error"):
            raise ValueError(
                "micro diagnostic citation verdict contradicts the terminal status"
            )
    if records is not None:
        citation_codes = {"generator_missing_citations", "generator_out_of_window_citations",
                          "zero_valid_citations", "invalid_citation", "invalid_or_missing_citations"}
        for case, row, record in zip(selected, terminal, records):
            if type(record) is not dict or record.get("case_id") != case["case_id"]:
                raise ValueError("micro diagnostic answer records are not aligned")
            if "status" in record and record["status"] != row["status"]:
                raise ValueError("micro diagnostic answer records contradict terminal status")
            if (type(record.get("failure_code")) is str
                    and record["failure_code"] in citation_codes
                    and row["status"] != "backend_error"):
                raise ValueError("micro diagnostic citation failure contradicts terminal status")
            if case["case_id"] in citation_witnessed:
                continue  # already witnessed AND fsynced at the seam
            status = ("ok" if row["status"] == "answered" else
                      "error" if row["status"] == "backend_error"
                      and type(record.get("failure_code")) is str
                      and record["failure_code"] in citation_codes else "not_applicable")
            record_stage(case["question"], "citations", status, None)
    cited_cases = {event["case_id"] for event in stage_events
                   if event["stage"] == "citations"}
    if any(call["case_id"] not in cited_cases for call in elapsed):
        raise ValueError("micro diagnostic missing citations stage for a generator call")
    stage_counts: dict[str, dict[str, int]] = {}
    for event in stage_events:
        bucket = stage_counts.setdefault(event["stage"], {})
        bucket[event["status"]] = bucket.get(event["status"], 0) + 1
    # Never publish the bound report: it contains questions, answers and quotes.
    private = {"classification": "exploratory_G1_micro_not_quality_eligible",
               "metadata": dict(metadata or {}), "body": body,
               "generator_call_count": calls,
               "model_request_count": generator.transport_attempts if instrumented else None,
               "model_response_count": generator.transport_responses if instrumented else None,
               "retry_request_count": (sum(max(0, observation.get("transport_attempts", 0) - 1)
                                           for observation in generator.observations)
                                       if instrumented else None),
               "call_timings": elapsed, "stage_events": stage_events,
               "transport_observations": list(getattr(generator, "observations", [])),
               "journal_path": str(journal.path) if journal is not None else None,
               "complete": _run_is_complete(elapsed, stage_events),
               "execution_state": "finished",
               "observations_partial": not _run_is_complete(elapsed, stage_events),
               "integrity_state": "unverified"}
    public = {"classification": private["classification"],
              "case_count": len(terminal), "generator_call_count": calls,
              "model_request_count": private["model_request_count"],
              "model_response_count": private["model_response_count"],
              "model_calls_real_verified": False,
              "retry_request_count": private["retry_request_count"],
              "model_request_count_basis": "transport_attempts" if instrumented else "not_instrumented",
              "counts": dict(Counter(row["status"] for row in terminal)),
              "stage_counts": stage_counts,
              "quality_gate_passed": False,
              "served_checkpoint_verified": False,
              # The public recap must never be silent about completeness: a
              # reader with no access to the private report would otherwise
              # read counts from an incomplete run as a finished campaign.
              "complete": private["complete"],
              "execution_state": "finished",
              "observations_partial": private["observations_partial"],
              "integrity_state": "unverified",
              "limitations": "CPU/fake transport is not model or index evidence; no quality verdict"}
    if journal is not None:
        # Terminal statuses may finish even when no candidate reached the seam.
        journal.append({"kind": "run_complete", "generator_call_count": calls,
                        "terminal_status_count": len(terminal), "counts": public["counts"]})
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
        # An injected executor may omit answer_records. Never publish an
        # answered count without the corresponding locally recorded citation
        # verdict, even when no journal was requested and complete is false.
        witnessed_answers = sum(event["status"] == "ok"
                                for event in result["private"]["stage_events"]
                                if event["stage"] == "citations")
        if result["public"]["counts"].get("answered", 0) > witnessed_answers:
            raise ValueError("micro diagnostic answered count lacks citation witnesses")
        if journal is not None:
            state = journal.read_written()
            written = cast(list[dict[str, object]], state["records"])
            called = {record["case_id"] for record in written
                      if record.get("kind") == "call" and type(record.get("case_id")) is str}
            cited = {record["case_id"] for record in written
                     if record.get("kind") == "stage" and record.get("stage") == "citations"
                     and type(record.get("case_id")) is str}
            if not called.issubset(cited):
                raise ValueError("written journal missing citations stage for a generator call")
            if (state["execution_state"] != "finished"
                    or state["complete"] is not result["private"]["complete"]
                    or state["records"][-1]["counts"] != result["public"]["counts"]):
                raise ValueError("written journal contradicts the observed run")
            result["private"]["integrity_state"] = "verified"
            result["public"]["integrity_state"] = "verified"
            # Close the writer BEFORE committing the report. A close error
            # after publication would otherwise return failure while leaving
            # a final report visible; a pre-commit error leaves only the
            # already-fsynced journal as partial evidence.
            journal.close()
        # Never leave a published report if the journal check fails.
        _publish_private_report(private_path, (json.dumps(result["private"], ensure_ascii=False,
                                               sort_keys=True, allow_nan=False) + "\n").encode("utf-8"))
        return result["public"]
    finally:
        if journal is not None:
            journal.close()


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
