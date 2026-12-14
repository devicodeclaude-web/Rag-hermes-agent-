#!/usr/bin/env python3
"""Summarize declared G1 failure codes from a v2 receipt without exposing text.

Usage: PYTHONPATH=. python scripts/summarize_g1_receipt.py --receipt <path>
This is not a GPU run, causal diagnosis, or quality verdict.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from rag_hermes.execution_receipt import load_consumable_receipt_v2
from rag_hermes.g1_receipt_diagnostics import summarize_g1_receipt


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--receipt", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        result = summarize_g1_receipt(load_consumable_receipt_v2(args.receipt))
    except (OSError, ValueError):
        print("invalid G1 v2 receipt or report", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
