"""CPU-only G1 reranker + token-contract *plan*, not a reranking run.

This preflight loads no checkpoint, downloads nothing, touches no GPU and
scores no pair. It verifies the pinned arithmetic of the token contract, the
reranker lock bundle digest, and the candidate funnel, then prints a plan whose
unmeasured claims are explicitly flagged `*_approved: false`.

The one thing it genuinely *executes* is the refusal path: `assert_pair_fits`
is driven with a synthetic tokenizer on this CPU host, to prove that an
over-budget pair RAISES instead of being truncated. `truncation_policy:
"reject"` is a measurement-integrity contract — a silently truncated pair would
invalidate every downstream retrieval number without leaving a trace.
"""
from __future__ import annotations

import argparse
import importlib.metadata as metadata
import importlib.util
import json
import math
import sys
from pathlib import Path
from typing import Any, Mapping

from rag_hermes.artifact_lock import validate_artifact_lock
from rag_hermes.reranker_budget import RerankerBudgetExceeded, assert_pair_fits

# Même grammaire de refus que le prévol vLLM de la même tranche : une copie
# divergente laisserait un prévol accepter ce que l'autre refuse. L'import
# échoue bruyamment si le voisin est renommé — c'est le comportement voulu.
from scripts.g1_vllm_preflight import _require_exact_keys

_RERANKER_LOCK_RELPATH = "manifests/locks/bge-reranker-v2-m3.lock.json"
_MANIFEST_RELPATH = "manifests/gpu/g1-human-154.json"
_RECEIPT_RELPATH = "data/results/bge_m3_human_154_execution_receipt.json"

_G1_RERANKER = {
    "precision": "fp16",
    "batch_size": 1,
    "max_length": 512,
    "truncation_policy": "reject",
}
_G1_CHUNKING = {
    "tokenizer": "BAAI/bge-reranker-v2-m3",
    "tokenizer_revision": "953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e",
    "question_max_tokens": 96,
    "passage_max_tokens": 384,
    "overlap_tokens": 64,
    "special_token_reserve": 32,
}
_G1_HYBRID = {
    "dense_candidates": 40,
    "sparse_candidates": 40,
    "fusion": "weighted_reciprocal_rank_fusion",
    "fusion_k": 60,
    "dense_weight": 1.0,
    "sparse_weight": 1.0,
    "reranker_candidates": 20,
    "deduplication_key": "chunk_id",
}
_G1_RETRIEVAL = {"stage": "R3", "top_k": 8, "reranked": True}

_LOCK_KEYS = {"repo_id", "revision", "license", "bundle_hash_kind",
              "bundle_sha256", "files"}
_LOCK_FILE_KEYS = {"path", "size", "sha256", "git_oid"}
_LOCK_FILE_PATHS = {"config.json", "model.safetensors", "tokenizer.json",
                    "tokenizer_config.json"}
# LockedTokenChunker refuse de parser un tokenizer.json sans empreinte sha256 :
# ces deux fichiers-là doivent être épinglés, pas seulement listés.
_LOCK_DIGEST_REQUIRED = {"tokenizer.json", "model.safetensors"}
# Version réellement vérifiée par rag_hermes.token_chunking_profile ; un autre
# wrapper peut déplacer les offsets et donc le compte de tokens.
_TOKENIZERS_VERSION_REQUIRED = "0.22.2"


def _require_exact_values(section: Mapping[str, Any], expected: Mapping[str, Any],
                          label: str) -> None:
    """Type-strict equality: `True == 1` and `40 == 40.0` must not slip through."""
    for key, value in expected.items():
        actual = section.get(key)
        if type(actual) is not type(value) or actual != value:
            raise ValueError(
                f"G1 {label}.{key} disagrees with the pinned manifest: "
                f"{actual!r} is not {value!r}"
            )


def _require_object(value: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"G1 {label} block must be a JSON object")
    return value


def verify_token_budget(chunking: Mapping[str, Any],
                        reranker: Mapping[str, Any]) -> dict[str, Any]:
    """Compute the pinned pair budget and REFUSE numbers that cannot fit.

    Deliberately independent of the pinned-value check: this runs on whatever
    integers the manifest carries, so re-pinning the contract to an infeasible
    triple is caught by arithmetic, not only by drift detection.

    `special_token_reserve` is charged against the pair budget, never against
    the passage: a chunk is cut without special tokens, the reranker adds them
    when it encodes the (question, passage) pair.
    """
    chunking = _require_object(chunking, "chunking")
    reranker = _require_object(reranker, "reranker")
    raw = {
        "passage_max_tokens": chunking.get("passage_max_tokens"),
        "question_max_tokens": chunking.get("question_max_tokens"),
        "special_token_reserve": chunking.get("special_token_reserve"),
        "overlap_tokens": chunking.get("overlap_tokens"),
        "max_length": reranker.get("max_length"),
    }
    for name, value in raw.items():
        floor = 0 if name == "overlap_tokens" else 1
        # `type(...) is not int` écarte aussi les booléens (bool ⊂ int).
        if type(value) is not int or value < floor:
            raise ValueError(
                f"G1 token budget {name} must be an int >= {floor}, got {value!r}"
            )
    passage = raw["passage_max_tokens"]
    question = raw["question_max_tokens"]
    reserve = raw["special_token_reserve"]
    overlap = raw["overlap_tokens"]
    max_length = raw["max_length"]
    if overlap >= passage:
        raise ValueError(
            f"G1 chunking overlap_tokens {overlap} must stay below "
            f"passage_max_tokens {passage}: the chunker would never advance"
        )
    declared = passage + question + reserve
    headroom = max_length - declared
    if headroom < 0:
        raise ValueError(
            f"G1 token contract cannot fit: passage_max_tokens {passage} + "
            f"question_max_tokens {question} + special_token_reserve {reserve} "
            f"= {declared} > reranker max_length {max_length}; the declared "
            f"worst-case budget cannot be guaranteed to fit (actual special "
            f"token overhead is unmeasured); under 'reject', only pairs "
            f"measured above max_length are refused"
        )
    return {
        "passage_max_tokens": passage,
        "question_max_tokens": question,
        "special_token_reserve": reserve,
        "overlap_tokens": overlap,
        "chunk_stride_tokens": passage - overlap,
        "max_length": max_length,
        "declared_worst_case_pair_tokens": declared,
        "headroom_tokens": headroom,
        # Égalité stricte : le contrat tient, mais un seul token de plus,
        # où que ce soit, le rend infaisable.
        "budget_saturated": headroom == 0,
        "fits": True,
        # Le nombre réel de tokens spéciaux du couple n'est pas mesuré ici :
        # aucun tokenizer.json n'est présent ni téléchargé.
        "special_token_count_measured": False,
        "token_budget_approved": False,
    }


def verify_reranker_lock(lock: Mapping[str, Any],
                         chunking: Mapping[str, Any]) -> dict[str, Any]:
    """Exact-key lock validation plus a real digest recomputation, offline.

    The bundle digest proves the *lock* is internally consistent. It proves
    nothing about files on disk: no weight or tokenizer byte is read here.
    """
    lock = _require_object(lock, "reranker lock")
    chunking = _require_object(chunking, "chunking")
    _require_exact_keys(lock, set(_LOCK_KEYS), "reranker lock")
    if lock.get("bundle_hash_kind") != "sha256-of-canonical-lock-json":
        raise ValueError(
            f"G1 reranker lock bundle_hash_kind is not the expected canonical "
            f"form: {lock.get('bundle_hash_kind')!r}"
        )
    files = lock.get("files")
    if type(files) is not list:
        raise ValueError("G1 reranker lock files must be a JSON array")
    for entry in files:
        if not isinstance(entry, Mapping):
            raise ValueError("G1 reranker lock file entry must be a JSON object")
        _require_exact_keys(entry, set(_LOCK_FILE_KEYS), "reranker lock file")
    paths = [entry["path"] for entry in files]
    if sorted(paths) != sorted(_LOCK_FILE_PATHS):
        extra = sorted(set(paths) - _LOCK_FILE_PATHS)
        missing = sorted(_LOCK_FILE_PATHS - set(paths))
        raise ValueError(
            f"G1 reranker lock file set is not exact: "
            f"unexpected={extra or 'none'} missing={missing or 'none'}"
        )
    if len(paths) != len(set(paths)):
        raise ValueError("G1 reranker lock lists a duplicate file path")
    digests = {entry["path"]: entry.get("sha256") for entry in files}
    unpinned = sorted(path for path, value in digests.items() if value is None)
    for path in sorted(_LOCK_DIGEST_REQUIRED):
        value = digests.get(path)
        if type(value) is not str or len(value) != 64:
            raise ValueError(
                f"G1 reranker lock must pin a sha256 for {path}, got {value!r}"
            )
    # Recalcul réel : le verrou est rejeté s'il ment sur son propre bundle.
    bundle = validate_artifact_lock(lock)
    revision = lock.get("revision")
    if type(revision) is not str or len(revision) != 40:
        raise ValueError(f"G1 reranker lock revision must be a 40-hex sha, got {revision!r}")
    if lock.get("repo_id") != chunking.get("tokenizer"):
        raise ValueError(
            f"G1 chunking tokenizer {chunking.get('tokenizer')!r} is not the "
            f"locked reranker repo {lock.get('repo_id')!r}: chunk token counts "
            f"would be measured with a different vocabulary"
        )
    if revision != chunking.get("tokenizer_revision"):
        raise ValueError(
            f"G1 chunking tokenizer_revision {chunking.get('tokenizer_revision')!r} "
            f"is not the locked reranker revision {revision!r}"
        )
    return {
        "repo_id": lock["repo_id"],
        "revision": revision,
        "license": lock.get("license"),
        "bundle_sha256": bundle,
        "bundle_digest_recomputed": True,
        "file_count": len(paths),
        "files_without_sha256_pin": unpinned,
        "file_sha256_pins_complete": not unpinned,
        # Aucun octet local n'a été lu ni comparé.
        "local_files_present_verified": False,
        "checkpoint_bytes_verified": False,
    }


class _SyntheticPairTokenizer:
    """Fixed-length encoder used only to exercise the refusal gate on CPU.

    It also records the keyword arguments it receives, so the probe can assert
    the production gate asks for `truncation=False`: a gate that let the
    tokenizer truncate would report a fitting pair and lose text silently.
    """

    def __init__(self, token_count: int) -> None:
        self._token_count = token_count
        self.calls: list[dict[str, Any]] = []

    def __call__(self, query: str, passage: str, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(dict(kwargs))
        return {"input_ids": [0] * self._token_count}


def probe_truncation_refusal(max_length: int) -> dict[str, Any]:
    """Actually run the production budget gate; refuse if it does not refuse.

    This is the only *measured* claim in the whole plan, and it is a CPU claim
    about `rag_hermes.reranker_budget`, not about any model or tokenizer.
    """
    if type(max_length) is not int or max_length < 1:
        raise ValueError(f"max_length must be a positive int, got {max_length!r}")
    over = _SyntheticPairTokenizer(max_length + 1)
    try:
        assert_pair_fits(over, "q", "p", max_length=max_length)
    except RerankerBudgetExceeded:
        refused = True
    else:
        raise ValueError(
            f"truncation_policy 'reject' is NOT enforced: a pair of "
            f"{max_length + 1} tokens was accepted under max_length {max_length}"
        )
    if not over.calls or over.calls[0].get("truncation") is not False:
        raise ValueError(
            "reranker budget gate did not ask the tokenizer for "
            "truncation=False: an over-budget pair could be silently truncated"
        )
    if over.calls[0].get("add_special_tokens") is not True:
        raise ValueError(
            "reranker budget gate must count special tokens "
            "(add_special_tokens=True) or the pair budget is understated"
        )
    boundary = _SyntheticPairTokenizer(max_length)
    accepted = assert_pair_fits(boundary, "q", "p", max_length=max_length)
    if accepted != max_length:
        raise ValueError(
            f"reranker budget gate miscounted the boundary pair: "
            f"{accepted} != {max_length}"
        )
    return {
        "gate": "rag_hermes.reranker_budget.assert_pair_fits",
        "max_length": max_length,
        "over_budget_pair_tokens": max_length + 1,
        "over_budget_pair_refused": refused,
        "boundary_pair_tokens": max_length,
        "boundary_pair_accepted": True,
        "tokenizer_asked_to_truncate": False,
        "tokenizer_counts_special_tokens": True,
        "refusal_exception": RerankerBudgetExceeded.__name__,
        # Mesuré sur CPU avec un tokenizer synthétique : ceci atteste la
        # barrière, pas le vrai vocabulaire BGE.
        "measured_on_cpu_with_synthetic_tokenizer": True,
    }


def tokenizer_runtime_status() -> dict[str, Any]:
    """Report, without faking, whether this host could even tokenize."""
    available = importlib.util.find_spec("tokenizers") is not None
    installed: str | None = None
    if available:
        try:
            installed = metadata.version("tokenizers")
        except metadata.PackageNotFoundError:
            installed = None
    return {
        "tokenizers_importable": available,
        "tokenizers_version_installed": installed,
        "tokenizers_version_required": _TOKENIZERS_VERSION_REQUIRED,
        "tokenizers_version_matches_required": installed == _TOKENIZERS_VERSION_REQUIRED,
        # Aucun tokenizer.json n'est présent dans le dépôt : le prévol ne peut
        # pas compter de vrais tokens, et ne prétend pas le faire.
        "tokenizer_bytes_available": False,
        "tokenizer_identity_verified": False,
        "real_token_counts_measured": False,
    }


def verify_candidate_funnel(hybrid: Mapping[str, Any], retrieval: Mapping[str, Any],
                            reranker: Mapping[str, Any]) -> dict[str, Any]:
    """Check nominal full-list capacity; do not claim a per-query lower bound.

    Dense and sparse each request up to their configured limit. A real query
    may return zero candidates, so its fused pool cannot be inferred here.
    """
    hybrid = _require_object(hybrid, "hybrid")
    retrieval = _require_object(retrieval, "retrieval")
    reranker = _require_object(reranker, "reranker")
    raw = {
        "dense_candidates": hybrid.get("dense_candidates"),
        "sparse_candidates": hybrid.get("sparse_candidates"),
        "reranker_candidates": hybrid.get("reranker_candidates"),
        "fusion_k": hybrid.get("fusion_k"),
        "top_k": retrieval.get("top_k"),
        "batch_size": reranker.get("batch_size"),
    }
    for name, value in raw.items():
        if type(value) is not int or value < 1:
            raise ValueError(f"G1 funnel {name} must be an int >= 1, got {value!r}")
    dense, sparse = raw["dense_candidates"], raw["sparse_candidates"]
    limit, top_k, batch = raw["reranker_candidates"], raw["top_k"], raw["batch_size"]
    # Ces bornes supposent que les deux recherches ont réellement atteint
    # leur taille demandée ; sur une requête réelle, le minimum est zéro.
    pool_min_if_full, pool_max_if_full = max(dense, sparse), dense + sparse
    if limit > pool_min_if_full:
        raise ValueError(
            f"G1 reranker_candidates {limit} exceeds the nominal fused pool "
            f"{pool_min_if_full} if both requested lists are full and fully "
            f"overlap on {hybrid.get('deduplication_key')!r}: the nominal "
            f"funnel cannot be filled under this overlap"
        )
    if top_k > limit:
        raise ValueError(
            f"G1 retrieval top_k {top_k} exceeds reranker_candidates {limit}: "
            f"the reranked stage cannot return more than it scored"
        )
    return {
        "dense_candidates": dense,
        "sparse_candidates": sparse,
        "fusion": hybrid.get("fusion"),
        "fusion_k": raw["fusion_k"],
        "deduplication_key": hybrid.get("deduplication_key"),
        "nominal_fused_pool_min_if_both_lists_full": pool_min_if_full,
        "nominal_fused_pool_max_if_both_lists_full_and_disjoint": pool_max_if_full,
        "fused_pool_min_possible": 0,
        "actual_dense_count": None,
        "actual_sparse_count": None,
        "actual_fused_pool_size": None,
        "actual_reranked_count": None,
        "actual_top_k_count": None,
        "funnel_fill_verified": False,
        "reranker_candidates": limit,
        "top_k": top_k,
        "batch_size": batch,
        "forward_passes_per_query_max": -(-limit // batch),
        "funnel_recall_approved": False,
    }


def measured_vram(receipt: Mapping[str, Any] | None) -> dict[str, Any]:
    """Quote the receipt's VRAM numbers with their exact provenance paths.

    `report.hardware.vram_gib` is the CARD CAPACITY, not a consumption, and the
    two per-stage peaks are separate maxima of separate phases: summing them
    would invent a simultaneous footprint nobody measured.
    """
    if receipt is None:
        return {
            "receipt_present": False,
            "reranker_peak_allocated_vram_gib": None,
            "embedding_peak_allocated_vram_gib": None,
            "card_capacity_vram_gib": None,
            "simultaneous_peak_vram_gib": None,
            "simultaneous_peak_measured": False,
            "peaks_must_not_be_summed": True,
        }
    report = _require_object(_require_object(receipt, "receipt").get("report"), "receipt report")
    stages: dict[str, Any] = {}
    for stage in ("reranker", "embedding"):
        block = _require_object(report.get(stage), f"receipt report.{stage}")
        peak = block.get("peak_allocated_vram_gib")
        if type(peak) is not float or not math.isfinite(peak) or peak < 0:
            raise ValueError(
                f"receipt report.{stage}.peak_allocated_vram_gib must be a finite nonnegative float"
            )
        stages[stage] = peak
    hardware = _require_object(report.get("hardware"), "receipt report.hardware")
    capacity = hardware.get("vram_gib")
    if type(capacity) is not float or not math.isfinite(capacity) or capacity <= 0:
        raise ValueError(
            "receipt report.hardware.vram_gib must be a finite positive float"
        )
    for stage, peak in stages.items():
        if peak > capacity:
            raise ValueError(
                f"receipt report.{stage}.peak_allocated_vram_gib exceeds report.hardware.vram_gib"
            )
    return {
        "receipt_present": True,
        "receipt_path": _RECEIPT_RELPATH,
        "reranker_peak_allocated_vram_gib": stages["reranker"],
        "reranker_peak_source": f"{_RECEIPT_RELPATH}#report.reranker.peak_allocated_vram_gib",
        "embedding_peak_allocated_vram_gib": stages["embedding"],
        "embedding_peak_source": f"{_RECEIPT_RELPATH}#report.embedding.peak_allocated_vram_gib",
        "card_capacity_vram_gib": capacity,
        "card_capacity_source": f"{_RECEIPT_RELPATH}#report.hardware.vram_gib",
        "card_capacity_is_not_a_consumption": True,
        # Jamais sommés, jamais additionnés au générateur vLLM : aucune mesure
        # simultanée n'existe.
        "simultaneous_peak_vram_gib": None,
        "simultaneous_peak_measured": False,
        "peaks_must_not_be_summed": True,
        "coexistence_with_vllm_fraction_approved": False,
    }


def cross_check_receipt(receipt: Mapping[str, Any] | None,
                        chunking: Mapping[str, Any],
                        reranker: Mapping[str, Any],
                        budget: Mapping[str, Any]) -> dict[str, Any]:
    """Confront the pinned contract with what the one measured run recorded."""
    if receipt is None:
        return {
            "receipt_present": False,
            "truncation_enforcement_at_model_boundary_verified": False,
        }
    report = _require_object(_require_object(receipt, "receipt").get("report"), "receipt report")
    observed = _require_object(report.get("reranker"), "receipt report.reranker")
    if observed.get("max_length") != reranker.get("max_length"):
        raise ValueError(
            f"receipt reranker max_length {observed.get('max_length')!r} "
            f"disagrees with the manifest {reranker.get('max_length')!r}"
        )
    if observed.get("truncation_policy") != reranker.get("truncation_policy"):
        raise ValueError(
            f"receipt reranker truncation_policy "
            f"{observed.get('truncation_policy')!r} disagrees with the manifest "
            f"{reranker.get('truncation_policy')!r}"
        )
    receipt_chunking = _require_object(report.get("chunking"), "receipt report.chunking")
    for key in _G1_CHUNKING:
        if receipt_chunking.get(key) != chunking.get(key):
            raise ValueError(
                f"receipt chunking.{key} {receipt_chunking.get(key)!r} disagrees "
                f"with the manifest {chunking.get(key)!r}"
            )
    pair_tokens = observed.get("maximum_observed_pair_tokens")
    if type(pair_tokens) is not int or pair_tokens < 1:
        raise ValueError(
            f"receipt maximum_observed_pair_tokens must be a positive int, "
            f"got {pair_tokens!r}"
        )
    if pair_tokens > budget["max_length"]:
        raise ValueError(
            f"receipt observed a {pair_tokens}-token pair above max_length "
            f"{budget['max_length']} while reporting policy 'reject': the "
            f"measured run contradicts its own contract"
        )
    rejected = observed.get("rejected_pairs")
    if type(rejected) is not int or rejected < 0:
        raise ValueError(
            f"receipt rejected_pairs must be a nonnegative int, got {rejected!r}"
        )
    truncated = observed.get("truncated_pairs")
    if truncated is not None:
        if type(truncated) is not int or truncated < 0:
            raise ValueError(f"receipt truncated_pairs must be a nonnegative int or null, got {truncated!r}")
        if truncated > 0:
            raise ValueError(
                f"receipt truncated_pairs={truncated} contradicts truncation_policy 'reject'"
            )
    chunk_tokens = receipt_chunking.get("maximum_observed_chunk_tokens")
    return {
        "receipt_present": True,
        "observed_max_pair_tokens": pair_tokens,
        "observed_pair_headroom_tokens": budget["max_length"] - pair_tokens,
        "observed_max_chunk_tokens": chunk_tokens,
        "observed_chunks_reached_passage_cap": chunk_tokens == budget["passage_max_tokens"],
        "rejected_pairs": rejected,
        "refusal_path_exercised_in_measured_run": bool(rejected),
        "truncated_pairs": truncated,
        "truncated_pairs_measurement": observed.get("truncated_pairs_measurement"),
        # Ce prévol ne vérifie jamais la mesure à la frontière du modèle.
        # Même un compteur déclaré égal à zéro ne prouve ni son implantation
        # interne ni l'identité des octets du tokenizer et du modèle.
        "truncation_enforcement_at_model_boundary_verified": False,
    }


def build_reranker_plan(manifest: Mapping[str, Any], *,
                        lock: Mapping[str, Any],
                        receipt: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Fail closed on the G1 token contract; return a non-executed plan."""
    manifest = _require_object(manifest, "manifest")
    if (manifest.get("job_id") != "g1-rag-human-154-intermediate-v2"
            or not isinstance(manifest.get("protocol"), Mapping)
            or manifest["protocol"].get("configuration") != "G1"):
        raise ValueError("G1 manifest identity is not the expected campaign")
    chunking = _require_object(manifest.get("chunking"), "chunking")
    reranker = _require_object(manifest.get("reranker"), "reranker")
    hybrid = _require_object(manifest.get("hybrid"), "hybrid")
    retrieval = _require_object(manifest.get("retrieval"), "retrieval")
    models = _require_object(manifest.get("models"), "models")
    _require_exact_keys(chunking, set(_G1_CHUNKING), "chunking")
    _require_exact_keys(reranker, set(_G1_RERANKER), "reranker")
    _require_exact_keys(hybrid, set(_G1_HYBRID), "hybrid")
    _require_exact_keys(retrieval, set(_G1_RETRIEVAL), "retrieval")
    _require_exact_keys(models, {"embedding_lock", "reranker_lock"}, "models")
    # L'arithmétique d'abord : ré-épingler le contrat sur un triple infaisable
    # doit produire le message de budget, pas un simple « valeur inattendue ».
    budget = verify_token_budget(chunking, reranker)
    funnel = verify_candidate_funnel(hybrid, retrieval, reranker)
    _require_exact_values(chunking, _G1_CHUNKING, "chunking")
    _require_exact_values(reranker, _G1_RERANKER, "reranker")
    _require_exact_values(hybrid, _G1_HYBRID, "hybrid")
    _require_exact_values(retrieval, _G1_RETRIEVAL, "retrieval")
    if models.get("reranker_lock") != _RERANKER_LOCK_RELPATH:
        raise ValueError(
            f"G1 models.reranker_lock {models.get('reranker_lock')!r} is not "
            f"{_RERANKER_LOCK_RELPATH!r}"
        )
    locked = verify_reranker_lock(lock, chunking)
    probe = probe_truncation_refusal(budget["max_length"])
    return {
        "stage": retrieval["stage"],
        "executed": False,
        "reranker": {
            "repo_id": locked["repo_id"],
            "revision": locked["revision"],
            "precision": reranker["precision"],
            "use_fp16": reranker["precision"] == "fp16",
            "batch_size": reranker["batch_size"],
            "max_length": reranker["max_length"],
            "truncation_policy": reranker["truncation_policy"],
            "device_requested": "cuda",
            "device_available_on_this_host": False,
        },
        # Recette de construction, jamais appelée ici. Elle reflète
        # scripts/run_g1_campaign.py et rag_hermes/g1_reranking.py ; aucun
        # argument n'est inventé au-delà du manifeste.
        "construction": {
            "class": "FlagEmbedding.FlagReranker",
            "kwargs": {"use_fp16": True, "device": "cuda"},
            "weights_source": "local directory verified against the reranker lock",
            "compute_score_kwargs": {
                "batch_size": reranker["batch_size"],
                "max_length": reranker["max_length"],
                "normalize": True,
            },
            "budget_gate_before_scoring": probe["gate"],
            "candidate_source": "rag_hermes.g1_reranking.RerankedCandidateSource",
        },
        "token_contract": budget,
        "candidate_funnel": funnel,
        "reranker_lock": locked,
        "tokenizer_runtime": tokenizer_runtime_status(),
        "truncation_refusal_probe": probe,
        "measured_vram": measured_vram(receipt),
        "measured_run_cross_check": cross_check_receipt(receipt, chunking, reranker, budget),
        "reranker_checkpoint_verified": False,
        "fp16_numerics_approved": False,
        "gpu_execution_performed": False,
        "reranked_quality_approved": False,
    }


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="CPU-only G1 reranker/token-contract plan; never scores a pair",
    )
    parser.parse_args(argv)
    root = Path(__file__).resolve().parents[1]
    try:
        receipt_path = root / _RECEIPT_RELPATH
        receipt = _load_json(receipt_path) if receipt_path.exists() else None
        plan = build_reranker_plan(
            _load_json(root / _MANIFEST_RELPATH),
            lock=_load_json(root / _RERANKER_LOCK_RELPATH),
            receipt=receipt,
        )
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as exc:
        # RecursionError (⊂ RuntimeError) vient d'un JSON trop imbriqué : sans
        # elle, la promesse « aucune trace d'exception » serait fausse.
        print(f"!! prevol reranker G1 refuse : {type(exc).__name__}: {exc}",
              file=sys.stderr)
        return 1
    print(json.dumps(plan, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
