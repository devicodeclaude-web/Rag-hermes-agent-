"""CPU-only preflight tests: no GPU, no download, no pair is ever scored.

The central claim under test is the REFUSAL path: `truncation_policy: "reject"`
must make an over-budget (question, passage) pair raise, never be silently
truncated. A truncated pair would still produce a plausible score, so the
failure mode this file exists to exclude is an invisible one.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from rag_hermes.reranker_budget import RerankerBudgetExceeded, assert_pair_fits
from scripts.g1_reranker_preflight import (
    build_reranker_plan,
    cross_check_receipt,
    measured_vram,
    probe_truncation_refusal,
    tokenizer_runtime_status,
    verify_candidate_funnel,
    verify_reranker_lock,
    verify_token_budget,
)

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "manifests/gpu/g1-human-154.json"
LOCK = ROOT / "manifests/locks/bge-reranker-v2-m3.lock.json"
EMBEDDING_LOCK = ROOT / "manifests/locks/bge-m3.lock.json"
RECEIPT = ROOT / "data/results/bge_m3_human_154_execution_receipt.json"


def _manifest():
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def _lock():
    return json.loads(LOCK.read_text(encoding="utf-8"))


def _receipt():
    return json.loads(RECEIPT.read_text(encoding="utf-8"))


class _RecordingTokenizer:
    """Fixed-length encoder that remembers how the gate called it."""

    def __init__(self, token_count):
        self._token_count = token_count
        self.calls = []

    def __call__(self, query, passage, **kwargs):
        self.calls.append(dict(kwargs))
        return {"input_ids": [0] * self._token_count}


class _TruncatingTokenizer:
    """A tokenizer that honours `max_length` itself, as HF would if asked."""

    def __init__(self, token_count, max_length):
        self._token_count = token_count
        self._max_length = max_length

    def __call__(self, query, passage, **kwargs):
        count = self._token_count
        if kwargs.get("truncation"):
            count = min(count, self._max_length)
        return {"input_ids": [0] * count}


class G1TokenContractArithmeticTests(unittest.TestCase):
    """384 + 96 + 32 = 512 — it fits, by equality only."""

    def test_pinned_triple_fits_the_pair_budget_with_exactly_zero_headroom(self):
        manifest = _manifest()
        budget = verify_token_budget(manifest["chunking"], manifest["reranker"])
        self.assertEqual(budget["passage_max_tokens"], 384)
        self.assertEqual(budget["question_max_tokens"], 96)
        self.assertEqual(budget["special_token_reserve"], 32)
        self.assertEqual(budget["max_length"], 512)
        self.assertEqual(budget["declared_worst_case_pair_tokens"], 384 + 96 + 32)
        self.assertEqual(budget["declared_worst_case_pair_tokens"], 512)
        self.assertEqual(budget["headroom_tokens"], 0)
        self.assertIs(budget["fits"], True)
        # Le contrat est saturé : il tient exactement, pas confortablement.
        self.assertIs(budget["budget_saturated"], True)
        self.assertIs(budget["special_token_count_measured"], False)
        self.assertIs(budget["token_budget_approved"], False)

    def test_chunk_stride_is_the_passage_minus_the_overlap(self):
        manifest = _manifest()
        budget = verify_token_budget(manifest["chunking"], manifest["reranker"])
        self.assertEqual(budget["overlap_tokens"], 64)
        self.assertEqual(budget["chunk_stride_tokens"], 384 - 64)

    def test_one_token_over_the_budget_is_refused_and_the_numbers_are_named(self):
        manifest = _manifest()
        for field, value in (("passage_max_tokens", 385),
                             ("question_max_tokens", 97),
                             ("special_token_reserve", 33)):
            with self.subTest(field=field):
                chunking = dict(manifest["chunking"])
                chunking[field] = value
                with self.assertRaises(ValueError) as caught:
                    verify_token_budget(chunking, manifest["reranker"])
                message = str(caught.exception)
                self.assertIn("513", message)
                self.assertIn("512", message)
                self.assertIn("reject", message)

    def test_a_grossly_infeasible_repin_is_refused_with_its_own_arithmetic(self):
        manifest = _manifest()
        chunking = dict(manifest["chunking"], passage_max_tokens=448)
        with self.assertRaises(ValueError) as caught:
            verify_token_budget(chunking, manifest["reranker"])
        self.assertIn("576", str(caught.exception))
        self.assertIn("cannot fit", str(caught.exception))

    def test_a_smaller_max_length_makes_the_same_pins_infeasible(self):
        """Shrinking the model side, not the chunk side, must also refuse."""
        manifest = _manifest()
        with self.assertRaises(ValueError) as caught:
            verify_token_budget(manifest["chunking"], {"max_length": 511})
        self.assertIn("> reranker max_length 511", str(caught.exception))

    def test_an_overlap_at_or_above_the_passage_budget_cannot_advance(self):
        manifest = _manifest()
        for overlap in (384, 512):
            with self.subTest(overlap=overlap):
                chunking = dict(manifest["chunking"], overlap_tokens=overlap)
                with self.assertRaisesRegex(ValueError, "never advance"):
                    verify_token_budget(chunking, manifest["reranker"])
        zero = dict(manifest["chunking"], overlap_tokens=0)
        self.assertEqual(
            verify_token_budget(zero, manifest["reranker"])["chunk_stride_tokens"], 384,
        )

    def test_bool_and_float_lookalikes_cannot_pass_as_token_counts(self):
        manifest = _manifest()
        for field, value in (("passage_max_tokens", True), ("passage_max_tokens", 384.0),
                             ("question_max_tokens", "96"), ("special_token_reserve", None),
                             ("special_token_reserve", 0), ("passage_max_tokens", -1),
                             ("overlap_tokens", -1)):
            with self.subTest(field=field, value=value):
                chunking = dict(manifest["chunking"])
                chunking[field] = value
                with self.assertRaisesRegex(ValueError, field):
                    verify_token_budget(chunking, manifest["reranker"])
        with self.assertRaisesRegex(ValueError, "max_length"):
            verify_token_budget(manifest["chunking"], {"max_length": True})

    def test_non_mapping_blocks_are_typed_refusals_not_attribute_errors(self):
        for payload in (None, [], "chunking", 3):
            with self.subTest(payload=payload):
                with self.assertRaisesRegex(ValueError, "JSON object"):
                    verify_token_budget(payload, {"max_length": 512})
                with self.assertRaisesRegex(ValueError, "JSON object"):
                    verify_token_budget(_manifest()["chunking"], payload)


class G1TruncationRefusalTests(unittest.TestCase):
    """`reject` means raise. A silently truncated pair is the defect."""

    def test_a_too_long_pair_raises_instead_of_being_truncated(self):
        tokenizer = _RecordingTokenizer(513)
        with self.assertRaises(RerankerBudgetExceeded) as caught:
            assert_pair_fits(tokenizer, "question", "passage", max_length=512)
        self.assertIn("513", str(caught.exception))
        self.assertIn("512", str(caught.exception))
        # Preuve que la troncature n'a pas été demandée au tokenizer : sans ce
        # contrôle, un tokenizer tronquant renverrait 512 et le couple
        # passerait avec un texte amputé, sans trace.
        self.assertEqual(len(tokenizer.calls), 1)
        self.assertIs(tokenizer.calls[0]["truncation"], False)
        self.assertIs(tokenizer.calls[0]["add_special_tokens"], True)

    def test_the_refusal_is_a_value_error_so_the_cli_handler_catches_it(self):
        self.assertTrue(issubclass(RerankerBudgetExceeded, ValueError))

    def test_a_pair_at_exactly_max_length_is_accepted_not_refused(self):
        self.assertEqual(
            assert_pair_fits(_RecordingTokenizer(512), "q", "p", max_length=512), 512,
        )

    def test_a_truncating_tokenizer_would_hide_the_overflow_if_asked(self):
        """Why the gate must pass truncation=False: the same pair, two verdicts."""
        truncating = _TruncatingTokenizer(513, 512)
        self.assertEqual(len(truncating("q", "p", truncation=True)["input_ids"]), 512)
        with self.assertRaises(RerankerBudgetExceeded):
            assert_pair_fits(truncating, "q", "p", max_length=512)

    def test_the_probe_actually_exercises_the_gate_on_this_host(self):
        probe = probe_truncation_refusal(512)
        self.assertIs(probe["over_budget_pair_refused"], True)
        self.assertEqual(probe["over_budget_pair_tokens"], 513)
        self.assertIs(probe["boundary_pair_accepted"], True)
        self.assertEqual(probe["boundary_pair_tokens"], 512)
        self.assertIs(probe["tokenizer_asked_to_truncate"], False)
        self.assertIs(probe["tokenizer_counts_special_tokens"], True)
        self.assertEqual(probe["refusal_exception"], "RerankerBudgetExceeded")
        self.assertEqual(probe["gate"], "rag_hermes.reranker_budget.assert_pair_fits")

    def test_the_probe_is_not_a_tautology_a_silent_gate_fails_it(self):
        """Replace the gate with one that truncates: the probe must refuse."""
        def silently_truncating_gate(tokenizer, query, passage, *, max_length=512):
            encoded = tokenizer(query, passage, add_special_tokens=True, truncation=True)
            return min(len(encoded["input_ids"]), max_length)

        with mock.patch("scripts.g1_reranker_preflight.assert_pair_fits",
                        silently_truncating_gate):
            with self.assertRaisesRegex(ValueError, "NOT enforced"):
                probe_truncation_refusal(512)

    def test_the_probe_refuses_a_gate_that_never_counts_special_tokens(self):
        def no_specials_gate(tokenizer, query, passage, *, max_length=512):
            encoded = tokenizer(query, passage, add_special_tokens=False, truncation=False)
            count = len(encoded["input_ids"])
            if count > max_length:
                raise RerankerBudgetExceeded("over")
            return count

        with mock.patch("scripts.g1_reranker_preflight.assert_pair_fits",
                        no_specials_gate):
            with self.assertRaisesRegex(ValueError, "special tokens"):
                probe_truncation_refusal(512)

    def test_the_probe_refuses_a_gate_that_asks_for_truncation(self):
        def truncation_requesting_gate(tokenizer, query, passage, *, max_length=512):
            encoded = tokenizer(query, passage, add_special_tokens=True, truncation=True)
            count = len(encoded["input_ids"])
            if count > max_length:
                raise RerankerBudgetExceeded("over")
            return count

        with mock.patch("scripts.g1_reranker_preflight.assert_pair_fits",
                        truncation_requesting_gate):
            with self.assertRaisesRegex(ValueError, "truncation=False"):
                probe_truncation_refusal(512)

    def test_the_probe_refuses_a_gate_that_miscounts_the_boundary(self):
        def off_by_one_gate(tokenizer, query, passage, *, max_length=512):
            encoded = tokenizer(query, passage, add_special_tokens=True, truncation=False)
            count = len(encoded["input_ids"])
            if count > max_length:
                raise RerankerBudgetExceeded("over")
            return count - 1

        with mock.patch("scripts.g1_reranker_preflight.assert_pair_fits",
                        off_by_one_gate):
            with self.assertRaisesRegex(ValueError, "miscounted"):
                probe_truncation_refusal(512)

    def test_the_probe_rejects_a_nonsensical_budget(self):
        for value in (0, -1, None, 512.0, True, "512"):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "max_length"):
                    probe_truncation_refusal(value)

    def test_a_manifest_asking_for_truncation_is_refused(self):
        manifest = _manifest()
        for policy in ("truncate", "longest_first", "silent", True, None):
            with self.subTest(policy=policy):
                changed = json.loads(MANIFEST.read_text(encoding="utf-8"))
                changed["reranker"]["truncation_policy"] = policy
                with self.assertRaisesRegex(ValueError, "truncation_policy"):
                    build_reranker_plan(changed, lock=_lock(), receipt=None)
        self.assertEqual(manifest["reranker"]["truncation_policy"], "reject")


class G1RerankerLockTests(unittest.TestCase):
    def test_the_locked_bundle_digest_is_recomputed_not_trusted(self):
        manifest = _manifest()
        locked = verify_reranker_lock(_lock(), manifest["chunking"])
        self.assertEqual(
            locked["bundle_sha256"],
            "106026bd67083a718560195b2b0fd67a71cfcfb6d7b8d45b8042958e0c56a2eb",
        )
        self.assertIs(locked["bundle_digest_recomputed"], True)
        self.assertEqual(locked["repo_id"], "BAAI/bge-reranker-v2-m3")
        self.assertEqual(locked["revision"], "953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e")
        self.assertEqual(locked["file_count"], 4)
        # Deux fichiers de configuration n'ont pas d'empreinte : le dire.
        self.assertEqual(locked["files_without_sha256_pin"],
                         ["config.json", "tokenizer_config.json"])
        self.assertIs(locked["file_sha256_pins_complete"], False)
        self.assertIs(locked["local_files_present_verified"], False)
        self.assertIs(locked["checkpoint_bytes_verified"], False)

    def test_a_tampered_file_entry_breaks_the_bundle_digest(self):
        lock = _lock()
        lock["files"][1]["sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            verify_reranker_lock(lock, _manifest()["chunking"])

    def test_an_extra_or_missing_lock_key_is_named(self):
        lock = _lock()
        lock["measured_vram_gib"] = 1.09
        with self.assertRaisesRegex(ValueError, "measured_vram_gib"):
            verify_reranker_lock(lock, _manifest()["chunking"])
        lock = _lock()
        del lock["license"]
        with self.assertRaisesRegex(ValueError, "license"):
            verify_reranker_lock(lock, _manifest()["chunking"])

    def test_an_extra_key_inside_a_file_entry_is_named(self):
        lock = _lock()
        lock["files"][0]["download_url"] = "https://example.invalid/config.json"
        with self.assertRaisesRegex(ValueError, "download_url"):
            verify_reranker_lock(lock, _manifest()["chunking"])

    def test_the_file_set_is_exact_and_the_offending_path_is_named(self):
        lock = _lock()
        lock["files"].append({"path": "special_tokens_map.json", "size": 1,
                              "sha256": None, "git_oid": "0" * 40})
        with self.assertRaisesRegex(ValueError, "special_tokens_map.json"):
            verify_reranker_lock(lock, _manifest()["chunking"])
        lock = _lock()
        removed = [entry for entry in lock["files"] if entry["path"] != "tokenizer.json"]
        lock["files"] = removed
        with self.assertRaisesRegex(ValueError, "tokenizer.json"):
            verify_reranker_lock(lock, _manifest()["chunking"])

    def test_an_unpinned_tokenizer_or_weight_digest_is_refused(self):
        for path in ("tokenizer.json", "model.safetensors"):
            with self.subTest(path=path):
                lock = _lock()
                for entry in lock["files"]:
                    if entry["path"] == path:
                        entry["sha256"] = None
                with self.assertRaisesRegex(ValueError, path):
                    verify_reranker_lock(lock, _manifest()["chunking"])

    def test_the_embedding_lock_cannot_stand_in_for_the_reranker_lock(self):
        embedding_lock = json.loads(EMBEDDING_LOCK.read_text(encoding="utf-8"))
        with self.assertRaises(ValueError):
            verify_reranker_lock(embedding_lock, _manifest()["chunking"])

    def test_a_chunking_tokenizer_from_another_repo_or_revision_is_refused(self):
        manifest = _manifest()
        chunking = dict(manifest["chunking"], tokenizer="BAAI/bge-m3")
        with self.assertRaisesRegex(ValueError, "different vocabulary"):
            verify_reranker_lock(_lock(), chunking)
        chunking = dict(manifest["chunking"],
                        tokenizer_revision="not-the-locked-revision")
        with self.assertRaisesRegex(ValueError, "locked reranker revision"):
            verify_reranker_lock(_lock(), chunking)

    def test_a_foreign_bundle_hash_kind_is_refused(self):
        lock = _lock()
        lock["bundle_hash_kind"] = "sha256-of-concatenated-files"
        with self.assertRaisesRegex(ValueError, "bundle_hash_kind"):
            verify_reranker_lock(lock, _manifest()["chunking"])

    def test_a_short_revision_is_refused(self):
        lock = _lock()
        lock["revision"] = "953dc6f"
        with self.assertRaisesRegex(ValueError, "40-hex"):
            verify_reranker_lock(lock, _manifest()["chunking"])


class G1CandidateFunnelTests(unittest.TestCase):
    def test_the_pinned_funnel_is_forty_plus_forty_to_twenty_to_eight(self):
        manifest = _manifest()
        funnel = verify_candidate_funnel(
            manifest["hybrid"], manifest["retrieval"], manifest["reranker"],
        )
        self.assertEqual(funnel["dense_candidates"], 40)
        self.assertEqual(funnel["sparse_candidates"], 40)
        self.assertEqual(funnel["reranker_candidates"], 20)
        self.assertEqual(funnel["top_k"], 8)
        self.assertEqual(funnel["fusion"], "weighted_reciprocal_rank_fusion")
        self.assertEqual(funnel["fusion_k"], 60)
        self.assertEqual(funnel["deduplication_key"], "chunk_id")
        # Sous l'hypothèse conditionnelle de deux listes pleines, la fusion
        # va de 40 (recouvrement total) à 80 (listes disjointes).
        self.assertEqual(funnel["nominal_fused_pool_min_if_both_lists_full"], 40)
        self.assertEqual(funnel["nominal_fused_pool_max_if_both_lists_full_and_disjoint"], 80)
        self.assertEqual(funnel["forward_passes_per_query_max"], 20)
        self.assertIs(funnel["funnel_recall_approved"], False)

    def test_pinned_limits_do_not_claim_actual_query_results(self):
        manifest = _manifest()
        funnel = verify_candidate_funnel(
            manifest["hybrid"], manifest["retrieval"], manifest["reranker"],
        )
        self.assertEqual(funnel["fused_pool_min_possible"], 0)
        self.assertEqual(funnel["nominal_fused_pool_min_if_both_lists_full"], 40)
        self.assertIsNone(funnel["actual_dense_count"])
        self.assertIsNone(funnel["actual_sparse_count"])
        self.assertIsNone(funnel["actual_fused_pool_size"])
        self.assertIsNone(funnel["actual_reranked_count"])
        self.assertIsNone(funnel["actual_top_k_count"])
        self.assertIs(funnel["funnel_fill_verified"], False)

    def test_a_funnel_wider_than_its_worst_case_pool_is_refused(self):
        manifest = _manifest()
        hybrid = dict(manifest["hybrid"], reranker_candidates=41)
        with self.assertRaisesRegex(ValueError, "cannot be filled"):
            verify_candidate_funnel(hybrid, manifest["retrieval"], manifest["reranker"])

    def test_top_k_above_the_scored_candidates_is_refused(self):
        manifest = _manifest()
        retrieval = dict(manifest["retrieval"], top_k=21)
        with self.assertRaisesRegex(ValueError, "cannot return more than it scored"):
            verify_candidate_funnel(manifest["hybrid"], retrieval, manifest["reranker"])

    def test_forward_pass_count_follows_the_batch_size_it_is_given(self):
        manifest = _manifest()
        for batch, expected in ((1, 20), (2, 10), (3, 7), (20, 1), (64, 1)):
            with self.subTest(batch=batch):
                funnel = verify_candidate_funnel(
                    manifest["hybrid"], manifest["retrieval"], {"batch_size": batch},
                )
                self.assertEqual(funnel["forward_passes_per_query_max"], expected)

    def test_funnel_counts_must_be_positive_ints(self):
        manifest = _manifest()
        for field, value in (("dense_candidates", 0), ("sparse_candidates", True),
                             ("reranker_candidates", 20.0), ("fusion_k", None)):
            with self.subTest(field=field):
                hybrid = dict(manifest["hybrid"])
                hybrid[field] = value
                with self.assertRaisesRegex(ValueError, field):
                    verify_candidate_funnel(hybrid, manifest["retrieval"],
                                            manifest["reranker"])


class G1MeasuredVramTests(unittest.TestCase):
    def test_capacity_is_never_presented_as_a_consumption(self):
        block = measured_vram(_receipt())
        self.assertEqual(block["card_capacity_vram_gib"], 44.423828125)
        self.assertIs(block["card_capacity_is_not_a_consumption"], True)
        self.assertEqual(block["reranker_peak_allocated_vram_gib"], 1.0978736877441406)
        self.assertEqual(block["embedding_peak_allocated_vram_gib"], 1.1083498001098633)
        self.assertEqual(
            block["reranker_peak_source"],
            "data/results/bge_m3_human_154_execution_receipt.json"
            "#report.reranker.peak_allocated_vram_gib",
        )
        self.assertEqual(
            block["card_capacity_source"],
            "data/results/bge_m3_human_154_execution_receipt.json"
            "#report.hardware.vram_gib",
        )

    def test_the_two_stage_peaks_are_never_summed_anywhere_in_the_plan(self):
        plan = build_reranker_plan(_manifest(), lock=_lock(), receipt=_receipt())
        forbidden = 1.0978736877441406 + 1.1083498001098633

        def numbers(node):
            if isinstance(node, bool):
                return []
            if isinstance(node, (int, float)):
                return [node]
            if isinstance(node, dict):
                return [value for item in node.values() for value in numbers(item)]
            if isinstance(node, list):
                return [value for item in node for value in numbers(item)]
            return []

        found = numbers(plan)
        self.assertIn(1.0978736877441406, found)
        for value in found:
            self.assertNotAlmostEqual(float(value), forbidden, places=6)
        self.assertNotIn(repr(forbidden), json.dumps(plan))
        self.assertIsNone(plan["measured_vram"]["simultaneous_peak_vram_gib"])
        self.assertIs(plan["measured_vram"]["simultaneous_peak_measured"], False)
        self.assertIs(plan["measured_vram"]["peaks_must_not_be_summed"], True)
        self.assertIs(plan["measured_vram"]["coexistence_with_vllm_fraction_approved"],
                      False)

    def test_a_missing_receipt_degrades_to_nulls_not_to_invented_numbers(self):
        block = measured_vram(None)
        self.assertIs(block["receipt_present"], False)
        for key in ("reranker_peak_allocated_vram_gib",
                    "embedding_peak_allocated_vram_gib",
                    "card_capacity_vram_gib", "simultaneous_peak_vram_gib"):
            self.assertIsNone(block[key], key)

    def test_a_non_float_vram_figure_is_refused(self):
        receipt = _receipt()
        receipt["report"]["reranker"]["peak_allocated_vram_gib"] = "1.09"
        with self.assertRaisesRegex(ValueError, "peak_allocated_vram_gib"):
            measured_vram(receipt)
        receipt = _receipt()
        receipt["report"]["hardware"]["vram_gib"] = 44
        with self.assertRaisesRegex(ValueError, "vram_gib"):
            measured_vram(receipt)

    def test_non_finite_or_negative_vram_evidence_is_refused(self):
        for path in (("reranker", "peak_allocated_vram_gib"),
                     ("embedding", "peak_allocated_vram_gib"),
                     ("hardware", "vram_gib")):
            for value in (float("nan"), float("inf"), -1.0):
                with self.subTest(path=path, value=value):
                    receipt = _receipt()
                    receipt["report"][path[0]][path[1]] = value
                    with self.assertRaisesRegex(ValueError, path[1]):
                        measured_vram(receipt)
        receipt = _receipt()
        receipt["report"]["hardware"]["vram_gib"] = 0.0
        with self.assertRaisesRegex(ValueError, "vram_gib"):
            measured_vram(receipt)
        json.dumps(measured_vram(_receipt()), allow_nan=False)


    def test_stage_peak_cannot_exceed_reported_card_capacity(self):
        for stage in ("reranker", "embedding"):
            with self.subTest(stage=stage):
                receipt = _receipt()
                receipt["report"][stage]["peak_allocated_vram_gib"] = 1000.0
                with self.assertRaisesRegex(ValueError, "peak_allocated_vram_gib.*vram_gib"):
                    measured_vram(receipt)
        receipt = _receipt()
        receipt["report"]["hardware"]["vram_gib"] = 0.5
        with self.assertRaisesRegex(ValueError, "peak_allocated_vram_gib.*vram_gib"):
            measured_vram(receipt)
        receipt = _receipt()
        receipt["report"]["hardware"]["vram_gib"] = max(
            receipt["report"][stage]["peak_allocated_vram_gib"]
            for stage in ("reranker", "embedding"))
        measured_vram(receipt)  # boundary equality is physically possible

class G1MeasuredRunCrossCheckTests(unittest.TestCase):
    def test_the_measured_run_agrees_with_the_pinned_contract(self):
        manifest = _manifest()
        budget = verify_token_budget(manifest["chunking"], manifest["reranker"])
        check = cross_check_receipt(_receipt(), manifest["chunking"],
                                    manifest["reranker"], budget)
        self.assertEqual(check["observed_max_pair_tokens"], 427)
        self.assertEqual(check["observed_pair_headroom_tokens"], 512 - 427)
        self.assertEqual(check["observed_max_chunk_tokens"], 384)
        # Les chunks ont atteint exactement le plafond : la saturation du
        # contrat n'est pas théorique du côté passage.
        self.assertIs(check["observed_chunks_reached_passage_cap"], True)
        self.assertEqual(check["rejected_pairs"], 0)
        self.assertIs(check["refusal_path_exercised_in_measured_run"], False)
        # Le reçu déclare lui-même la troncature non instrumentée.
        self.assertIsNone(check["truncated_pairs"])
        self.assertEqual(check["truncated_pairs_measurement"],
                         "not_instrumented_inside_flag_reranker_compute_score")
        self.assertIs(check["truncation_enforcement_at_model_boundary_verified"], False)

    def test_a_receipt_disagreeing_with_the_manifest_is_refused(self):
        manifest = _manifest()
        budget = verify_token_budget(manifest["chunking"], manifest["reranker"])
        for key, value in (("max_length", 1024), ("truncation_policy", "truncate")):
            with self.subTest(key=key):
                receipt = _receipt()
                receipt["report"]["reranker"][key] = value
                with self.assertRaisesRegex(ValueError, key):
                    cross_check_receipt(receipt, manifest["chunking"],
                                        manifest["reranker"], budget)

    def test_a_receipt_whose_chunking_drifted_is_refused(self):
        manifest = _manifest()
        budget = verify_token_budget(manifest["chunking"], manifest["reranker"])
        receipt = _receipt()
        receipt["report"]["chunking"]["passage_max_tokens"] = 256
        with self.assertRaisesRegex(ValueError, "passage_max_tokens"):
            cross_check_receipt(receipt, manifest["chunking"],
                                manifest["reranker"], budget)

    def test_an_observed_pair_above_max_length_contradicts_the_reject_policy(self):
        manifest = _manifest()
        budget = verify_token_budget(manifest["chunking"], manifest["reranker"])
        receipt = _receipt()
        receipt["report"]["reranker"]["maximum_observed_pair_tokens"] = 513
        with self.assertRaisesRegex(ValueError, "contradicts its own contract"):
            cross_check_receipt(receipt, manifest["chunking"],
                                manifest["reranker"], budget)

    def test_unattested_zero_truncations_cannot_verify_boundary_enforcement(self):
        """A number in a receipt cannot attest where/how it was measured."""
        manifest = _manifest()
        budget = verify_token_budget(manifest["chunking"], manifest["reranker"])
        receipt = _receipt()
        receipt["report"]["reranker"]["truncated_pairs"] = 0
        check = cross_check_receipt(receipt, manifest["chunking"],
                                    manifest["reranker"], budget)
        self.assertIs(check["truncation_enforcement_at_model_boundary_verified"], False)

    def test_positive_truncations_contradict_reject_and_cannot_verify_enforcement(self):
        manifest = _manifest()
        budget = verify_token_budget(manifest["chunking"], manifest["reranker"])
        receipt = _receipt()
        receipt["report"]["reranker"]["truncated_pairs"] = 1
        with self.assertRaisesRegex(ValueError, "truncated_pairs"):
            cross_check_receipt(receipt, manifest["chunking"],
                                manifest["reranker"], budget)

    def test_malformed_rejected_pairs_cannot_certify_any_refusal(self):
        manifest = _manifest()
        budget = verify_token_budget(manifest["chunking"], manifest["reranker"])
        for value in (None, True, False, -1, 3.0, "3", [], {}):
            with self.subTest(value=value):
                receipt = _receipt()
                receipt["report"]["reranker"]["rejected_pairs"] = value
                with self.assertRaisesRegex(ValueError, "rejected_pairs"):
                    cross_check_receipt(receipt, manifest["chunking"],
                                        manifest["reranker"], budget)
        receipt = _receipt()
        del receipt["report"]["reranker"]["rejected_pairs"]
        with self.assertRaisesRegex(ValueError, "rejected_pairs"):
            cross_check_receipt(receipt, manifest["chunking"],
                                manifest["reranker"], budget)

    def test_a_run_that_rejected_pairs_reports_the_path_as_exercised(self):
        manifest = _manifest()
        budget = verify_token_budget(manifest["chunking"], manifest["reranker"])
        receipt = _receipt()
        receipt["report"]["reranker"]["rejected_pairs"] = 3
        check = cross_check_receipt(receipt, manifest["chunking"],
                                    manifest["reranker"], budget)
        self.assertIs(check["refusal_path_exercised_in_measured_run"], True)


class G1RerankerPlanTests(unittest.TestCase):
    def test_the_plan_pins_fp16_batch_one_max_length_and_the_reject_policy(self):
        plan = build_reranker_plan(_manifest(), lock=_lock(), receipt=_receipt())
        self.assertEqual(plan["stage"], "R3")
        self.assertIs(plan["executed"], False)
        reranker = plan["reranker"]
        self.assertEqual(reranker["repo_id"], "BAAI/bge-reranker-v2-m3")
        self.assertEqual(reranker["revision"],
                         "953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e")
        self.assertEqual(reranker["precision"], "fp16")
        self.assertIs(reranker["use_fp16"], True)
        self.assertEqual(reranker["batch_size"], 1)
        self.assertEqual(reranker["max_length"], 512)
        self.assertEqual(reranker["truncation_policy"], "reject")
        self.assertEqual(reranker["device_requested"], "cuda")
        self.assertIs(reranker["device_available_on_this_host"], False)

    def test_the_plan_is_a_construction_recipe_never_an_invocation(self):
        plan = build_reranker_plan(_manifest(), lock=_lock(), receipt=_receipt())
        construction = plan["construction"]
        self.assertEqual(construction["class"], "FlagEmbedding.FlagReranker")
        self.assertEqual(construction["kwargs"], {"use_fp16": True, "device": "cuda"})
        self.assertEqual(construction["compute_score_kwargs"],
                         {"batch_size": 1, "max_length": 512, "normalize": True})
        self.assertEqual(construction["budget_gate_before_scoring"],
                         "rag_hermes.reranker_budget.assert_pair_fits")
        self.assertIs(plan["gpu_execution_performed"], False)

    def test_every_unmeasured_claim_in_the_plan_is_flagged_false(self):
        plan = build_reranker_plan(_manifest(), lock=_lock(), receipt=_receipt())

        def walk(node, path=""):
            found = {}
            if isinstance(node, dict):
                for key, value in node.items():
                    here = f"{path}.{key}" if path else key
                    if key.endswith(("_approved", "_verified")):
                        found[here] = value
                    found.update(walk(value, here))
            return found

        flags = walk(plan)
        self.assertGreaterEqual(len(flags), 9)
        for name, value in flags.items():
            with self.subTest(flag=name):
                self.assertIs(value, False)
        for expected in ("token_contract.token_budget_approved",
                         "candidate_funnel.funnel_recall_approved",
                         "reranker_lock.checkpoint_bytes_verified",
                         "tokenizer_runtime.tokenizer_identity_verified",
                         "measured_vram.coexistence_with_vllm_fraction_approved",
                         "measured_run_cross_check."
                         "truncation_enforcement_at_model_boundary_verified",
                         "reranker_checkpoint_verified",
                         "fp16_numerics_approved",
                         "reranked_quality_approved"):
            self.assertIn(expected, flags)

    def test_the_tokenizer_runtime_is_reported_honestly_not_faked(self):
        status = tokenizer_runtime_status()
        self.assertIs(status["tokenizer_bytes_available"], False)
        self.assertIs(status["tokenizer_identity_verified"], False)
        self.assertIs(status["real_token_counts_measured"], False)
        self.assertEqual(status["tokenizers_version_required"], "0.22.2")
        self.assertIs(
            status["tokenizers_version_matches_required"],
            status["tokenizers_version_installed"] == "0.22.2",
        )
        self.assertIsInstance(status["tokenizers_importable"], bool)

    def test_tokenizer_status_degrades_without_the_library(self):
        with mock.patch("scripts.g1_reranker_preflight.importlib.util.find_spec",
                        return_value=None):
            status = tokenizer_runtime_status()
        self.assertIs(status["tokenizers_importable"], False)
        self.assertIsNone(status["tokenizers_version_installed"])
        self.assertIs(status["tokenizers_version_matches_required"], False)

    def test_an_extra_or_missing_manifest_key_is_refused_and_named(self):
        for section, key, value in (("chunking", "max_chunk_chars", 2048),
                                    ("reranker", "normalize", True),
                                    ("hybrid", "mmr_lambda", 0.5),
                                    ("retrieval", "stage_note", "R3bis"),
                                    ("models", "generator_lock", "x.json")):
            with self.subTest(section=section, key=key):
                changed = json.loads(MANIFEST.read_text(encoding="utf-8"))
                changed[section][key] = value
                with self.assertRaisesRegex(ValueError, key):
                    build_reranker_plan(changed, lock=_lock(), receipt=None)
        for section, key in (("chunking", "overlap_tokens"),
                             ("reranker", "precision"),
                             ("hybrid", "fusion_k"),
                             ("retrieval", "reranked")):
            with self.subTest(section=section, missing=key):
                changed = json.loads(MANIFEST.read_text(encoding="utf-8"))
                del changed[section][key]
                with self.assertRaisesRegex(ValueError, key):
                    build_reranker_plan(changed, lock=_lock(), receipt=None)

    def test_pinned_values_cannot_drift_even_when_the_key_set_is_exact(self):
        for section, key, value in (("reranker", "precision", "fp32"),
                                    ("reranker", "batch_size", 8),
                                    ("hybrid", "fusion", "reciprocal_rank_fusion"),
                                    ("hybrid", "fusion_k", 20),
                                    ("hybrid", "dense_weight", 2.0),
                                    ("hybrid", "deduplication_key", "doc_id"),
                                    ("retrieval", "stage", "R2"),
                                    ("retrieval", "top_k", 5),
                                    ("retrieval", "reranked", False),
                                    ("chunking", "overlap_tokens", 32)):
            with self.subTest(section=section, key=key):
                changed = json.loads(MANIFEST.read_text(encoding="utf-8"))
                changed[section][key] = value
                with self.assertRaisesRegex(ValueError, key):
                    build_reranker_plan(changed, lock=_lock(), receipt=None)

    def test_an_int_weight_is_not_the_pinned_float_weight(self):
        changed = json.loads(MANIFEST.read_text(encoding="utf-8"))
        changed["hybrid"]["dense_weight"] = 1
        with self.assertRaisesRegex(ValueError, "dense_weight"):
            build_reranker_plan(changed, lock=_lock(), receipt=None)

    def test_the_arithmetic_refusal_wins_over_the_drift_refusal(self):
        """Re-pinning to an infeasible triple must say why, not just 'unexpected'."""
        changed = json.loads(MANIFEST.read_text(encoding="utf-8"))
        changed["chunking"]["passage_max_tokens"] = 448
        with self.assertRaisesRegex(ValueError, "cannot fit"):
            build_reranker_plan(changed, lock=_lock(), receipt=None)

    def test_another_campaign_manifest_cannot_be_used_as_g1(self):
        changed = json.loads(MANIFEST.read_text(encoding="utf-8"))
        changed["protocol"]["configuration"] = "G0"
        with self.assertRaisesRegex(ValueError, "identity"):
            build_reranker_plan(changed, lock=_lock(), receipt=None)
        changed = json.loads(MANIFEST.read_text(encoding="utf-8"))
        changed["job_id"] = "g1-rag-human-154-intermediate-v3"
        with self.assertRaisesRegex(ValueError, "identity"):
            build_reranker_plan(changed, lock=_lock(), receipt=None)

    def test_a_relocated_reranker_lock_reference_is_refused(self):
        changed = json.loads(MANIFEST.read_text(encoding="utf-8"))
        changed["models"]["reranker_lock"] = "manifests/locks/bge-m3.lock.json"
        with self.assertRaisesRegex(ValueError, "reranker_lock"):
            build_reranker_plan(changed, lock=_lock(), receipt=None)

    def test_a_non_mapping_manifest_is_a_typed_refusal(self):
        for payload in (None, [], "g1", 7, [{"job_id": "g1"}]):
            with self.subTest(payload=payload):
                with self.assertRaisesRegex(ValueError, "manifest"):
                    build_reranker_plan(payload, lock=_lock(), receipt=None)

    def test_a_plan_without_a_receipt_still_builds_and_says_so(self):
        plan = build_reranker_plan(_manifest(), lock=_lock(), receipt=None)
        self.assertIs(plan["measured_vram"]["receipt_present"], False)
        self.assertIs(plan["measured_run_cross_check"]["receipt_present"], False)
        self.assertIs(
            plan["measured_run_cross_check"][
                "truncation_enforcement_at_model_boundary_verified"],
            False,
        )
        self.assertEqual(plan["token_contract"]["headroom_tokens"], 0)

    def test_the_plan_is_json_serialisable_for_a_machine_consumer(self):
        plan = build_reranker_plan(_manifest(), lock=_lock(), receipt=_receipt())
        self.assertEqual(json.loads(json.dumps(plan, sort_keys=True)), plan)


class G1RerankerPreflightCliTests(unittest.TestCase):
    def _run(self, cwd, env=None, timeout=60):
        return subprocess.run(
            [sys.executable, "-m", "scripts.g1_reranker_preflight"],
            cwd=cwd, capture_output=True, text=True, timeout=timeout,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", **(env or {})},
        )

    def test_cli_prints_a_plan_without_touching_a_gpu(self):
        completed = self._run(ROOT, env={"PYTHONPATH": str(ROOT)})
        self.assertEqual(completed.returncode, 0, completed.stderr)
        plan = json.loads(completed.stdout)
        self.assertEqual(plan["stage"], "R3")
        self.assertIs(plan["executed"], False)
        self.assertIs(plan["gpu_execution_performed"], False)
        self.assertIs(plan["truncation_refusal_probe"]["over_budget_pair_refused"], True)
        self.assertEqual(plan["token_contract"]["declared_worst_case_pair_tokens"], 512)
        self.assertEqual(plan["token_contract"]["headroom_tokens"], 0)

    def _sandbox(self, tmp, *, manifest_bytes=None, lock_bytes=None):
        sandbox = Path(tmp) / "clone"
        (sandbox / "scripts").mkdir(parents=True)
        for relative in ("scripts/g1_reranker_preflight.py",
                         "scripts/g1_vllm_preflight.py"):
            (sandbox / relative).write_bytes((ROOT / relative).read_bytes())
        (sandbox / "manifests/gpu").mkdir(parents=True)
        (sandbox / "manifests/locks").mkdir(parents=True)
        (sandbox / "manifests/gpu/g1-human-154.json").write_bytes(
            manifest_bytes if manifest_bytes is not None
            else MANIFEST.read_bytes())
        (sandbox / "manifests/locks/bge-reranker-v2-m3.lock.json").write_bytes(
            lock_bytes if lock_bytes is not None else LOCK.read_bytes())
        # rag_hermes vient du dépôt ; le sandbox précède ROOT dans sys.path, donc
        # ce sont bien les artefacts du sandbox qui sont lus.
        return self._run(sandbox, env={"PYTHONPATH": f"{sandbox}{os.pathsep}{ROOT}"})

    def test_cli_runs_against_a_sandbox_without_the_receipt(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            completed = self._sandbox(tmp)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        plan = json.loads(completed.stdout)
        self.assertIs(plan["measured_vram"]["receipt_present"], False)
        self.assertIsNone(plan["measured_vram"]["reranker_peak_allocated_vram_gib"])

    def test_cli_refuses_an_infeasible_token_contract_without_a_traceback(self):
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        manifest["chunking"]["passage_max_tokens"] = 448
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            completed = self._sandbox(
                tmp, manifest_bytes=json.dumps(manifest).encode("utf-8"))
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(completed.stdout, "")
        self.assertNotIn("Traceback", completed.stderr)
        # Marqueur POSITIF : sans lui un ModuleNotFoundError passerait le test.
        self.assertIn("prevol reranker G1 refuse", completed.stderr)
        self.assertIn("576", completed.stderr)

    def test_cli_refuses_a_json_array_manifest_without_an_attribute_error(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            completed = self._sandbox(tmp, manifest_bytes=b"[]")
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(completed.stdout, "")
        self.assertNotIn("Traceback", completed.stderr)
        self.assertNotIn("AttributeError", completed.stderr)
        self.assertIn("prevol reranker G1 refuse", completed.stderr)
        self.assertIn("manifest", completed.stderr)

    def test_cli_refuses_a_tampered_lock_without_a_traceback(self):
        lock = json.loads(LOCK.read_text(encoding="utf-8"))
        lock["bundle_sha256"] = "0" * 64
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            completed = self._sandbox(tmp, lock_bytes=json.dumps(lock).encode("utf-8"))
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(completed.stdout, "")
        self.assertNotIn("Traceback", completed.stderr)
        self.assertIn("prevol reranker G1 refuse", completed.stderr)
        self.assertIn("digest mismatch", completed.stderr)

    def test_cli_refuses_a_deeply_nested_manifest_without_a_traceback(self):
        depth = 16000
        payload = ("[" * depth + "]" * depth).encode("ascii")
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            completed = self._sandbox(tmp, manifest_bytes=payload)
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(completed.stdout, "")
        self.assertNotIn("Traceback", completed.stderr)
        self.assertIn("prevol reranker G1 refuse", completed.stderr)

    def test_the_repository_artifacts_are_not_mutated_by_the_preflight(self):
        before = {path: path.read_bytes() for path in (MANIFEST, LOCK, RECEIPT)}
        completed = self._run(ROOT, env={"PYTHONPATH": str(ROOT)})
        self.assertEqual(completed.returncode, 0, completed.stderr)
        for path, payload in before.items():
            self.assertEqual(path.read_bytes(), payload, path)


if __name__ == "__main__":
    unittest.main()
