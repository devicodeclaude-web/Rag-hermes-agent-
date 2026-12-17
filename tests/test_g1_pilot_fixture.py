"""A small diagnostic pilot; never a quality benchmark or a human-154 rerun."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "data/fixtures/g1-structured-window-pilot.json"
CORPUS = ROOT / "data/generated/hermes_public_documents-human-154.jsonl"
DATASETS = (
    ROOT / "data/benchmark/dataset-v2-human-154.jsonl",
    ROOT / "data/benchmark/dataset-v2.jsonl",
)


class G1PilotFixtureTests(unittest.TestCase):
    def test_is_pinned_disjoint_and_checks_only_generation_with_fixed_windows(self):
        fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.assertEqual(fixture["status"], "exploratory_llm_draft_not_quality_eligible")
        self.assertEqual(fixture["scope"], "fixed_window_generation_only_not_retrieval_or_g1")
        self.assertEqual(fixture["corpus_sha256"], hashlib.sha256(CORPUS.read_bytes()).hexdigest())
        documents = {
            doc["document_id"]: doc
            for doc in (json.loads(line) for line in CORPUS.read_text(encoding="utf-8").splitlines())
        }
        old_cases = [
            json.loads(line)
            for dataset in DATASETS
            for line in dataset.read_text(encoding="utf-8").splitlines()
        ]
        used_ids = {
            doc_id
            for case in old_cases
            for key in ("relevant_document_ids", "distractor_document_ids")
            for doc_id in case.get(key, [])
        } | {
            span["document_id"] for case in old_cases
            for span in case.get("relevance_spans", [])
        }
        old_questions = {case["question"].casefold().strip() for case in old_cases}
        cases = fixture["cases"]
        self.assertEqual(len(cases), 4)
        self.assertEqual(len({case["pilot_id"] for case in cases}), 4)
        by_question = {}
        for case in cases:
            self.assertNotIn(case["question"].casefold().strip(), old_questions)
            self.assertIn(case["window_document_id"], documents)
            self.assertNotIn(case["window_document_id"], used_ids)
            self.assertIn(case["window_excerpt"], documents[case["window_document_id"]]["content"])
            self.assertTrue(case["window_excerpt"].strip())
            self.assertIn(case["expected"], ("answered", "abstained"))
            by_question.setdefault(case["question"], []).append(case)
        self.assertEqual(len(by_question), 2)
        for pair in by_question.values():
            self.assertEqual({case["expected"] for case in pair}, {"answered", "abstained"})
            self.assertEqual(len({case["window_document_id"] for case in pair}), 2)
            answered = next(case for case in pair if case["expected"] == "answered")
            refused = next(case for case in pair if case["expected"] == "abstained")
            self.assertIn(answered["answer_anchor"], answered["window_excerpt"])
            self.assertNotIn(answered["answer_anchor"], refused["window_excerpt"])
            self.assertEqual(refused["answer_anchor"], answered["answer_anchor"])


if __name__ == "__main__":
    unittest.main()
