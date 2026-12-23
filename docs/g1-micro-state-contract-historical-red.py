"""Contrat d'automate unique et réconciliation des trois surfaces publiées.

Ces tests couvrent le correctif de la cinquième contre-revue : une phase amont
en échec interdit toute phase aval réussie, et le journal, le rapport privé et
le résumé public doivent porter le MÊME verdict de complétude. Aucun GPU,
aucun index réel, aucun appel modèle : fausses dépendances uniquement.
"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts.run_g1_micro_diagnostic import (
    IDS, _reconcile_completeness, run_micro_to_private,
)
from tests.test_g1_micro_diagnostic import _BoundFixture, _micro_cases


def _complete_run(directory: Path):
    """Exécute le chemin audité nominal et rend (public, rapport, journal)."""
    fixture = _BoundFixture(directory)
    try:
        report = directory / "report.json"
        journal = directory / "journal.jsonl"
        public = run_micro_to_private(
            _micro_cases(), fixture.executor(),
            lambda question, evidence: "réponse [S1]",
            report, 1200, journal_path=journal,
        )
        return public, report, journal
    finally:
        fixture.stop()


class PublicCompletenessContractTests(unittest.TestCase):
    def test_le_resume_public_porte_le_verdict_de_completude(self):
        """Un lecteur du seul résumé public doit voir si la campagne a fini."""
        with TemporaryDirectory(dir=Path.home()) as directory:
            public, report, _ = _complete_run(Path(directory))
            self.assertIs(public["complete"], True)
            self.assertIs(json.loads(report.read_text())["complete"], True)
            self.assertEqual(public["generator_call_count"], len(IDS))

    def test_un_resume_sans_verdict_est_refuse(self):
        """Publier des comptes sans dire si le run a fini est une panne."""
        with TemporaryDirectory(dir=Path.home()) as directory:
            base = Path(directory)
            public, report, journal = _complete_run(base)
            del public["complete"]
            with self.assertRaises(ValueError):
                _reconcile_completeness(public, report, journal)

    def test_un_rapport_prive_contradictoire_est_refuse(self):
        """Le rapport privé réécrit ne peut pas démentir le résumé publié."""
        with TemporaryDirectory(dir=Path.home()) as directory:
            base = Path(directory)
            public, report, journal = _complete_run(base)
            altered = json.loads(report.read_text())
            altered["complete"] = False
            report.write_text(json.dumps(altered), encoding="utf-8")
            with self.assertRaises(ValueError):
                _reconcile_completeness(public, report, journal)

    def test_un_journal_contradictoire_est_refuse(self):
        """Un journal tronqué après coup ne peut pas rester résumé complet."""
        with TemporaryDirectory(dir=Path.home()) as directory:
            base = Path(directory)
            public, report, journal = _complete_run(base)
            lines = journal.read_text(encoding="utf-8").splitlines()
            journal.write_text("\n".join(lines[:-1]) + "\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                _reconcile_completeness(public, report, journal)


class UpstreamFailureTransitionTests(unittest.TestCase):
    def test_un_echec_amont_interdit_une_phase_aval_reussie(self):
        """retrieval:error ne peut pas précéder generation:ok ni citations:ok."""
        from scripts.run_g1_micro_diagnostic import _consistent_stages
        calls = [{"case_id": case_id, "call": number, "failed": False}
                 for number, case_id in enumerate(IDS, 1)]
        stages = []
        index = 0
        for number, case_id in enumerate(IDS, 1):
            for stage, status in (("retrieval", "error" if number == 1 else "ok"),
                                  ("generation", "ok"), ("citations", "ok")):
                index += 1
                stages.append({"case_id": case_id, "call": index,
                               "stage": stage, "status": status})
        self.assertFalse(_consistent_stages(calls, stages, None))

    def test_un_echec_amont_tolere_une_phase_aval_en_echec(self):
        """Un rejet strict de citation reste journalisable après un échec."""
        from scripts.run_g1_micro_diagnostic import _consistent_stages
        calls = [{"case_id": case_id, "call": number, "failed": True,
                  "failure_code": "CITATIONS"}
                 for number, case_id in enumerate(IDS, 1)]
        stages = []
        index = 0
        for case_id in IDS:
            for stage in ("generation", "citations"):
                index += 1
                stages.append({"case_id": case_id, "call": index,
                               "stage": stage, "status": "error"})
        self.assertTrue(_consistent_stages(calls, stages, None))


if __name__ == "__main__":
    unittest.main()
