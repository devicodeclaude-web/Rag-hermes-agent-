"""Contrat minimal : chemin G1 audité réel, uniquement doubles CPU."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.run_g1_micro_diagnostic import (
    IDS, PrivateJournal, read_private_journal, run_micro_to_private,
    summarize_private_journal,
)
from tests.test_g1_micro_diagnostic import _BoundFixture, _micro_cases


class MinimalBoundPath(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(dir=Path.home())
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.fixture = _BoundFixture(self.base)
        self.addCleanup(self.fixture.stop)
        self.report = self.base / "report.json"
        self.journal = self.base / "journal.jsonl"

    def run_bound(self, generator=None):
        return run_micro_to_private(
            _micro_cases(), self.fixture.executor(),
            generator or (lambda q, e: "réponse [S1]"),
            self.report, 1200, journal_path=self.journal,
        )

    def test_nominal_observe_l_ordre_reel_et_publie_apres_verification(self):
        public = self.run_bound()
        records = read_private_journal(self.journal)["records"]
        observed = [r["stage"] for r in records
                    if r["kind"] == "stage" and r["case_id"] == IDS[0]]
        self.assertEqual(observed, ["retrieval", "budget", "rerank", "generation", "citations"])
        self.assertEqual(public["execution_state"], "finished")
        self.assertFalse(public["observations_partial"])
        self.assertEqual(public["integrity_state"], "verified")
        self.assertTrue(public["complete"])
        self.assertEqual(json.loads(self.report.read_text())["integrity_state"], "verified")
        # Un lecteur sans le descripteur original ne certifie pas l'origine du journal.
        self.assertEqual(summarize_private_journal(self.journal)["integrity_state"], "unverified")

    def test_audited_journal_missing_one_citation_is_interrupted(self):
        self.run_bound()
        rows = [json.loads(line) for line in self.journal.read_text().splitlines()]
        missing = next(row for row in reversed(rows)
                       if row.get("kind") == "stage" and row.get("stage") == "citations")
        rows.remove(missing)  # dernier verdict : les autres indices restent contigus
        self.journal.write_text("".join(json.dumps(row) + "\n" for row in rows))
        state = read_private_journal(self.journal)
        self.assertFalse(state["complete"])
        self.assertEqual(state["execution_state"], "interrupted")
        self.assertEqual(state["integrity_state"], "unverified")

    def test_missing_citation_is_refused_even_if_coverage_loop_is_bypassed(self):
        import scripts.run_g1_micro_diagnostic as core
        self.run_bound()
        rows = [json.loads(line) for line in self.journal.read_text().splitlines()]
        rows.remove(next(row for row in reversed(rows)
                         if row.get("kind") == "stage" and row.get("stage") == "citations"))
        # Sonde de mutation de la boucle de couverture : le lecteur ne doit pas
        # tomber en KeyError sur un journal pourtant émis par le chemin audité.
        with patch.object(core, "_REQUIRED_CASE_STAGES", ()):
            self.assertFalse(core._journal_is_complete(rows, False))

    def test_a_call_record_without_case_id_is_refused_not_a_crash(self):
        """Le commentaire « never an opaque KeyError » doit valoir sans invariant d'appelant.

        Les deux appelants publics pré-vérifient les identités, donc ce chemin
        n'est pas atteignable depuis `read_private_journal` ; le prédicat reste
        néanmoins appelé directement par les tests et les sondes.
        """
        import scripts.run_g1_micro_diagnostic as core
        self.run_bound()
        rows = [json.loads(line) for line in self.journal.read_text().splitlines()]
        calls = [r for r in rows if r.get("kind") == "call"]
        stages = [r for r in rows if r.get("kind") == "stage"]
        del calls[-1]["case_id"]
        self.assertFalse(core._consistent_stages(calls, stages, None))

    def test_missing_citation_on_audited_publication_is_explicitly_refused(self):
        original = PrivateJournal.append
        def omit_one_citation(journal, record):
            if (record.get("kind") == "stage" and record.get("stage") == "citations"
                    and record.get("case_id") == IDS[-1]):
                return
            return original(journal, record)
        with patch.object(PrivateJournal, "append", omit_one_citation):
            with self.assertRaisesRegex(ValueError, "missing citations stage"):
                self.run_bound()
        self.assertFalse(self.report.exists())
        self.assertEqual(read_private_journal(self.journal)["execution_state"], "interrupted")

    def test_called_case_without_citation_witness_cannot_publish_without_journal(self):
        def omitted_records(selected, bounded):
            for case in selected:
                bounded(case["question"], ())
            return {"terminal_statuses": [
                {"case_id": case["case_id"], "status": "answered"}
                for case in selected]}
        with self.assertRaisesRegex(ValueError, "missing citations stage"):
            run_micro_to_private(_micro_cases(), omitted_records,
                                 lambda q, e: "réponse [S1]", self.report, 1200)
        self.assertFalse(self.report.exists())

    def test_statuts_prives_contradictoires_ne_publient_pas_de_rapport(self):
        def contradictory(selected, bounded):
            for case in selected:
                bounded(case["question"], ())
            return {"terminal_statuses": [
                {"case_id": case["case_id"], "status": "answered"}
                for case in selected], "answer_records": [
                {"case_id": case["case_id"], "status": "backend_error",
                 "failure_code": None} for case in selected]}
        with self.assertRaisesRegex(ValueError, "answer records.*terminal status"):
            run_micro_to_private(_micro_cases(), contradictory,
                                 lambda q, e: "réponse [S1]", self.report, 1200,
                                 journal_path=self.journal)
        self.assertFalse(self.report.exists())
        self.assertEqual(summarize_private_journal(self.journal)["execution_state"],
                         "interrupted")

    def test_reponse_sans_appel_ne_publie_pas_un_rapport_verifie(self):
        def fictive_answers(selected, _generator):
            return {"terminal_statuses": [
                {"case_id": case["case_id"], "status": "answered"}
                for case in selected]}
        with self.assertRaisesRegex(ValueError, "answer.*generator|journal contradicts"):
            run_micro_to_private(_micro_cases(), fictive_answers,
                                 lambda q, e: "réponse [S1]", self.report, 1200,
                                 journal_path=self.journal)
        self.assertFalse(self.report.exists())
        self.assertEqual(summarize_private_journal(self.journal)["execution_state"],
                         "interrupted")

    def test_executeur_injecte_sans_records_ne_publie_pas_answered_sans_temoins(self):
        def answered_without_records(selected, bounded):
            bounded(selected[0]["question"], ())
            return {"terminal_statuses": [
                {"case_id": case["case_id"],
                 "status": "answered" if case == selected[0] else "backend_error"}
                for case in selected]}

        for with_journal in (False, True):
            with self.subTest(with_journal=with_journal):
                report = self.base / f"report-{with_journal}.json"
                journal = self.base / f"journal-{with_journal}.jsonl"
                with self.assertRaisesRegex(ValueError, "micro diagnostic missing citations stage for a generator call"):
                    run_micro_to_private(_micro_cases(), answered_without_records,
                                         lambda q, e: "réponse [S1]", report, 1200,
                                         journal_path=journal if with_journal else None)
                self.assertFalse(report.exists())
                if with_journal:
                    state = read_private_journal(journal)
                    self.assertFalse(state["complete"])
                    self.assertEqual(state["execution_state"], "interrupted")

    def test_fenetre_vide_finit_sans_inventer_huit_appels(self):
        self.fixture.query.points = []
        public = self.run_bound()
        self.assertEqual(public["counts"], {"backend_error": len(IDS)})
        self.assertEqual(public["execution_state"], "finished")
        self.assertTrue(public["observations_partial"])
        self.assertEqual(public["generator_call_count"], 0)
        self.assertFalse(public["complete"])
        self.assertEqual(json.loads(self.report.read_text())["execution_state"], "finished")

    def test_erreur_instrumentation_interrompt_sans_rapport(self):
        original = PrivateJournal.append
        def fail_on_stage(journal, record):
            if record["kind"] == "stage":
                raise OSError("instrumentation SECRET")
            return original(journal, record)
        with patch.object(PrivateJournal, "append", fail_on_stage):
            with self.assertRaisesRegex(OSError, "instrumentation SECRET"):
                self.run_bound()
        self.assertFalse(self.report.exists())
        self.assertTrue(self.journal.exists())
        summary = summarize_private_journal(self.journal)
        self.assertEqual(summary["execution_state"], "interrupted")
        self.assertTrue(summary["observations_partial"])
        self.assertEqual(summary["integrity_state"], "unverified")
        self.assertNotIn("SECRET", json.dumps(summary))

    def test_substitution_par_lien_symbolique_ne_publie_pas_de_rapport(self):
        calls = []
        def generator(q, e):
            calls.append(q)
            if len(calls) == len(IDS):
                os.unlink(self.journal)
                self.journal.symlink_to(self.base / "decoy.jsonl")
            return "réponse [S1]"
        with self.assertRaises(OSError):
            self.run_bound(generator)
        self.assertFalse(self.report.exists())
        self.assertTrue(self.journal.is_symlink())

    def test_substitution_par_fichier_regulier_est_refusee_malgre_meme_contenu(self):
        calls = []
        def generator(q, e):
            calls.append(q)
            if len(calls) == len(IDS):
                os.rename(self.journal, self.base / "original.jsonl")
                (self.base / "journal.jsonl").write_bytes((self.base / "original.jsonl").read_bytes())
            return "réponse [S1]"
        with self.assertRaises(ValueError):
            self.run_bound(generator)
        self.assertFalse(self.report.exists())
        self.assertTrue((self.base / "original.jsonl").exists())

    def test_echec_amont_conserve_le_journal_partiel(self):
        self.fixture.query.fail = True
        with self.assertRaises(RuntimeError):
            self.run_bound()
        self.assertFalse(self.report.exists())
        self.assertEqual(summarize_private_journal(self.journal)["stage_counts"],
                         {"retrieval": {"error": 1}})

    def test_rejet_strict_de_citation_reste_un_echec_et_non_une_abstention(self):
        from scripts.run_g1_micro_diagnostic import InstrumentedGenerator
        raw = json.dumps({"choices": [{"message": {"content": "SECRET sans citation"}}]}).encode()
        generator = InstrumentedGenerator("http://127.0.0.1:8000/v1", "fixture",
                                          lambda request, *, timeout: raw)
        public = self.run_bound(generator)
        self.assertEqual(public["counts"], {"backend_error": len(IDS)})
        self.assertEqual(public["integrity_state"], "verified")
        self.assertEqual(summarize_private_journal(self.journal)["failure_codes"],
                         {"CITATIONS": len(IDS)})
        self.assertNotIn("SECRET", json.dumps(public))

    def test_echec_de_publication_apres_ecriture_ne_laisse_pas_complete_true(self):
        from scripts.run_g1_micro_diagnostic import private_write
        def fail_after_write(path, payload):
            private_write(path, payload)
            raise OSError("publication interrompue")
        with patch("scripts.run_g1_micro_diagnostic.private_write", fail_after_write):
            with self.assertRaisesRegex(OSError, "publication interrompue"):
                self.run_bound()
        self.assertFalse(self.report.exists())
        self.assertTrue(self.journal.exists())


class ElementaryJournalForm(unittest.TestCase):
    def test_le_module_ne_conserve_pas_d_ordre_theorique_mort(self):
        """Le périmètre réduit ne publie pas une seconde vérité sur le pipeline."""
        from scripts import run_g1_micro_diagnostic as core
        self.assertFalse(hasattr(core, "_STAGE_ORDER"), "ordre théorique encore présent")

    def setUp(self):
        temp = TemporaryDirectory(dir=Path.home())
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "journal.jsonl"

    def test_writer_refuse_un_appel_sans_failed_booleen_et_code_coherent(self):
        journal = PrivateJournal(self.path)
        self.addCleanup(journal.close)
        for invalid in ({}, {"failed": 1}, {"failed": False, "failure_code": "HTTP"},
                        {"failed": True, "failure_code": None}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                journal.append({"kind": "call", "case_id": IDS[0], "call": 1,
                                **invalid})
        self.assertEqual(self.path.read_bytes(), b"")

    def test_reader_ne_valide_pas_champs_manquants_ou_marqueur_sans_comptes(self):
        for call in ({"failed": 1, "failure_code": "HTTP"},
                     {"failed": False, "failure_code": "HTTP"},
                     {"failure_code": "HTTP"}):
            with self.subTest(call=call):
                self.path.write_text(json.dumps({"kind": "call", "case_id": IDS[0],
                                                 "call": 1, **call}) + "\n")
                self.path.chmod(0o600)
                self.assertFalse(read_private_journal(self.path)["complete"])
                self.assertEqual(summarize_private_journal(self.path)["integrity_state"],
                                 "unverified")
        for counts in (None, "missing"):
            with self.subTest(counts=counts):
                marker = {"kind": "run_complete", "generator_call_count": 0}
                if counts is None:
                    marker["counts"] = None
                self.path.write_text(json.dumps(marker) + "\n")
                self.assertFalse(read_private_journal(self.path)["complete"])
                self.assertEqual(summarize_private_journal(self.path)["integrity_state"],
                                 "unverified")

    def test_reader_refuse_le_lien_symbolique(self):
        other = self.path.with_name("other.jsonl")
        other.write_bytes(b"")
        self.path.symlink_to(other)
        with self.assertRaises(OSError):
            read_private_journal(self.path)

    def test_identite_de_cas_non_textuelle_ne_declenche_pas_typeerror(self):
        marker = {"kind": "run_complete", "generator_call_count": 0,
                  "terminal_status_count": len(IDS),
                  "counts": {"backend_error": len(IDS)}}
        for entry in (
            {"kind": "stage", "case_id": [], "call": 1,
             "stage": "generation", "status": "ok"},
            {"kind": "stage", "case_id": [], "call": 1,
             "stage": "citations", "status": "not_applicable"},
            {"kind": "call", "case_id": [], "call": 1, "failed": False},
        ):
            with self.subTest(kind=entry["kind"], stage=entry.get("stage")):
                self.path.write_text(json.dumps(entry) + "\n" + json.dumps(marker) + "\n")
                self.path.chmod(0o600)
                state = read_private_journal(self.path)
                self.assertFalse(state["complete"])
                self.assertEqual(state["execution_state"], "interrupted")
                self.assertEqual(state["integrity_state"], "unverified")

    def test_phase_generation_sans_appel_ne_devient_pas_un_run_termine(self):
        journal = PrivateJournal(self.path)
        self.addCleanup(journal.close)
        journal.append({"kind": "stage", "case_id": IDS[0], "call": 1,
                        "stage": "generation", "status": "ok"})
        journal.append({"kind": "run_complete", "generator_call_count": 0,
                        "terminal_status_count": len(IDS),
                        "counts": {"backend_error": len(IDS)}})
        state = journal.read_written()
        self.assertFalse(state["complete"])
        self.assertEqual(state["execution_state"], "interrupted")
        self.assertEqual(state["integrity_state"], "unverified")

    def test_marqueur_answered_sans_appel_n_est_pas_fin_verifiee(self):
        journal = PrivateJournal(self.path)
        self.addCleanup(journal.close)
        journal.append({"kind": "run_complete", "generator_call_count": 0,
                        "terminal_status_count": len(IDS),
                        "counts": {"answered": len(IDS)}})
        state = journal.read_written()
        self.assertFalse(state["complete"])
        self.assertEqual(state["execution_state"], "interrupted")
        self.assertEqual(state["integrity_state"], "unverified")

    def _partial_cited_journal(self, counts):
        journal = PrivateJournal(self.path)
        self.addCleanup(journal.close)
        journal.append({"kind": "stage", "case_id": IDS[0], "call": 1,
                        "stage": "generation", "status": "ok"})
        journal.append({"kind": "call", "case_id": IDS[0], "call": 1,
                        "failed": False, "failure_code": None})
        journal.append({"kind": "stage", "case_id": IDS[0], "call": 2,
                        "stage": "citations", "status": "ok"})
        journal.append({"kind": "run_complete", "generator_call_count": 1,
                        "terminal_status_count": len(IDS), "counts": counts})
        return journal.read_written()

    def test_journal_partiel_refuse_un_compte_qui_nie_une_citation_reussie(self):
        state = self._partial_cited_journal({"backend_error": len(IDS)})
        self.assertFalse(state["complete"])
        self.assertEqual(state["execution_state"], "interrupted")
        self.assertEqual(state["integrity_state"], "unverified")

    def test_journal_partiel_coherent_ne_devient_pas_complet(self):
        state = self._partial_cited_journal({"answered": 1, "backend_error": len(IDS) - 1})
        self.assertFalse(state["complete"])
        self.assertEqual(state["execution_state"], "finished")
        self.assertEqual(state["integrity_state"], "verified")

    def test_journal_partiel_refuse_answered_gonfle_sans_citation_ok(self):
        for citation in ("error", "not_applicable"):
            with self.subTest(citation=citation):
                journal = PrivateJournal(self.path.with_name(f"{citation}.jsonl"))
                self.addCleanup(journal.close)
                journal.append({"kind": "stage", "case_id": IDS[0], "call": 1,
                                "stage": "generation", "status": "ok"})
                journal.append({"kind": "call", "case_id": IDS[0], "call": 1,
                                "failed": False, "failure_code": None})
                journal.append({"kind": "stage", "case_id": IDS[0], "call": 2,
                                "stage": "citations", "status": citation})
                journal.append({"kind": "run_complete", "generator_call_count": 1,
                                "terminal_status_count": len(IDS),
                                "counts": {"answered": 1, "backend_error": len(IDS) - 1}})
                state = journal.read_written()
                self.assertFalse(state["complete"])
                self.assertEqual(state["execution_state"], "interrupted")
                self.assertEqual(state["integrity_state"], "unverified")

    def test_marqueur_ne_valide_pas_des_indices_de_phase_discontinus(self):
        journal = PrivateJournal(self.path)
        self.addCleanup(journal.close)
        journal.append({"kind": "stage", "case_id": IDS[0], "call": 99,
                        "stage": "retrieval", "status": "ok"})
        journal.append({"kind": "run_complete", "generator_call_count": 0,
                        "terminal_status_count": len(IDS),
                        "counts": {"backend_error": len(IDS)}})
        state = journal.read_written()
        self.assertEqual(state["execution_state"], "interrupted")
        self.assertEqual(state["integrity_state"], "unverified")
