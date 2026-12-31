"""Contre-revue indépendante du SHA ca8ba40 (PR #161) — tests ADVERSARIAUX.

Ces tests ne décrivent pas le comportement actuel : ils décrivent le
comportement que le corps de PR et `docs/g1-micro-cpu-preflight.md`
REVENDIQUENT. Ceux marqués `BLOQUANT` sont RED sur ca8ba40 et reproduisent un
défaut ; les autres confirment par exécution une affirmation vérifiée.

Aucun GPU, aucun index réel, aucun endpoint : transports et exécuteurs factices
uniquement. Rien ici n'atteste un modèle, un index servi ou une qualité.
"""
from pathlib import Path
import json
import os
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from rag_hermes.generator import ABSTENTION_ANSWER
from scripts.run_g1_micro_diagnostic import (
    IDS, InstrumentedGenerator, PrivateJournal, classify_transport,
    read_private_journal, run_micro, run_micro_to_private,
    summarize_private_journal,
)
from tests.test_g1_micro_diagnostic import _micro_cases

_UNCITED = json.dumps({"choices": [{"message": {"content": "prose sans source"},
                                    "finish_reason": "stop"}]}).encode()
_ABSTAINED = json.dumps({"choices": [{"message": {"content": ABSTENTION_ANSWER}}]}).encode()


class _PrivateDir(unittest.TestCase):
    """Les journaux doivent naître hors de tout worktree Git, sous un parent privé."""

    def setUp(self):
        temp = TemporaryDirectory(dir=Path.home())
        self.addCleanup(temp.cleanup)
        self.private = Path(temp.name)

    def journal(self, name="journal.jsonl"):
        journal = PrivateJournal(self.private / name)
        self.addCleanup(journal.close)
        return journal

    def instrumented(self, raw):
        return InstrumentedGenerator("http://127.0.0.1:8000/v1", "fixture",
                                     lambda request, *, timeout: raw)

    @staticmethod
    def _rejecting_executor(status, *, answer_records=None):
        """Exécuteur qui épuise les huit appels PUIS rend `status` pour chaque cas.

        Il n'ajoute aucun `answer_records` par défaut : c'est précisément la
        condition sous laquelle le garde-fou de contradiction de ca8ba40 ne
        s'exécute pas.
        """
        def execute(selected, bounded):
            for case in selected:
                try:
                    bounded(case["question"], ())
                except Exception:  # la panne est OBSERVÉE au seam, puis masquée
                    pass
            body = {"terminal_statuses": [{"case_id": case["case_id"], "status": status}
                                          for case in selected]}
            if answer_records is not None:
                body["answer_records"] = answer_records(selected)
            return body
        return execute


class SeamFailureIsNeverRecodedTests(_PrivateDir):
    """BLOQUANT 1 — une panne observée au seam ne doit jamais devenir un succès.

    `run_micro` n'exécute son garde-fou « le verdict citations contredit le
    statut terminal » QUE si le corps rendu contient un `answer_records` de
    longueur huit (scripts/run_g1_micro_diagnostic.py:628-648). Un corps qui
    omet ce champ — ou le rend d'une autre longueur — échappe au garde-fou,
    alors que le journal du MÊME run a déjà consigné huit échecs `CITATIONS`.
    """

    def test_seam_citation_failure_is_never_published_as_answered(self):
        journal = self.journal("answered.jsonl")
        generator = self.instrumented(_UNCITED)
        with self.assertRaises(ValueError):
            run_micro(_micro_cases(), self._rejecting_executor("answered"),
                      generator, 1200, journal=journal)

    def test_seam_citation_failure_is_never_recoded_as_abstention(self):
        """La panne reste au dénominateur : jamais une abstention."""
        journal = self.journal("abstained.jsonl")
        generator = self.instrumented(_UNCITED)
        with self.assertRaises(ValueError):
            run_micro(_micro_cases(), self._rejecting_executor("abstained"),
                      generator, 1200, journal=journal)

    def test_misaligned_answer_records_are_refused_not_silently_skipped(self):
        """Sept enregistrements pour huit cas doivent fermer, pas désarmer le garde."""
        journal = self.journal("short.jsonl")
        generator = self.instrumented(_UNCITED)
        with self.assertRaises(ValueError):
            run_micro(_micro_cases(),
                      self._rejecting_executor(
                          "answered",
                          answer_records=lambda selected: [
                              {"case_id": case["case_id"]} for case in selected[:7]],
                      ),
                      generator, 1200, journal=journal)

    def test_the_guard_does_fire_when_answer_records_are_present(self):
        """Témoin VERT : avec `answer_records` complet, le garde-fou mord bien."""
        journal = self.journal("guarded.jsonl")
        generator = self.instrumented(_UNCITED)
        with self.assertRaisesRegex(ValueError, "contradicts the terminal status"):
            run_micro(_micro_cases(),
                      self._rejecting_executor(
                          "answered",
                          answer_records=lambda selected: [
                              {"case_id": case["case_id"]} for case in selected],
                      ),
                      generator, 1200, journal=journal)

    def test_the_journal_of_the_bypassed_run_records_the_real_failures(self):
        """Témoin VERT : le journal, lui, reste honnête (huit CITATIONS)."""
        journal = self.journal("honest.jsonl")
        generator = self.instrumented(_UNCITED)
        try:
            run_micro(_micro_cases(), self._rejecting_executor("answered"),
                      generator, 1200, journal=journal)
        except ValueError:
            pass
        journal.close()
        summary = summarize_private_journal(journal.path)
        self.assertEqual(summary["failed_count"], len(IDS))
        self.assertEqual(summary["failure_codes"], {"CITATIONS": len(IDS)})


class PrivateReportCompletenessTests(_PrivateDir):
    """BLOQUANT 2 — `complete` du rapport privé est une constante, pas une preuve.

    scripts/run_g1_micro_diagnostic.py:666 écrit `"complete": True` sans jamais
    le dériver d'une observation. C'est la même classe de défaut que celle
    corrigée dans `_journal_is_complete` : la complétude déclarée par un
    marqueur. Le journal du même run conclut `complete=false`.
    """

    @staticmethod
    def _never_calls_generator(selected, _bounded):
        # Exhausted windows can finish with backend_error and no generator call;
        # an answered status without a call is now rejected before publication.
        return {"terminal_statuses": [{"case_id": case["case_id"], "status": "backend_error"}
                                      for case in selected]}

    def test_private_report_does_not_claim_completeness_without_any_call(self):
        journal = self.journal("zero.jsonl")
        result = run_micro(_micro_cases(), self._never_calls_generator,
                           lambda question, evidence: "ok [S1]", 1200, journal=journal)
        journal.close()
        self.assertEqual(result["public"]["generator_call_count"], 0)
        self.assertFalse(read_private_journal(journal.path)["complete"])
        # Le rapport privé ne doit pas se déclarer complet quand son propre
        # journal, écrit dans le même run, le déclare incomplet.
        self.assertFalse(result["private"]["complete"])

    def test_on_disk_private_report_completeness_matches_the_journal(self):
        report = self.private / "report.json"
        journal = self.private / "report-journal.jsonl"
        run_micro_to_private(_micro_cases(), self._never_calls_generator,
                             lambda question, evidence: "ok [S1]", report, 1200,
                             journal_path=journal)
        saved = json.loads(report.read_text(encoding="utf-8"))
        self.assertEqual(saved["generator_call_count"], 0)
        self.assertEqual(saved["complete"], read_private_journal(journal)["complete"])


class ForgedStageEventTests(_PrivateDir):
    """RÉSERVE — un exécuteur peut forger `generation`/`citations` via l'observateur.

    `record_stage` (scripts/run_g1_micro_diagnostic.py:557-566) accepte
    n'importe quel membre de `_STAGES` de la part de l'observateur installé sur
    l'exécuteur, y compris les deux étages que seul le seam du noyau est censé
    témoigner. Le résumé PUBLIC affiche alors `generation: {"ok": 8}` sans
    qu'aucun appel n'ait eu lieu. Le journal, lui, reste incomplet.
    """

    def test_executor_cannot_report_generation_or_citation_stages_itself(self):
        journal = self.journal("forged.jsonl")

        class ForgingExecutor:
            stage_observer = None

            def __call__(self, selected, _bounded):
                for case in selected:
                    self.stage_observer(case["question"], "generation", "ok", 0.01)
                    self.stage_observer(case["question"], "citations", "ok", 0.0)
                return {"terminal_statuses": [
                    {"case_id": case["case_id"], "status": "answered"}
                    for case in selected]}

        with self.assertRaises(ValueError):
            run_micro(_micro_cases(), ForgingExecutor(),
                      lambda question, evidence: "ok [S1]", 1200, journal=journal)

    def test_the_forged_journal_is_still_reported_incomplete(self):
        """Témoin VERT : l'absence d'enregistrement `call` ferme la porte."""
        journal = self.journal("forged-journal.jsonl")

        class ForgingExecutor:
            stage_observer = None

            def __call__(self, selected, _bounded):
                for case in selected:
                    self.stage_observer(case["question"], "generation", "ok", 0.01)
                    self.stage_observer(case["question"], "citations", "ok", 0.0)
                return {"terminal_statuses": [
                    {"case_id": case["case_id"], "status": "answered"}
                    for case in selected]}

        try:
            run_micro(_micro_cases(), ForgingExecutor(),
                      lambda question, evidence: "ok [S1]", 1200, journal=journal)
        except ValueError:
            pass
        journal.close()
        state = read_private_journal(journal.path)
        self.assertFalse(state["complete"])
        self.assertEqual(state["call_case_ids"], [])


class HiddenTransportRetryTests(_PrivateDir):
    """RÉSERVE confirmée — un retry INTERNE au transport reste invisible.

    Le compteur est posé au-dessus du transport : les réessais effectués DANS
    le callable de transport ne consomment pas le plafond d'un appel par cas et sont
    rapportés `retry_request_count=0`. `docs/g1-micro-cpu-preflight.md:23` le
    reconnaît ; le corps de PR affirme l'inverse. Ce test épingle le fait
    MESURÉ, pas l'affirmation.
    """

    def test_transport_internal_retries_are_not_counted(self):
        endpoint_hits = []

        def retrying_transport(request, *, timeout):
            for _ in range(3):  # réessai caché À L'INTÉRIEUR du transport
                endpoint_hits.append(1)
            return _ABSTAINED

        generator = InstrumentedGenerator("http://127.0.0.1:8000/v1", "fixture",
                                          retrying_transport)

        def execute(selected, bounded):
            for case in selected:
                bounded(case["question"], ())
            return {"terminal_statuses": [
                {"case_id": case["case_id"], "status": "abstained"}
                for case in selected], "answer_records": [
                {"case_id": case["case_id"], "status": "abstained"}
                for case in selected]}

        public = run_micro(_micro_cases(), execute, generator, 1200)["public"]
        self.assertEqual(len(endpoint_hits), 3 * len(IDS))   # requêtes réelles
        self.assertEqual(public["model_request_count"], len(IDS))  # tentatives au seam
        self.assertEqual(public["retry_request_count"], 0)   # réessais « vus »
        self.assertFalse(public["model_calls_real_verified"])

    def test_a_subclass_silently_disables_the_transport_cap(self):
        class Subclassed(InstrumentedGenerator):
            pass

        hits = []

        def transport(request, *, timeout):
            hits.append(1)
            return _ABSTAINED

        generator = Subclassed("http://127.0.0.1:8000/v1", "fixture", transport)

        def execute(selected, bounded):
            for case in selected:
                bounded(case["question"], ())
            return {"terminal_statuses": [
                {"case_id": case["case_id"], "status": "abstained"}
                for case in selected], "answer_records": [
                {"case_id": case["case_id"], "status": "abstained"}
                for case in selected]}

        public = run_micro(_micro_cases(), execute, generator, 1200)["public"]
        self.assertIsNone(generator._request_cap)
        self.assertIsNone(public["model_request_count"])
        self.assertEqual(public["model_request_count_basis"], "not_instrumented")
        self.assertEqual(len(hits), len(IDS))  # seule la borne du seam subsiste


class DirectEvidenceOnlyTests(unittest.TestCase):
    """CONFIRMÉ — aucun code causal n'est déduit d'un texte libre ni d'une borne."""

    def test_free_form_text_never_yields_a_causal_code(self):
        for text in ("CUDA out of memory (OOM)", "context length exceeded",
                     "403 forbidden ACL", "OOM killed by cgroup"):
            with self.subTest(text=text):
                self.assertEqual(classify_transport(error_text=text), "UNKNOWN")

    def test_out_of_range_or_boolean_status_is_not_an_http_observation(self):
        for status in (True, False, 99, 600, 0, -1):
            with self.subTest(status=status):
                self.assertEqual(classify_transport(http_status=status), "UNKNOWN")

    def test_blank_content_is_unknown_not_a_citation_cause(self):
        raw = json.dumps({"choices": [{"message": {"content": "   "}}]}).encode()
        self.assertEqual(
            classify_transport(raw=raw, failure=True, evidence_count=1), "UNKNOWN")


_NETWORK_AUDIT = r'''
import sys, json
tripped = []
def hook(event, args):
    if event.startswith(("socket.", "urllib.")) or event.startswith("http.client"):
        tripped.append(event)
        raise RuntimeError("appel reseau depuis le prevol: " + event)
sys.addaudithook(hook)
from scripts.run_g1_micro_diagnostic import main
code = main()
print(json.dumps({"exit": code, "events": tripped}), file=sys.stderr)
'''


class PreflightHasNoNetworkPathTests(unittest.TestCase):
    """CONFIRMÉ — le CLI n'ouvre aucune socket et ne touche aucun reçu."""

    def test_cli_preflight_runs_under_a_network_denying_audit_hook(self):
        root = Path(__file__).resolve().parents[1]
        completed = subprocess.run(
            [sys.executable, "-c", _NETWORK_AUDIT], cwd=root, capture_output=True,
            env={**os.environ, "PYTHONPATH": ".", "PYTHONDONTWRITEBYTECODE": "1"},
        )
        self.assertEqual(completed.returncode, 0, completed.stderr.decode())
        trace = json.loads(completed.stderr.decode().strip().splitlines()[-1])
        self.assertEqual(trace, {"exit": 0, "events": []})
        payload = json.loads(completed.stdout.decode())
        self.assertFalse(payload["go_live"])
        self.assertEqual(payload["model_calls"], 0)
        self.assertFalse(payload["index_available"])
        self.assertFalse(payload["served_checkpoint_verified"])
        self.assertEqual(payload["case_ids"], list(IDS))

    def test_the_preflight_leaves_every_tracked_receipt_untouched(self):
        root = Path(__file__).resolve().parents[1]
        subprocess.run(
            [sys.executable, "scripts/run_g1_micro_diagnostic.py"], cwd=root,
            capture_output=True, check=True,
            env={**os.environ, "PYTHONPATH": ".", "PYTHONDONTWRITEBYTECODE": "1"},
        )
        dirty = subprocess.run(["git", "status", "--porcelain", "--", "data"],
                               cwd=root, capture_output=True, text=True, check=True)
        self.assertEqual(dirty.stdout, "")


if __name__ == "__main__":
    unittest.main()
