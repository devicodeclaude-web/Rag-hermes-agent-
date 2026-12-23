"""La doc et les messages d'opérateur doivent dire la cardinalité RÉELLEMENT appliquée.

Origine : contre-revue indépendante du commit `d2c4ef8`, qui a rendu un NO-GO.
Le passage du lot figé de huit à dix cas avait laissé `docs/g1-micro-cpu-preflight.md`
annoncer un plafond de transport de huit là où le code en posait dix — une borne
de sûreté annoncée PLUS SERRÉE que celle appliquée — et laissé deux messages
d'erreur de production réclamer précisément la cardinalité qu'ils refusaient.

Ces tests sont conservés comme gardes ACTIVES : la prose chiffrée d'un contrat
n'a d'autorité que si un test la compare au site d'émission. CPU seulement :
aucun réseau, aucun modèle, aucun GPU.
"""
from __future__ import annotations

from pathlib import Path
import re
import unittest

from scripts.run_g1_micro_diagnostic import (
    DIAGNOSTIC_IDS,
    IDS,
    InstrumentedGenerator,
    run_micro,
    select_cases,
)
from tests.test_g1_micro_diagnostic import _micro_cases

_ROOT = Path(__file__).resolve().parents[1]
_PREFLIGHT_DOC = _ROOT / "docs/g1-micro-cpu-preflight.md"

_FRENCH_NUMERALS = {
    "un": 1, "deux": 2, "trois": 3, "quatre": 4, "cinq": 5,
    "six": 6, "sept": 7, "huit": 8, "neuf": 9, "dix": 10,
}


class DocumentedSeamCapMatchesTheEnforcedCap(unittest.TestCase):
    """La doc annonce un plafond de transport PLUS SERRÉ que celui appliqué.

    `docs/g1-micro-cpu-preflight.md` décrit encore « un second plafond de huit
    tentatives au seam de transport HTTP ». Le code pose
    `generator._request_cap = len(IDS)`, soit dix depuis d2c4ef8. Un lecteur de
    la doc croit donc à une borne de huit requêtes HTTP là où le code en
    autorise dix.
    """

    def test_the_documented_transport_cap_is_the_one_the_code_enforces(self):
        text = _PREFLIGHT_DOC.read_text(encoding="utf-8")
        match = re.search(
            r"plafond de (\w+) \*\*tentatives au seam de transport HTTP\*\*", text
        )
        self.assertIsNotNone(match, "phrase de plafond introuvable dans la doc")
        documented = _FRENCH_NUMERALS[match.group(1)]

        observed: list[int] = []

        def execute(selected, bounded):
            observed.append(generator._request_cap)
            return {"terminal_statuses": [
                {"case_id": case["case_id"], "status": "backend_error"}
                for case in selected]}

        generator = InstrumentedGenerator(
            "http://127.0.0.1:8000/v1", "fixture",
            lambda request, *, timeout: b'{"choices":[{"message":{"content":"x [S1]"}}]}',
        )
        run_micro(_micro_cases(), execute, generator, 1200)
        self.assertEqual(observed, [len(IDS)])
        self.assertEqual(
            observed[0], documented,
            "la doc annonce un plafond de transport que le code n'applique pas",
        )


class OperatorFacingCardinalityMessagesAreTruthful(unittest.TestCase):
    """Les messages d'erreur du code livré annoncent une cardinalité fausse.

    `select_cases` refuse un lot de huit cas avec le message « requires exactly
    eight cases », et `run_micro` refuse huit statuts terminaux avec « requires
    eight terminal statuses ». Les deux textes nomment précisément la
    cardinalité qui est désormais REFUSÉE, ce qui envoie un opérateur corriger
    son lot dans la mauvaise direction.
    """

    def test_select_cases_does_not_claim_it_wants_eight_cases(self):
        cases = [{"case_id": case_id, "question": f"q-{case_id}"}
                 for case_id in DIAGNOSTIC_IDS]
        with self.assertRaises(ValueError) as caught:
            select_cases(cases)
        self.assertNotIn(
            "eight", str(caught.exception),
            f"huit cas sont refusés par un message qui en réclame huit : "
            f"{str(caught.exception)!r}",
        )

    def test_run_micro_does_not_claim_it_wants_eight_terminal_statuses(self):
        def execute(selected, bounded):
            return {"terminal_statuses": [
                {"case_id": case["case_id"], "status": "backend_error"}
                for case in selected[:len(DIAGNOSTIC_IDS)]]}

        with self.assertRaises(ValueError) as caught:
            run_micro(_micro_cases(), execute, lambda question, evidence: "x [S1]", 1200)
        self.assertNotIn(
            "eight", str(caught.exception),
            f"huit statuts terminaux sont refusés par un message qui en "
            f"réclame huit : {str(caught.exception)!r}",
        )


if __name__ == "__main__":
    unittest.main()
