#!/usr/bin/env python3
"""Run the G1 RAG campaign and publish its autonomous execution receipt.

Mirrors scripts/run_closed_book_campaign.py: the G1 worker
(scripts/run_g1_campaign.py) writes a staging report to RAG_G1_OUTPUT, and
run_with_receipt turns it into the only consumable artifact, a self-verifying
gpu_execution_receipt.v2 embedding the complete G1 report.

External only (GPU + live Qdrant). The corpus must already be ingested into the
manifest's Qdrant collection (docs/g1-campaign-runbook-fr.md, step 1). The
OpenAI-compatible generator endpoint must be reachable:
  export RAG_GENERATOR_BASE_URL=http://127.0.0.1:8000/v1   # local vLLM
  export RAG_GENERATOR_MODEL=qwen2.5-7b-instruct            # served model name
  # optional, never recorded in the receipt:
  export RAG_GENERATOR_API_KEY=...

base_url and model are recorded in the receipt environment for provenance; the
API key is inherited from the ambient environment and is deliberately NOT part of
the audited environment dict.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

from rag_hermes.abstention_calibration import (
    read_repository_json_snapshot,
    repository_file_attestation,
    require_code_revision,
)
from rag_hermes.execution_receipt import run_with_receipt
from scripts.run_g1_campaign import _check_generator_alias, _check_generator_url

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "data/results"


def _attested_g1_inputs(manifest: dict[str, object]) -> list[Path]:
    corpus = manifest.get("corpus")
    if not isinstance(corpus, dict):
        raise ValueError("G1 manifest must define a corpus object")
    questions = corpus.get("questions")
    if not isinstance(questions, str) or not questions:
        raise ValueError("G1 manifest corpus.questions is invalid")
    documents = corpus.get("documents")
    if not isinstance(documents, list) or not documents:
        raise ValueError("G1 manifest corpus.documents is invalid")
    candidates = [ROOT / questions]
    candidates.extend(ROOT / str(document) for document in documents)
    protected: list[Path] = []
    for candidate in candidates:
        attestation = repository_file_attestation(ROOT, candidate)
        protected.append((ROOT / attestation["path"]).resolve())
    return protected


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Run the G1 RAG campaign and publish its autonomous execution "
            "receipt; the staging report path is non consommable."
        )
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=ROOT / "manifests/gpu/g1-human-154.json",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=RESULTS / "g1_human_154_report.json",
        help="Staging path; removed after receipt publication.",
    )
    parser.add_argument(
        "--receipt",
        type=Path,
        default=RESULTS / "g1_human_154_execution_receipt.json",
        help="Only final consumable artifact; embeds the complete G1 report.",
    )
    parser.add_argument("--code-revision", required=True)
    args = parser.parse_args()

    revision = require_code_revision(args.code_revision)
    manifest_payload, manifest_attestation = read_repository_json_snapshot(
        ROOT, args.manifest
    )
    manifest = (ROOT / manifest_attestation["path"]).resolve()
    protected_paths = [manifest, *_attested_g1_inputs(manifest_payload)]
    output = args.output.resolve(strict=False)
    receipt = args.receipt.resolve(strict=False)

    base_url = os.environ.get("RAG_GENERATOR_BASE_URL")
    model = os.environ.get("RAG_GENERATOR_MODEL")
    if not base_url or not model:
        raise SystemExit(
            "set RAG_GENERATOR_BASE_URL and RAG_GENERATOR_MODEL before running "
            "(OpenAI-compatible endpoint served by vLLM)"
        )
    _check_generator_alias(manifest_payload["generator"], model)
    try:
        _check_generator_url(base_url)
    except ValueError:
        # A rejected preflight is not a new run. Do not silently destroy a
        # valid historical receipt just because the next invocation is invalid.
        raise ValueError(
            "generator URL rejected before any run; an existing receipt is "
            "from a previous run and must not be used for this attempt"
        ) from None

    index_snapshot_sha = os.environ.get("RAG_G1_INDEX_SNAPSHOT_SHA256", "")
    if re.fullmatch(r"[0-9a-f]{64}", index_snapshot_sha) is None:
        raise ValueError("RAG_G1_INDEX_SNAPSHOT_SHA256 must be 64 lowercase hex")
    command = [sys.executable, str(ROOT / "scripts/run_g1_campaign.py")]
    environment = {
        "PYTHONPATH": str(ROOT),
        "PYTHONHASHSEED": "1542026",
        "RAG_G1_MANIFEST": str(manifest),
        "RAG_G1_MANIFEST_PATH": manifest_attestation["path"],
        "RAG_G1_MANIFEST_SHA256": manifest_attestation["sha256"],
        "RAG_G1_INDEX_SNAPSHOT_SHA256": index_snapshot_sha,
        "RAG_G1_OUTPUT": str(output),
        "RAG_CODE_REVISION": revision,
        "RAG_EXECUTION_RECEIPT": str(receipt),
        # Recorded in the receipt for provenance (never the API key):
        "RAG_GENERATOR_BASE_URL": base_url,
        "RAG_GENERATOR_MODEL": model,
    }
    return run_with_receipt(
        command,
        cwd=ROOT,
        environment=environment,
        report_path=output,
        receipt_path=receipt,
        approved_results_directory=RESULTS,
        protected_paths=protected_paths,
    )


if __name__ == "__main__":
    raise SystemExit(main())
