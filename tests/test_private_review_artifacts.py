"""Le dépôt est PUBLIC : les artefacts de revue privés ne doivent pas y entrer.

`data/review/` mêle des lots d'annotation légitimement suivis et des artefacts
privés (clés de levée d'aveugle, grilles nominatives, réponses de relecteurs).
Ces tests verrouillent la séparation : les premiers restent suivis, les seconds
sont ignorés par git, donc hors de portée d'un `git add` distrait.
"""
from __future__ import annotations

import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

#: Chemins représentatifs des artefacts privés, vérifiés comme ignorés.
PRIVATE_SAMPLES = (
    "data/review/g0-full-blind-review-key.json",
    "data/review/g0-reviewers-private-key.json",
    "data/review/g0-closed-book-blind-review-sheet.csv",
    "data/review/g0-reviewer-a-with-sources.csv",
    "data/review/g0-reference-rejudge-1.zip",
)

#: Lots d'annotation qui DOIVENT rester suivis (témoin positif).
TRACKED_SAMPLES = (
    "data/review/dataset-batch2-chunkboundary.csv",
    "data/review/_v3_review_order.json",
)


def is_ignored(relative: str) -> bool:
    result = subprocess.run(
        ["git", "check-ignore", "-q", relative], cwd=ROOT, capture_output=True
    )
    return result.returncode == 0


def tracked_files() -> set[str]:
    out = subprocess.run(
        ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True
    )
    return {line for line in out.stdout.splitlines() if line}


class PrivateReviewArtifactTests(unittest.TestCase):
    def test_private_review_artifacts_are_ignored(self):
        not_ignored = [path for path in PRIVATE_SAMPLES if not is_ignored(path)]
        self.assertEqual(
            not_ignored,
            [],
            "artefacts de revue privés non ignorés sur un dépôt public",
        )

    def test_annotation_batches_stay_tracked(self):
        # Témoin positif : sans lui, une règle trop large ignorerait aussi les
        # lots d'annotation et ce fichier passerait quand même au vert.
        tracked = tracked_files()
        for path in TRACKED_SAMPLES:
            self.assertIn(path, tracked, f"{path} doit rester suivi")
            self.assertFalse(is_ignored(path), f"{path} ne doit pas être ignoré")

    def test_no_de_blinding_key_is_tracked(self):
        leaked = sorted(
            path
            for path in tracked_files()
            if path.startswith("data/review/")
            and ("key.json" in path or "private" in path)
        )
        self.assertEqual(
            leaked, [], "clé de levée d'aveugle suivie par git sur un dépôt public"
        )

    def test_no_g0_review_artifact_is_tracked(self):
        # Le filtre 'key.json|private' ci-dessus laisse passer les grilles
        # nominatives (g0-reviewer-a-with-sources.csv, g0-arbitrage-*) : elles
        # ne contiennent ni l'un ni l'autre motif. Tout le lot G0 est privé,
        # c'est donc le PRÉFIXE qui fait foi.
        leaked = sorted(
            path
            for path in tracked_files()
            if path.startswith("data/review/g0-")
        )
        self.assertEqual(
            leaked,
            [],
            "artefact de revue G0 (clé d'aveugle ou grille nominative) suivi "
            "par git sur un dépôt public",
        )


if __name__ == "__main__":
    unittest.main()
