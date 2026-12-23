"""Falsification CPU du journal de la PR #161 au SHA a5cb414 (sans réseau)."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts.run_g1_micro_diagnostic import (
    IDS, PrivateJournal, _run_is_complete, read_private_journal, summarize_private_journal,
)


class JournalSemanticDuplicationTests(unittest.TestCase):
    def test_second_citation_verdict_for_same_case_fails_closed(self):
        """Deux verdicts contraires pour le même cas ne forment pas un run complet."""
        with TemporaryDirectory(dir=Path.home()) as directory:
            path = Path(directory) / "journal.jsonl"
            journal = PrivateJournal(path)
            try:
                for index, case_id in enumerate(IDS, 1):
                    journal.append({"kind": "stage", "case_id": case_id,
                                    "call": 2 * index - 1, "stage": "generation", "status": "ok"})
                    journal.append({"kind": "stage", "case_id": case_id,
                                    "call": 2 * index, "stage": "citations", "status": "ok"})
                    journal.append({"kind": "call", "case_id": case_id, "call": index,
                                    "failed": False, "transport_attempts": 1})
                # Une ligne distincte (index différent) porte un verdict contraire
                # pour le même étage du même cas. Le lecteur ne doit pas valider
                # le marqueur de fin, ni publier deux verdicts de citation.
                duplicate = {"kind": "stage", "case_id": IDS[0],
                             "call": 17, "stage": "citations", "status": "error"}
                with self.assertRaisesRegex(ValueError, "duplicate"):
                    journal.append(duplicate)
                journal.append({"kind": "run_complete",
                                "generator_call_count": len(IDS),
                                "terminal_status_count": len(IDS),
                                "counts": {"answered": len(IDS)}})
            finally:
                journal.close()
            state = read_private_journal(path)
            summary = summarize_private_journal(path)
            self.assertTrue(state["complete"])
            self.assertEqual(summary["stage_counts"]["citations"], {"ok": len(IDS)})
            # A tampered file bypasses the writer; the reader must still reject it.
            with path.open("ab") as handle:
                handle.write((json.dumps(duplicate) + "\n").encode("utf-8"))
            with self.assertRaisesRegex(ValueError, "duplicate"):
                read_private_journal(path)
            with self.assertRaisesRegex(ValueError, "duplicate"):
                summarize_private_journal(path)

    def test_in_memory_completion_rejects_duplicate_stage(self):
        calls = [{"case_id": case_id, "call": i, "failed": False}
                 for i, case_id in enumerate(IDS, 1)]
        stages = [{"case_id": case_id, "stage": stage, "call": index,
                   "status": "ok"}
                  for index, (case_id, stage) in enumerate(
                      ((case_id, stage) for case_id in IDS
                       for stage in ("generation", "citations")), 1)]
        self.assertTrue(_run_is_complete(calls, stages))
        stages.append({"case_id": IDS[0], "stage": "citations"})
        self.assertFalse(_run_is_complete(calls, stages))


if __name__ == "__main__":
    unittest.main()
