"""Sixième contre-revue indépendante du SHA c7e88b4 (PR #161) — tests RED.

Objectif : falsifier le nouveau contrat de transition du journal de diagnostic
CPU micro G1 (`_STAGE_ORDER`, `_consistent_stages`, `_reconcile_completeness`).

Aucune correction de production n'est incluse : ces tests décrivent l'invariant
ATTENDU et échouent au SHA contre-revu. Aucun GPU, aucun index réel, aucun
appel modèle : faux clients Qdrant, faux reranker/tokenizer, faux transport.

Chaque classe précise si le défaut touche le CHEMIN AUDITÉ RÉEL (via
`_BoundFixture`, c'est-à-dire le vrai `execute_g1_campaign` câblé sur des faux
clients) ou seulement un journal forgé / un rappel injecté.
"""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts.run_g1_micro_diagnostic import (
    IDS, _STAGE_ORDER, _reconcile_completeness, read_private_journal,
    run_micro_to_private, summarize_private_journal, PrivateJournal,
)
from tests.test_g1_micro_diagnostic import _BoundFixture, _micro_cases

_MARKER_DEFAULT = object()


def _forge_journal(path, per_case, *, counts=_MARKER_DEFAULT, call_overrides=None,
                   drop_failed=()):
    """Écrit un journal JSONL bien formé selon les règles de l'écrivain.

    `per_case(number, case_id)` rend la suite des couples (stage, status) du
    cas ; les index d'évènement de phase sont contigus et les appels suivent
    l'ordre gelé de `IDS`, exactement comme `PrivateJournal` les produirait.
    """
    records = []
    index = 0
    for number, case_id in enumerate(IDS, 1):
        for stage, status in per_case(number, case_id):
            index += 1
            records.append({"kind": "stage", "case_id": case_id, "call": index,
                            "stage": stage, "status": status})
        call = {"kind": "call", "case_id": case_id, "call": number,
                "seconds": 0.01, "transport_attempts": 1}
        if case_id not in drop_failed:
            call["failed"] = False
        if call_overrides is not None:
            call.update(call_overrides(number, case_id) or {})
        records.append(call)
    marker = {"kind": "run_complete", "generator_call_count": len(IDS)}
    marker["counts"] = {"answered": len(IDS)} if counts is _MARKER_DEFAULT else counts
    records.append(marker)
    path.write_bytes(b"".join((json.dumps(record, sort_keys=True) + "\n").encode("utf-8")
                              for record in records))
    return records


def _forge_journal_without_counts(path, per_case):
    """Même journal, mais le marqueur n'a AUCUN champ `counts`."""
    records = _forge_journal(path, per_case)
    records[-1].pop("counts", None)
    path.write_bytes(b"".join((json.dumps(record, sort_keys=True) + "\n").encode("utf-8")
                              for record in records))


def _all_green(_number, _case_id):
    return (("retrieval", "ok"), ("budget", "ok"), ("rerank", "ok"),
            ("generation", "ok"), ("citations", "ok"))


class DeclaredStageOrderMatchesAuditedPipeline(unittest.TestCase):
    """CHEMIN AUDITÉ RÉEL : l'ordre déclaré doit être celui du pipeline G1."""

    def test_l_ordre_declare_suit_l_ordre_reellement_emis(self):
        """`_STAGE_ORDER` doit décrire l'ordre que le vrai pipeline émet.

        `RerankedCandidateSource.candidates` mesure retrieval, PUIS budget,
        PUIS rerank (rag_hermes/g1_reranking.py:99-149). `_STAGE_ORDER` place
        `rerank` AVANT `budget` : la seule source de vérité de la relation
        amont/aval contredit le pipeline qu'elle prétend décrire.
        """
        with TemporaryDirectory(dir=Path.home()) as directory:
            base = Path(directory)
            fixture = _BoundFixture(base)
            try:
                journal = base / "journal.jsonl"
                public = run_micro_to_private(
                    _micro_cases(), fixture.executor(),
                    lambda question, evidence: "réponse [S1]",
                    base / "report.json", 1200, journal_path=journal,
                )
                self.assertIs(public["complete"], True)
                observed = [record["stage"]
                            for record in read_private_journal(journal)["records"]
                            if record.get("kind") == "stage"
                            and record.get("case_id") == IDS[0]]
                self.assertEqual(
                    observed,
                    ["retrieval", "budget", "rerank", "generation", "citations"],
                    "l'ordre réel du pipeline audité a changé",
                )
                ranks = [_STAGE_ORDER.index(stage) for stage in observed]
                self.assertEqual(
                    ranks, sorted(ranks),
                    f"_STAGE_ORDER={_STAGE_ORDER} contredit l'ordre émis {observed}",
                )
            finally:
                fixture.stop()


class UpstreamTransitionRuleIsOrderCorrect(unittest.TestCase):
    """JOURNAL FORGÉ : conséquences de l'inversion rerank/budget."""

    def test_un_budget_en_echec_ne_peut_pas_preceder_un_rerank_reussi(self):
        """budget:error -> rerank:ok est physiquement impossible sur G1.

        `assert_pair_fits` lève dans `check_budget`, donc `score_pairs` n'est
        jamais atteint : aucun rerank ne peut réussir après un budget en échec.
        L'inversion de `_STAGE_ORDER` laisse pourtant passer ce journal.
        """
        with TemporaryDirectory(dir=Path.home()) as directory:
            path = Path(directory) / "budget-then-rerank.jsonl"

            def per_case(number, case_id):
                if number == 1:
                    return (("retrieval", "ok"), ("budget", "error"),
                            ("rerank", "ok"), ("generation", "error"),
                            ("citations", "error"))
                return _all_green(number, case_id)

            _forge_journal(
                path, per_case, counts={"answered": 7, "backend_error": 1},
                drop_failed=(IDS[0],),
                call_overrides=lambda number, case_id: (
                    {"failed": True, "failure_code": "UNKNOWN"} if number == 1 else None
                ),
            )
            self.assertFalse(read_private_journal(path)["complete"])
            self.assertFalse(summarize_private_journal(path)["complete"])

    def test_le_verdict_n_est_pas_inverse_par_rapport_au_pipeline(self):
        """Le verdict ne doit pas être l'exact inverse de la réalité physique.

        Test agnostique du correctif : quelle que soit la règle retenue, le
        noyau ne peut pas accepter `budget:error -> rerank:ok` (impossible) tout
        en rejetant `budget:ok -> rerank:error` (la seule séquence que
        `RerankedCandidateSource` puisse réellement émettre).
        """
        with TemporaryDirectory(dir=Path.home()) as directory:
            base = Path(directory)

            def forge(name, first_case):
                path = base / name

                def per_case(number, case_id):
                    return first_case if number == 1 else _all_green(number, case_id)

                _forge_journal(
                    path, per_case, counts={"answered": 7, "backend_error": 1},
                    drop_failed=(IDS[0],),
                    call_overrides=lambda number, case_id: (
                        {"failed": True, "failure_code": "UNKNOWN"}
                        if number == 1 else None
                    ),
                )
                return read_private_journal(path)["complete"]

            impossible = forge("impossible.jsonl", (
                ("retrieval", "ok"), ("budget", "error"), ("rerank", "ok"),
                ("generation", "error"), ("citations", "error")))
            reelle = forge("reelle.jsonl", (
                ("retrieval", "ok"), ("budget", "ok"), ("rerank", "error"),
                ("generation", "error"), ("citations", "error")))
            self.assertFalse(
                impossible and not reelle,
                f"verdict inversé : impossible={impossible}, réelle={reelle}",
            )


class AbsentUpstreamStageDoesNotBypassTheRule(unittest.TestCase):
    """JOURNAL FORGÉ : l'omission d'une phase amont contourne la règle."""

    def test_une_couverture_amont_partielle_est_incoherente(self):
        """L'observateur est câblé pour TOUT le run ou pour rien.

        Un journal où sept cas portent `retrieval` et où le huitième n'en a
        aucun ne peut pas provenir d'un run unique : c'est la signature d'un
        `retrieval:error` effacé. Le contrôle l'accepte comme run complet.
        """
        with TemporaryDirectory(dir=Path.home()) as directory:
            path = Path(directory) / "retrieval-efface.jsonl"

            def per_case(number, case_id):
                if number == 1:
                    return (("generation", "ok"), ("citations", "ok"))
                return (("retrieval", "ok"), ("generation", "ok"), ("citations", "ok"))

            _forge_journal(path, per_case, counts={"answered": 8})
            self.assertFalse(read_private_journal(path)["complete"])

    def test_un_budget_sans_retrieval_est_refuse(self):
        """`check_budget` ne s'exécute jamais sans un retrieval observé."""
        with TemporaryDirectory(dir=Path.home()) as directory:
            path = Path(directory) / "budget-orphelin.jsonl"

            def per_case(number, case_id):
                if number == 1:
                    return (("budget", "error"), ("generation", "error"),
                            ("citations", "error"))
                return (("retrieval", "ok"), ("generation", "ok"), ("citations", "ok"))

            _forge_journal(
                path, per_case, counts={"answered": 7, "backend_error": 1},
                drop_failed=(IDS[0],),
                call_overrides=lambda number, case_id: (
                    {"failed": True, "failure_code": "UNKNOWN"} if number == 1 else None
                ),
            )
            self.assertFalse(read_private_journal(path)["complete"])


class CallRecordFieldsCannotDisarmTheRule(unittest.TestCase):
    """JOURNAL FORGÉ : champs absents ou mal typés qui désarment le croisement."""

    def test_un_code_d_echec_transport_contredit_une_generation_reussie(self):
        """`failure_code` n'est écrit QUE pour un appel en échec.

        `InstrumentedGenerator` pose `failure_code = code if failed else None`
        (scripts/run_g1_micro_diagnostic.py:595). Un journal portant
        `failed: false`, `failure_code: "HTTP"` et `http_status: 500` sur un cas
        dont la génération est `ok` est une forme que l'écrivain ne peut pas
        produire ; la relecture l'accepte et publie `complete: true`,
        `failed_count: 0` à côté de `failure_codes: {"HTTP": 1}`.
        """
        with TemporaryDirectory(dir=Path.home()) as directory:
            path = Path(directory) / "code-sans-echec.jsonl"
            _forge_journal(
                path, _all_green, counts={"answered": 8},
                call_overrides=lambda number, case_id: (
                    {"failure_code": "HTTP", "http_status": 500} if number == 1 else None
                ),
            )
            self.assertFalse(read_private_journal(path)["complete"])
            summary = summarize_private_journal(path)
            self.assertFalse(
                summary["complete"],
                f"résumé publié contradictoire : {json.dumps(summary, sort_keys=True)}",
            )

    def test_un_champ_failed_absent_ne_desarme_pas_le_croisement(self):
        """Sans `failed`, le lien appel <-> generation/citations disparaît.

        `_consistent_stages` ne teste que `failed is True` / `failed is False`
        (lignes 369-375) : un enregistrement d'appel sans le champ échappe aux
        quatre contradictions et un échec devient une réponse.
        """
        with TemporaryDirectory(dir=Path.home()) as directory:
            path = Path(directory) / "failed-absent.jsonl"
            _forge_journal(
                path, _all_green, counts={"answered": 8}, drop_failed=(IDS[0],),
                call_overrides=lambda number, case_id: (
                    {"failure_code": "HTTP", "http_status": 500} if number == 1 else None
                ),
            )
            self.assertFalse(read_private_journal(path)["complete"])

    def test_l_ecrivain_refuse_un_appel_sans_verdict_booleen(self):
        """`PrivateJournal.append` doit exiger un `failed` booléen par appel."""
        with TemporaryDirectory(dir=Path.home()) as directory:
            journal = PrivateJournal(Path(directory) / "ecrivain.jsonl")
            try:
                journal.append({"kind": "stage", "case_id": IDS[0], "call": 1,
                                "stage": "generation", "status": "ok"})
                with self.assertRaises(ValueError):
                    journal.append({"kind": "call", "case_id": IDS[0], "call": 1,
                                    "failure_code": "HTTP", "http_status": 500})
            finally:
                journal.close()

    def test_un_failed_non_booleen_est_refuse(self):
        """`failed: 1` n'est pas `failed is True` : le contrôle est désarmé."""
        with TemporaryDirectory(dir=Path.home()) as directory:
            path = Path(directory) / "failed-entier.jsonl"
            _forge_journal(
                path, _all_green, counts={"answered": 8},
                call_overrides=lambda number, case_id: (
                    {"failed": 1, "failure_code": "TIMEOUT"} if number == 1 else None
                ),
            )
            self.assertFalse(read_private_journal(path)["complete"])


class CompletionMarkerCannotDisarmTheCounts(unittest.TestCase):
    """JOURNAL FORGÉ : le marqueur peut neutraliser le contrôle des comptes."""

    def test_un_marqueur_sans_comptes_ne_vaut_pas_run_complet(self):
        """Sans `counts`, `_consistent_stages` rend True sans rien vérifier.

        `_journal_is_complete` passe `marker.get("counts")` ; un marqueur sans
        le champ donne `None` et `_consistent_stages` sort immédiatement par
        `if counts is None: return True` (ligne 380-381). L'écrivain écrit
        toujours des comptes : cette forme ne doit pas valoir run complet.
        """
        with TemporaryDirectory(dir=Path.home()) as directory:
            path = Path(directory) / "marqueur-sans-comptes.jsonl"
            _forge_journal_without_counts(
                path, lambda number, case_id: (("generation", "ok"),
                                               ("citations", "not_applicable")))
            self.assertFalse(read_private_journal(path)["complete"])

    def test_un_marqueur_a_comptes_nuls_ne_vaut_pas_run_complet(self):
        """`"counts": null` désarme le même contrôle que son absence."""
        with TemporaryDirectory(dir=Path.home()) as directory:
            path = Path(directory) / "marqueur-comptes-nuls.jsonl"
            _forge_journal(
                path,
                lambda number, case_id: (("generation", "ok"),
                                         ("citations", "not_applicable")),
                counts=None,
            )
            self.assertFalse(read_private_journal(path)["complete"])
            self.assertFalse(summarize_private_journal(path)["complete"])


class ReconciliationReadsBackItsOwnEvidence(unittest.TestCase):
    """Relecture après écriture : typage, liens symboliques, artefacts."""

    def test_un_rapport_prive_non_objet_leve_une_valueerror(self):
        """JSON valide mais pas un objet : `report.get` lève AttributeError.

        Le contrat documenté de `_reconcile_completeness` est `ValueError` ;
        un `AttributeError` traverse les appelants qui filtrent ValueError.
        """
        with TemporaryDirectory(dir=Path.home()) as directory:
            report = Path(directory) / "report.json"
            report.write_text("[1, 2, 3]", encoding="utf-8")
            with self.assertRaises(ValueError):
                _reconcile_completeness({"complete": True}, report, None)

    def test_la_relecture_du_journal_ne_suit_pas_un_lien_symbolique(self):
        """Le journal relu doit être celui qui a été écrit, pas sa cible.

        `PrivateJournal` crée son fichier avec `O_NOFOLLOW` et un dirfd, mais
        `read_private_journal` fait un `path.read_bytes()` : un échange du
        chemin pour un lien symbolique pendant le run fait valider au
        rapprochement final un journal entièrement fabriqué, pendant que
        l'inode réellement écrit est détruit.
        """
        with TemporaryDirectory(dir=Path.home()) as directory:
            base = Path(directory)
            fixture = _BoundFixture(base)
            try:
                journal = base / "journal.jsonl"
                decoy = base / "decoy.jsonl"
                _forge_journal(decoy, lambda number, case_id: (("generation", "ok"),
                                                               ("citations", "ok")))
                calls = {"n": 0}

                def generator(question, evidence):
                    calls["n"] += 1
                    if calls["n"] == len(IDS):
                        os.unlink(journal)
                        journal.symlink_to(decoy)
                    return "réponse [S1]"

                with self.assertRaises((ValueError, OSError)):
                    run_micro_to_private(
                        _micro_cases(), fixture.executor(), generator,
                        base / "report.json", 1200, journal_path=journal,
                    )
            finally:
                fixture.stop()

    def test_un_echec_de_reconciliation_ne_laisse_pas_de_rapport_prive(self):
        """Le rapport privé est écrit AVANT le rapprochement (lignes 878-880).

        Quand le rapprochement échoue, un rapport 0600 affirmant
        `complete: true` reste sur le disque sans résumé public, alors que la
        docstring promet un rapport seulement pour une campagne terminée.
        """
        with TemporaryDirectory(dir=Path.home()) as directory:
            base = Path(directory)
            fixture = _BoundFixture(base)
            try:
                journal = base / "journal.jsonl"
                report = base / "report.json"
                calls = {"n": 0}

                def generator(question, evidence):
                    calls["n"] += 1
                    if calls["n"] == len(IDS):
                        os.unlink(journal)
                        journal.write_bytes(json.dumps(
                            {"kind": "call", "case_id": IDS[0], "call": 1,
                             "failed": False}).encode("utf-8") + b"\n")
                    return "réponse [S1]"

                with self.assertRaises(ValueError):
                    run_micro_to_private(
                        _micro_cases(), fixture.executor(), generator,
                        report, 1200, journal_path=journal,
                    )
                self.assertFalse(
                    report.exists(),
                    "rapport privé résiduel : "
                    + json.dumps(json.loads(report.read_text())["complete"]),
                )
            finally:
                fixture.stop()


if __name__ == "__main__":
    unittest.main()
