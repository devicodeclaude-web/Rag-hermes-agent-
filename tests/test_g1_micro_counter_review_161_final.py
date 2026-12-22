"""Falsification CPU du journal de la PR #161 au SHA a5cb414 (sans réseau)."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts.run_g1_micro_diagnostic import (
    IDS, PrivateJournal, read_private_journal, summarize_private_journal,
)


class JournalSemanticDuplicationTests(unittest.TestCase):
    def test_second_citation_verdict_for_same_case_fails_closed(self):
        """Deux verdicts contraires pour le même cas ne forment pas un run complet."""
        with TemporaryDirectory(dir=Path.home()) as directory:
            path = Path(directory) / "journal.jsonl"
            journal = PrivateJournal(path)
            try:
                for index, case_id in enumerate(IDS, 1):
                    journal.append({"kind": "call", "case_id": case_id, "call": index,
                                    "failed": False, "transport_attempts": 1})
                    journal.append({"kind": "stage", "case_id": case_id,
                                    "call": 2 * index - 1, "stage": "generation", "status": "ok"})
                    journal.append({"kind": "stage", "case_id": case_id,
                                    "call": 2 * index, "stage": "citations", "status": "ok"})
                # Une ligne distincte (index différent) porte un verdict contraire
                # pour le même étage du même cas. Le lecteur ne doit pas valider
                # le marqueur de fin, ni publier deux verdicts de citation.
                journal.append({"kind": "stage", "case_id": IDS[0],
                                "call": 17, "stage": "citations", "status": "error"})
                journal.append({"kind": "run_complete", "generator_call_count": 8,
                                "counts": {"answered": 8}})
            finally:
                journal.close()
            try:
                state = read_private_journal(path)
                summary = summarize_private_journal(path)
            except ValueError as exc:
                self.assertRegex(str(exc), "duplicate")
            else:
                self.assertFalse(
                    state["complete"],
                    f"forged journal complete={state['complete']}; "
                    f"citations={summary['stage_counts'].get('citations')}",
                )
                self.assertFalse(summary["complete"])


if __name__ == "__main__":
    unittest.main()
