"""La doc et les messages d'opérateur doivent dire la cardinalité RÉELLEMENT appliquée.

Origine : contre-revue indépendante du commit `d2c4ef8`, qui a rendu un NO-GO.
Le passage du lot figé de huit à dix cas avait laissé `docs/g1-micro-cpu-preflight.md`
annoncer un plafond de transport de huit là où le code en posait dix — une borne
de sûreté annoncée PLUS SERRÉE que celle appliquée — et laissé deux messages
d'erreur de production réclamer précisément la cardinalité qu'ils refusaient.

Ces tests sont conservés comme gardes ACTIVES : la prose chiffrée d'un contrat
n'a d'autorité que si un test la compare au site d'émission. CPU seulement :
aucun réseau, aucun modèle, aucun GPU.

PÉRIMÈTRE EXACT, et rien de plus : chaque garde lie UN énoncé nommé à UN site
d'émission. Un scan générique de la prose à la recherche de numéraux a été
essayé puis RETIRÉ — une contre-revue l'a montré contournable dans les deux
sens (chiffres ignorés, valeur 8 autorisée partout, commentaires hors AST) et
simultanément trop strict (il dénonçait un énoncé exact portant « three »).
Décider mécaniquement si un numéral dans de la prose libre est vrai suppose de
savoir quelle grandeur il décrit : seul un énoncé nommé et ciblé est testable.
Les commentaires `#` du noyau ne sont donc PAS couverts.
"""
from __future__ import annotations

from pathlib import Path
import re
import unittest

from scripts.run_g1_micro_diagnostic import (
    DIAGNOSTIC_IDS,
    IDS,
    InstrumentedGenerator,
    POSITIVE_CONTROL_IDS,
    _journal_is_complete,
    run_micro,
    select_cases,
)
from tests.test_g1_micro_diagnostic import _micro_cases

_ROOT = Path(__file__).resolve().parents[1]
_PREFLIGHT_DOC = _ROOT / "docs/g1-micro-cpu-preflight.md"
_CONTRACT_DOC = _ROOT / "docs/g1-micro-minimal-contract.md"

_FRENCH_NUMERALS = {
    "un": 1, "deux": 2, "trois": 3, "quatre": 4, "cinq": 5,
    "six": 6, "sept": 7, "huit": 8, "neuf": 9, "dix": 10,
}
# Mots et chiffres qui NOMMENT une taille de lot, dans les deux langues du
# dépôt. « un »/« one » en sont exclus à dessein : ce sont des distributifs
# courants (« one per frozen case ») et non une cardinalité du lot ; les
# inclure produirait des faux positifs sur de la prose exacte.
_ANY_NUMERAL = {word: value for word, value in _FRENCH_NUMERALS.items() if value > 1}
_ANY_NUMERAL.update({
    "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "onze": 11, "douze": 12,
})


def _named_cardinalities(text: str) -> set[int]:
    """Cardinalités de 2 à 12 nommées dans `text`, en mots FR/EN ou en chiffres.

    Volontairement borné et sans la valeur 1 : « un »/« one » sont des
    distributifs (« one per frozen case ») et produiraient des faux positifs.
    Un numéral hors de cette table n'est pas détecté — les gardes qui comptent
    sur elle exigent donc en plus la PRÉSENCE de `len(IDS)`, ce qui fait
    échouer un énoncé dont tous les numéraux sont inconnus.
    """
    found = {int(token) for token in re.findall(r"\b\d+\b", text)
             if int(token) > 1}
    for word in re.findall(r"[A-Za-zÀ-ÿ]+", text):
        value = _ANY_NUMERAL.get(word.lower())
        if value is not None:
            found.add(value)
    return found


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
        word = match.group(1)
        self.assertIn(
            word, _FRENCH_NUMERALS,
            f"le plafond de la doc est écrit {word!r} : ajoute ce numéral à la "
            "table plutôt que de laisser le test lever un KeyError illisible",
        )
        documented = _FRENCH_NUMERALS[word]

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


class PreflightDocAnnouncesTheRealLotSize(unittest.TestCase):
    """La phrase du prévol qui ANNONCE la taille du lot doit suivre le code.

    Bloquant de contre-revue : falsifier « Le prévol constaté : dix IDs dans
    l'ordre … » en « neuf IDs » laissait toutes les gardes vertes, alors que
    c'est l'annonce même dont la désynchronisation avait provoqué le premier
    NO-GO. Cette garde lie le numéral ET la liste d'IDs qui le suit.
    """

    def test_the_announced_lot_size_and_ids_match_the_frozen_lot(self):
        text = _PREFLIGHT_DOC.read_text(encoding="utf-8")
        match = re.search(r"Le prévol constaté : (\w+) IDs dans l'ordre ([^;]+);", text)
        self.assertIsNotNone(
            match, "phrase d'annonce du lot introuvable dans le prévol")
        word = match.group(1)
        self.assertIn(word, _FRENCH_NUMERALS, f"numéral inconnu : {word!r}")
        self.assertEqual(
            _FRENCH_NUMERALS[word], len(IDS),
            f"le prévol annonce {word!r} IDs alors que le code en gèle {len(IDS)}",
        )
        announced = re.findall(r"`(m-[0-9]+-[a-z]+)`", match.group(2))
        self.assertEqual(
            announced, list(IDS),
            "la liste d'IDs annoncée par le prévol n'est pas le lot figé, "
            "dans son ordre d'émission",
        )


class OperatorFacingCardinalityMessagesAreTruthful(unittest.TestCase):
    """Un message d'opérateur ne doit nommer QUE la cardinalité appliquée.

    Première version de cette garde : elle bannissait le littéral « eight ».
    Une contre-revue indépendante l'a montrée DÉCORATIVE — remplacer le message
    par « nine cases » / « seven terminal statuses », deux cardinalités tout
    aussi fausses, la laissait verte. La règle appliquée ici est celle que le
    contrat revendique : le message doit nommer `len(IDS)` et rien d'autre.
    """

    def _assert_names_only_the_enforced_count(self, message: str) -> None:
        named = _named_cardinalities(message)
        self.assertIn(
            len(IDS), named,
            f"le message ne nomme pas la cardinalité appliquée {len(IDS)} : {message!r}",
        )
        self.assertEqual(
            named, {len(IDS)},
            f"le message nomme une cardinalité que le code n'applique pas "
            f"({sorted(named - {len(IDS)})}) : {message!r}",
        )

    def test_select_cases_names_only_the_cardinality_it_enforces(self):
        cases = [{"case_id": case_id, "question": f"q-{case_id}"}
                 for case_id in DIAGNOSTIC_IDS]
        with self.assertRaises(ValueError) as caught:
            select_cases(cases)
        self._assert_names_only_the_enforced_count(str(caught.exception))

    def test_run_micro_names_only_the_cardinality_it_enforces(self):
        def execute(selected, bounded):
            return {"terminal_statuses": [
                {"case_id": case["case_id"], "status": "backend_error"}
                for case in selected[:len(DIAGNOSTIC_IDS)]]}

        with self.assertRaises(ValueError) as caught:
            run_micro(_micro_cases(), execute, lambda question, evidence: "x [S1]", 1200)
        self._assert_names_only_the_enforced_count(str(caught.exception))


class ContractDocNumeralsMatchTheFrozenLot(unittest.TestCase):
    """Le contrat réduit chiffre aussi le lot : ce chiffre doit être lié au code.

    Réserve de contre-revue : la garde ne lisait que le prévol, alors que
    `docs/g1-micro-minimal-contract.md` annonce lui aussi la composition du lot.
    La même régression pouvait s'y rejouer sans bruit.
    """

    def test_the_contract_announces_the_real_lot_composition(self):
        text = _CONTRACT_DOC.read_text(encoding="utf-8")
        match = re.search(
            r"Lot figé de (\w+) IDs — (\w+) cas diagnostiqués plus (\w+) témoins",
            text,
        )
        self.assertIsNotNone(
            match, "phrase de composition du lot introuvable dans le contrat")
        for word, expected, label in zip(
            match.groups(),
            (len(IDS), len(DIAGNOSTIC_IDS), len(POSITIVE_CONTROL_IDS)),
            ("lot complet", "cas diagnostiqués", "témoins positifs"),
        ):
            with self.subTest(label=label):
                self.assertIn(word, _FRENCH_NUMERALS, f"numéral inconnu : {word!r}")
                self.assertEqual(
                    _FRENCH_NUMERALS[word], expected,
                    f"le contrat annonce {word!r} pour {label} alors que le code "
                    f"en applique {expected}",
                )


class JournalCompletenessReallyEnforcesTheFrozenCardinality(unittest.TestCase):
    """Contrôle comportemental DISCRIMINANT de la cardinalité du journal.

    Une contre-revue a montré que la version précédente de ce contrôle était
    VIDE : son journal témoin était rejeté pour un vice de forme (phase
    `generation` absente avant l'enregistrement d'appel, indices de phase non
    contigus), pas pour sa cardinalité — le même journal sur les DIX cas était
    refusé lui aussi, donc l'assertion serait restée verte si la fonction
    avait cessé d'exiger `len(IDS)`.

    La paire ci-dessous est discriminante par construction : le MÊME
    constructeur produit un journal accepté sur le lot complet et refusé sur
    le seul sous-ensemble diagnostiqué. Le succès sur dix prouve que la forme
    est valide, donc que le refus sur huit est bien imputable au nombre.
    """

    @staticmethod
    def _well_formed_journal(case_ids):
        """Journal valide pour `case_ids` : phases avant appel, indices contigus."""
        records = []
        stage_index = 0
        for position, case_id in enumerate(case_ids, 1):
            for stage in ("generation", "citations"):
                stage_index += 1
                records.append({"kind": "stage", "case_id": case_id,
                                "call": stage_index, "stage": stage,
                                "status": "ok"})
            records.append({"kind": "call", "case_id": case_id, "call": position,
                            "failed": False, "transport_attempts": 1})
        records.append({"kind": "run_complete",
                        "generator_call_count": len(case_ids),
                        "terminal_status_count": len(case_ids),
                        "counts": {"answered": len(case_ids)}})
        return records

    def test_the_witness_journal_shape_is_accepted_on_the_full_frozen_lot(self):
        # Sans ce succès, le refus du sous-ensemble ne prouverait rien.
        self.assertTrue(
            _journal_is_complete(self._well_formed_journal(IDS), False),
            "le journal témoin est mal formé : le test de cardinalité qui suit "
            "serait vide, comme l'a montré la contre-revue",
        )

    def test_a_journal_covering_only_the_diagnostic_subset_is_incomplete(self):
        self.assertFalse(
            _journal_is_complete(self._well_formed_journal(DIAGNOSTIC_IDS), False),
            f"un journal par ailleurs valide couvrant {len(DIAGNOSTIC_IDS)} cas "
            f"est déclaré complet alors que le lot en compte {len(IDS)}",
        )

    def test_the_summary_line_does_not_promise_a_smaller_lot_than_it_enforces(self):
        summary = (_journal_is_complete.__doc__ or "").splitlines()[0]
        named = _named_cardinalities(summary)
        self.assertEqual(
            named - {len(IDS)}, set(),
            "la ligne de résumé de _journal_is_complete nomme une cardinalité "
            f"que la fonction n'applique pas : {summary!r}",
        )


if __name__ == "__main__":
    unittest.main()
