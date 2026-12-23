"""Contre-revue CPU indépendante du journal diagnostique PR #161 @7a6d984.

Spécifications adversariales : aucun réseau, aucun GPU, aucune correction de production.
Les journaux forgés sont des entrées du lecteur, pas des reçus de modèle.
"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts.run_g1_micro_diagnostic import (
    IDS, InstrumentedGenerator, PrivateJournal, read_private_journal, run_micro,
    summarize_private_journal,
)
from tests.test_g1_micro_diagnostic import _micro_cases


class FourthJournalCounterReview(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(dir=Path.home())
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)

    def _records(self, *, status="ok"):
        records = []
        for number, case_id in enumerate(IDS, 1):
            records.extend((
                {"kind": "stage", "case_id": case_id, "call": 2 * number - 1,
                 "stage": "generation", "status": status},
                {"kind": "stage", "case_id": case_id, "call": 2 * number,
                 "stage": "citations", "status": status},
                {"kind": "call", "case_id": case_id, "call": number,
                 "failed": status == "error", "transport_attempts": 1},
            ))
        records.append({"kind": "run_complete", "generator_call_count": len(IDS),
                        "counts": {"answered": len(IDS)}})
        return records

    def _replay(self, records):
        path = self.directory / f"replay-{len(list(self.directory.iterdir()))}.jsonl"
        path.write_bytes(b"".join((json.dumps(record) + "\n").encode()
                                  for record in records))
        path.chmod(0o600)
        return read_private_journal(path), summarize_private_journal(path)

    def test_completion_rejects_stages_for_a_different_call_and_wrong_sequence(self):
        """Un index d'événement absurde ne valide pas les phases observées."""
        records = self._records()
        records[0]["call"] = 999  # cas 1, génération index 999 hors séquence
        state, summary = self._replay(records)
        self.assertFalse(state["complete"], "étage forgé sans appel correspondant")
        self.assertFalse(summary["complete"])

    def test_completion_rejects_citation_before_generation(self):
        """Deux événements contigus mais inversés ne prouvent pas la barrière."""
        records = self._records()
        records[0]["stage"], records[1]["stage"] = "citations", "generation"
        state, summary = self._replay(records)
        self.assertFalse(state["complete"])
        self.assertFalse(summary["complete"])

    def test_completion_rejects_call_before_its_generation_stage(self):
        """L'appel ne peut précéder son propre verdict de génération."""
        records = self._records()
        records[0], records[1], records[2] = records[2], records[0], records[1]
        state, summary = self._replay(records)
        self.assertFalse(state["complete"])
        self.assertFalse(summary["complete"])

    def test_completion_rejects_unhashable_stage_case_without_traceback(self):
        """Un ID de phase forgé ne doit pas faire crasher le lecteur de comptes."""
        records = self._records()
        records[0]["case_id"] = [IDS[0]]
        state, summary = self._replay(records)
        self.assertFalse(state["complete"])
        self.assertFalse(summary["complete"])

    def test_completion_rejects_failed_generation_reported_as_successful_citations(self):
        """Un échec générateur ne peut donner citations ok et answered sur tout le lot."""
        records = self._records()
        first_call = next(row for row in records if row["kind"] == "call")
        first_call["failed"] = True
        first_call["failure_code"] = "CITATIONS"
        state, summary = self._replay(records)
        self.assertFalse(state["complete"], "échec CITATIONS contredit citations=ok")
        self.assertFalse(summary["complete"])

    def test_completion_rejects_marker_counts_contradicting_observed_stages(self):
        """Un marqueur tout-answered ne valide pas un lot entier en citations=error."""
        records = self._records(status="error")
        state, summary = self._replay(records)
        self.assertFalse(state["complete"], "le marqueur contredit les échecs observés")
        self.assertFalse(summary["complete"])

    def test_writer_refuses_stage_after_completion_marker(self):
        """La déclaration finale est terminale, non une ligne au milieu du journal."""
        path = self.directory / "writer.jsonl"
        journal = PrivateJournal(path)
        self.addCleanup(journal.close)
        journal.append({"kind": "run_complete", "generator_call_count": 0,
                        "terminal_status_count": len(IDS),
                        "counts": {"backend_error": len(IDS)}})
        with self.assertRaises(ValueError):
            journal.append({"kind": "stage", "case_id": IDS[0], "call": 1,
                            "stage": "generation", "status": "ok"})

    def test_replay_flags_a_trailing_partial_line_without_claiming_completion(self):
        """Un suffixe tronqué est signalé, sans supprimer les lignes acquittées."""
        path = self.directory / "damaged.jsonl"
        path.write_bytes(b'{"kind":"call","case_id":"m-004-en","call":1}\n'
                         b'{"kind":"stage","case_id":"m-004-en","call":1, '
                         b'"stage":"generation","status":"ok"}\n{"kind":')
        path.chmod(0o600)
        state = read_private_journal(path)
        self.assertTrue(state["truncated_tail"])
        self.assertFalse(state["complete"])

    def test_misordered_live_calls_do_not_publish_a_complete_run(self):
        """Des invocations réelles dans le mauvais ordre n'autorisent pas une fin."""
        cases = _micro_cases()
        def execute(selected, bounded):
            for case in reversed(selected):
                bounded(case["question"], ())
            return {"terminal_statuses": [
                {"case_id": case["case_id"], "status": "answered"}
                for case in selected], "answer_records": [
                {"case_id": case["case_id"], "answer": "citation [S1]"}
                for case in selected]}
        path = self.directory / "reordered.jsonl"
        journal = PrivateJournal(path)
        self.addCleanup(journal.close)
        with self.assertRaises(ValueError):
            run_micro(cases, execute, lambda q, e: "citation [S1]", 1200,
                      journal=journal)

    def test_http_failure_cannot_be_recoded_as_abstention_or_answer(self):
        """La panne HTTP attestée au seam demeure backend_error dans le rapport."""
        for status in ("answered", "abstained"):
            with self.subTest(status=status):
                path = self.directory / f"http-{status}.jsonl"
                journal = PrivateJournal(path)
                self.addCleanup(journal.close)
                def transport(request, *, timeout):
                    raise TimeoutError("down")
                generator = InstrumentedGenerator("http://127.0.0.1:8000/v1",
                                                  "fake", transport)
                def execute(selected, bounded):
                    for case in selected:
                        try:
                            bounded(case["question"], ())
                        except Exception:
                            pass
                    return {"terminal_statuses": [
                        {"case_id": case["case_id"], "status": status}
                        for case in selected], "answer_records": [
                        {"case_id": case["case_id"], "answer": "citation [S1]"}
                        for case in selected]}
                with self.assertRaisesRegex(ValueError, "contradict|failure"):
                    run_micro(_micro_cases(), execute, generator, 1200,
                              journal=journal)

    def test_answer_record_citation_error_cannot_be_terminal_answered(self):
        """Le code exact citations du rapport est contradictoire avec answered."""
        def execute(selected, bounded):
            for case in selected:
                bounded(case["question"], ())
            return {"terminal_statuses": [
                {"case_id": case["case_id"], "status": "answered"}
                for case in selected], "answer_records": [
                {"case_id": case["case_id"],
                 "failure_code": "generator_missing_citations", "answer": None}
                for case in selected]}
        journal = PrivateJournal(self.directory / "records-contradiction.jsonl")
        self.addCleanup(journal.close)
        with self.assertRaisesRegex(ValueError, "contradict"):
            run_micro(_micro_cases(), execute, lambda q, e: "ok [S1]", 1200,
                      journal=journal)
