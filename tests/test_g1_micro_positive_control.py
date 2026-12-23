"""Le lot figé doit porter un témoin positif, sinon un run tout-en-panne est muet.

Croisement des deux reçus G1 (committé du 13/12, privé du 14/12) : les deux
« contrôles répondus » historiques du lot, `m-007-fr` et `m-077-en`, ont répondu
le 13/12 puis ont échoué le 14/12. Aucun des huit IDs n'a donc répondu dans LES
DEUX campagnes. Sans témoin positif, un micro-run qui échoue partout ne permet
pas de distinguer « pipeline globalement en panne » de « ces cas-là échouent ».
Ces tests épinglent la présence des témoins, pas une quelconque qualité.
"""
from __future__ import annotations

import unittest
import tempfile
from pathlib import Path

from scripts.run_g1_micro_diagnostic import (
    DIAGNOSTIC_IDS,
    IDS,
    POSITIVE_CONTROL_IDS,
    select_cases,
)
from tests.test_g1_micro_diagnostic import _BoundFixture, _micro_cases


class FrozenLotCarriesPositiveControls(unittest.TestCase):
    """Le témoin doit être déclaré, dans le lot, et non confondu avec un cas diagnostiqué."""

    def test_positive_controls_are_declared_and_part_of_the_frozen_lot(self):
        self.assertTrue(POSITIVE_CONTROL_IDS)
        for case_id in POSITIVE_CONTROL_IDS:
            with self.subTest(case_id=case_id):
                self.assertIn(case_id, IDS)

    def test_positive_controls_cover_both_languages(self):
        # Les pannes historiques frappent EN et FR ; un témoin d'une seule langue
        # ne distinguerait pas une panne globale d'une panne propre à une langue.
        suffixes = {case_id.rsplit("-", 1)[-1] for case_id in POSITIVE_CONTROL_IDS}
        self.assertEqual(suffixes, {"en", "fr"})

    def test_positive_controls_are_disjoint_from_the_cases_under_diagnosis(self):
        self.assertEqual(set(DIAGNOSTIC_IDS) & set(POSITIVE_CONTROL_IDS), set())
        self.assertEqual(set(DIAGNOSTIC_IDS) | set(POSITIVE_CONTROL_IDS), set(IDS))
        self.assertEqual(len(IDS), len(DIAGNOSTIC_IDS) + len(POSITIVE_CONTROL_IDS))

    def test_the_two_unstable_historical_controls_are_still_observed(self):
        # Ils ont basculé répondu -> panne entre les deux campagnes : on les garde
        # comme cas diagnostiqués, ils ne servent plus de contrôle.
        for case_id in ("m-007-fr", "m-077-en"):
            with self.subTest(case_id=case_id):
                self.assertIn(case_id, DIAGNOSTIC_IDS)
                self.assertNotIn(case_id, POSITIVE_CONTROL_IDS)

    def test_a_payload_that_drops_a_positive_control_is_refused(self):
        # Le témoin ne doit pas pouvoir disparaître silencieusement du run.
        complete = [{"case_id": case_id} for case_id in IDS]
        self.assertEqual(
            [case["case_id"] for case in select_cases(complete)], list(IDS)
        )
        witness = POSITIVE_CONTROL_IDS[0]
        without_witness = [case for case in complete if case["case_id"] != witness]
        without_witness.append({"case_id": DIAGNOSTIC_IDS[0]})
        with self.assertRaises(ValueError):
            select_cases(without_witness)


class FrozenOrderMatchesTheAuditedEmission(unittest.TestCase):
    """Le verrou que le lot figé de huit IDs n'avait pas : l'ordre est DÉRIVÉ.

    Les huit IDs historiques se trouvaient déjà en ordre lexicographique, donc
    les contrôles du noyau qui comparent les observations à `IDS` position par
    position passaient par coïncidence. Ce test compare `IDS` à l'ordre
    réellement émis par le pipeline audité (clients Qdrant factices, aucun
    réseau), pour qu'un ID ajouté hors ordre casse ICI et non au premier run.
    """

    def test_ids_follow_the_order_the_audited_pipeline_actually_emits(self):
        with tempfile.TemporaryDirectory(dir=Path.home()) as directory:
            fixture = _BoundFixture(Path(directory))
            self.addCleanup(fixture.stop)
            body = fixture.executor()(_micro_cases(), lambda question, evidence: "réponse [S1]")
        emitted = [row["case_id"] for row in body["terminal_statuses"]]
        self.assertEqual(emitted, list(IDS))


if __name__ == "__main__":
    unittest.main()
