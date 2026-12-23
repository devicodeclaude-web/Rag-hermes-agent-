"""Contre-revue globale du SHA d6c7ac4 : transitions et cohérence des sorties.

RED intentionnel : aucune correction du noyau, aucun endpoint, aucun GPU.
"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts.run_g1_micro_diagnostic import (
    IDS, PrivateJournal, read_private_journal, run_micro, run_micro_to_private,
    summarize_private_journal,
)
from tests.test_g1_micro_diagnostic import _BoundFixture, _micro_cases


class GlobalJournalStateCounterReview(unittest.TestCase):
    def test_replay_ne_valide_pas_generation_apres_retrieval_en_echec(self):
        """Une transition retrieval:error -> generation:ok est impossible sur G1."""
        with TemporaryDirectory(dir=Path.home()) as directory:
            path = Path(directory) / "replay.jsonl"
            records = []
            index = 0
            for number, case_id in enumerate(IDS, 1):
                for stage, status in (
                    ("retrieval", "error" if number == 1 else "ok"),
                    ("generation", "ok"), ("citations", "ok"),
                ):
                    index += 1
                    records.append({"kind": "stage", "case_id": case_id,
                                    "call": index, "stage": stage, "status": status})
                records.append({"kind": "call", "case_id": case_id, "call": number,
                                "failed": False, "transport_attempts": 1})
            records.append({"kind": "run_complete", "generator_call_count": 8,
                            "counts": {"answered": 8}})
            path.write_bytes(b"".join((json.dumps(record) + "\n").encode()
                                      for record in records))
            self.assertFalse(read_private_journal(path)["complete"])
            self.assertFalse(summarize_private_journal(path)["complete"])

    def test_executor_injecte_ne_peut_valider_une_phase_echouee(self):
        """Même l'écriture incrémentale ne transforme pas un échec en succès."""
        with TemporaryDirectory(dir=Path.home()) as directory:
            path = Path(directory) / "run.jsonl"
            journal = PrivateJournal(path)
            def execute(selected, bounded):
                for case in selected:
                    execute.stage_observer(case["question"], "retrieval",
                                           "error" if case is selected[0] else "ok", 0.0)
                    bounded(case["question"], ())
                return {"terminal_statuses": [
                    {"case_id": case["case_id"], "status": "answered"}
                    for case in selected], "answer_records": [
                    {"case_id": case["case_id"], "answer": "citation [S1]"}
                    for case in selected]}
            execute.stage_observer = None
            try:
                result = run_micro(_micro_cases(), execute,
                                   lambda question, evidence: "citation [S1]",
                                   1200, journal=journal)
                self.assertFalse(result["private"]["complete"])
                self.assertFalse(read_private_journal(path)["complete"])
            finally:
                journal.close()

    def test_chemin_audite_fenetre_vide_annonce_incomplet_au_public(self):
        """Un vrai executor G1 peut finir 8 cas sans aucun appel générateur."""
        with TemporaryDirectory(dir=Path.home()) as directory:
            base = Path(directory)
            fixture = _BoundFixture(base)
            try:
                fixture.query.points = []  # audit intact ; requêtes sans hit
                journal = base / "journal.jsonl"
                report = base / "report.json"
                public = run_micro_to_private(
                    _micro_cases(), fixture.executor(),
                    lambda question, evidence: "réponse [S1]",
                    report, 1200, journal_path=journal,
                )
                self.assertEqual(public["generator_call_count"], 0)
                self.assertEqual(public["counts"], {"backend_error": 8})
                self.assertFalse(read_private_journal(journal)["complete"])
                self.assertFalse(json.loads(report.read_text())["complete"])
                self.assertIs(public["complete"], False)
            finally:
                fixture.stop()
