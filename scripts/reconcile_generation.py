#!/usr/bin/env python3
"""Opt-in read-only reconciliation CLI for a reingested generation.

Runs the already-tested reconciliation library against the freshly reingested
generation and prints a safe operator report:

  * ``audit_canonical_copy_index`` is the fail-closed GATE (concordant or not);
  * ``plan_canonical_index_reconciliation`` enumerates missing / unexpected /
    divergent points for a human repair;
  * ``render_divergence_report`` renders point-id shapes and payload FIELD names
    only — never document text, ACL values, the audit key or the anchor digest.

It writes nothing, decides nothing and performs NO cutover (no alias, no
collection swap, no inactive->active): the cutover stays a manual operator
decision after this report. The anchor digest (approved out of band) and the
read-only audit credential come from the ENVIRONMENT, never argv.

Exit codes: 0 concordant; 3 divergences enumerated for repair; 2 error or
ambiguous state (generic message, no leak).
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from rag_hermes.canonical_reconciliation import (
    audit_canonical_copy_index, plan_canonical_index_reconciliation,
    render_divergence_report,
)
from rag_hermes.canonical_registry import CanonicalStoreError


def build_production_context(
    *, url: str, collection: str, audit_api_key: str,
    tokenizer_lock: str, tokenizer_file: str,
    max_passage_tokens: int, overlap_tokens: int,
) -> tuple[Any, Any]:
    """Build a read-only audit client and the pinned chunker (operator-side).

    The audit client is a credential-scoped, read-only unfiltered scroller with
    no mutation method; give it its OWN read-only Qdrant credential. Thin glue
    over already-tested components; not exercised on a GPU-less host — tests
    inject a substitute context.
    """
    from rag_hermes.qdrant_rest import QdrantAuditClient
    from rag_hermes.token_chunking_profile import LockedTokenChunker

    client = QdrantAuditClient(url, timeout=120, api_key=audit_api_key)
    chunker = LockedTokenChunker(
        lock_path=tokenizer_lock, tokenizer_path=tokenizer_file,
        max_passage_tokens=max_passage_tokens, overlap_tokens=overlap_tokens)
    return client, chunker


def main(
    argv: list[str] | None = None, *,
    build_context: Callable[..., tuple[Any, Any]] = build_production_context,
) -> int:
    parser = argparse.ArgumentParser(
        description="Réconciliation en lecture seule d'une génération réingérée "
                    "(aucune bascule : décision opérateur manuelle)",
        epilog="Lus de l'environnement, jamais d'un argument : "
               "RAG_CANONICAL_ANCHOR_SHA256 (ancre canonique approuvée, requis) et "
               "RAG_QDRANT_AUDIT_API_KEY (credential Qdrant LECTURE SEULE ; vide = "
               "Qdrant non authentifié / local uniquement).")
    parser.add_argument("--url", required=True)
    parser.add_argument("--collection", required=True)
    parser.add_argument("--store-dir", required=True,
                        help="répertoire du registre canonique (copie vérifiée contre l'ancre)")
    parser.add_argument("--tokenizer-lock", default="")
    parser.add_argument("--tokenizer-file", default="")
    parser.add_argument("--max-passage-tokens", type=int, default=384)
    parser.add_argument("--overlap-tokens", type=int, default=64)
    parser.add_argument("--page-size", type=int, default=100)
    parser.add_argument("--surplus-budget", type=int, default=1000)
    parser.add_argument("--max-report-entries", type=int, default=200)
    args = parser.parse_args(argv)

    try:
        anchor_sha256 = os.environ.get("RAG_CANONICAL_ANCHOR_SHA256", "")
        audit_api_key = os.environ.get("RAG_QDRANT_AUDIT_API_KEY", "")
        if not anchor_sha256:
            raise ValueError("RAG_CANONICAL_ANCHOR_SHA256 must be set")

        client, chunker = build_context(
            url=args.url, collection=args.collection, audit_api_key=audit_api_key,
            tokenizer_lock=args.tokenizer_lock, tokenizer_file=args.tokenizer_file,
            max_passage_tokens=args.max_passage_tokens, overlap_tokens=args.overlap_tokens,
        )

        common = dict(anchor_sha256=anchor_sha256, client=client,
                      collection=args.collection, chunker=chunker,
                      page_size=args.page_size)
        # Enumerate first (read list for the operator), then run the fail-closed
        # gate. A copy that changed mid-read, a transport fault or a malformed
        # page raises out here and is reported generically (exit 2) — never as a
        # false "concordant".
        plan = plan_canonical_index_reconciliation(
            args.store_dir, surplus_budget=args.surplus_budget, **common)
        report_lines = render_divergence_report(plan, max_entries=args.max_report_entries)
        try:
            audit_canonical_copy_index(args.store_dir, **common)
            concordant = True
        except (ValueError, CanonicalStoreError):
            # The gate refused. Only treat it as an ENUMERATED divergence when
            # the plan (read just before) also saw divergences. If the plan was
            # clean yet the audit refused, the two reads disagree — a copy
            # changed/moved mid-read, an anchor digest that shifted between the
            # reads, or a malformed/looping scroll page — an AMBIGUOUS state,
            # not a repairable enumeration: re-raise so it surfaces as exit 2.
            if plan.is_clean:
                raise
            concordant = False
    except Exception:
        # Never surface the audit key, anchor digest, remote body, document
        # text or ACL values through an error message or traceback.
        print("Réconciliation impossible ou état ambigu : inspecter la copie "
              "canonique et Qdrant ; ne rien basculer.", file=sys.stderr)
        return 2

    for line in report_lines:
        print(line)
    print(json.dumps({
        "status": "reconciliation_report_only_no_cutover",
        "collection": args.collection,
        "concordant": concordant,
        "expected_point_count": plan.expected_point_count,
        "observed_point_count": plan.observed_point_count,
        "missing_count": len(plan.missing_point_ids),
        "unexpected_count": len(plan.unexpected_point_ids),
        "divergent_count": len(plan.divergent_points),
        "next": "operator reviews divergences and decides any cutover manually; "
                "this tool never activates or swaps anything",
    }, ensure_ascii=False))
    return 0 if concordant else 3


if __name__ == "__main__":
    raise SystemExit(main())
