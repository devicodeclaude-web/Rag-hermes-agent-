#!/usr/bin/env python3
"""Run the paired strict-citations benchmark against an operator-supplied model.

No model is installed or started by this script. --preflight makes NO requests.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from rag_hermes.generator_strict_benchmark import (
    prepare_cases, preflight_private_output, run_pair, strict_marker_window_count,
)

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "data/benchmark/dataset-v2-human-154.jsonl"
CORPUS = ROOT / "data/generated/hermes_public_documents-human-154.jsonl"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True,
                        help="Existing private (0700) directory OUTSIDE the repository")
    parser.add_argument("--base-url", help="OpenAI-compatible /v1 endpoint (HTTPS or loopback)")
    parser.add_argument("--model", help="Model identifier requested from the endpoint")
    parser.add_argument("--preflight", action="store_true", help="Validate only, no requests or writes")
    parser.add_argument("--allow-descriptive-only", action="store_true",
                        help="Allow two paid descriptive runs even when strict cannot change a fixed completion")
    args = parser.parse_args()
    if not args.preflight and (not args.base_url or not args.model):
        parser.error("--base-url and --model are required for an actual run")
    cases = prepare_cases(DATASET.read_bytes(), CORPUS.read_bytes())
    marker_windows = strict_marker_window_count(cases)
    for mode in ("off", "on"):
        preflight_private_output(args.output_dir / f"strict-{mode}.jsonl", repo_root=ROOT)
    if args.preflight:
        print(json.dumps({
            "preflight_only": True, "model_requests": 0,
            "cases": len(cases), "answerable": sum(not case.should_abstain for case in cases),
            "strict_marker_window_count": marker_windows,
            "comparison_scope": "descriptive_only_no_causal_strict_effect_estimate",
            "dataset_sha256": cases[0].dataset_sha256,
            "corpus_sha256": cases[0].corpus_sha256,
            "classification": "exploratory_oracle_window_not_g1_not_quality_eligible",
        }, ensure_ascii=False))
        return 0
    if marker_windows == 0 and not args.allow_descriptive_only:
        parser.error("strict citations cannot change a fixed completion on these windows; "
                     "use --allow-descriptive-only to explicitly permit paid descriptive runs")
    off, on = run_pair(cases, base_url=args.base_url, model=args.model,
                       api_key=os.environ.get("RAG_GENERATOR_API_KEY", ""),
                       output_dir=args.output_dir, repo_root=ROOT)
    # The private files include raw completions and ten examples; stdout does not.
    for report in (off, on):
        public = {key: value for key, value in report.items()
                  if key != "false_abstention_examples"}
        print(json.dumps(public, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
