#!/usr/bin/env python3
"""Scanne les fichiers traques par git et refuse toute alerte NON QUALIFIEE.

Sortie :
- alerte non qualifiee       -> a corriger, ou a qualifier dans la liste
                                d'exemption APRES revue humaine (le sha256 a
                                reporter est affiche) ;
- entree d'exemption perimee -> a retirer, elle ne protege plus rien.

Exit 1 dans les deux cas. La liste d'exemption n'enregistre jamais la valeur
detectee, seulement son sha256 : voir rag_hermes/secret_scan.py.
"""
from __future__ import annotations

import sys
from pathlib import Path

from rag_hermes.secret_scan import ALLOWLIST_FILENAME, AllowlistError, scan_repository

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    try:
        report = scan_repository(ROOT)
    except AllowlistError as exc:
        sys.stderr.write(f"ECHEC : {ALLOWLIST_FILENAME} invalide : {exc}\n")
        return 1

    for finding in report.findings:
        sys.stderr.write(
            f"SECRET {finding.rule} {finding.path}:{finding.line} "
            f"{finding.preview} sha256={finding.sha256}\n"
        )
    for entry in report.unused_entries:
        sys.stderr.write(
            f"EXEMPTION PERIMEE {entry.path} sha256={entry.sha256} ({entry.reason})\n"
        )

    if report.findings:
        sys.stderr.write(
            f"\nECHEC : {len(report.findings)} alerte(s) non qualifiee(s). "
            "Corrigez la valeur, ou qualifiez-la dans "
            f"{ALLOWLIST_FILENAME} avec une justification relue.\n"
        )
    if report.unused_entries:
        sys.stderr.write(
            f"\nECHEC : {len(report.unused_entries)} exemption(s) perimee(s) "
            f"dans {ALLOWLIST_FILENAME} : retirez-les.\n"
        )
    if not report.ok:
        return 1

    print(
        f"OK : {report.scanned_files} fichiers traques scannes, "
        "aucune alerte non qualifiee, aucune exemption perimee."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
