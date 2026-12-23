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
    """Cardinalités > 1 nommées dans `text` : TOUT entier en chiffres, et les
    mots FR/EN de la table bornée 2..12.

    Périmètre asymétrique et assumé. Les chiffres sont détectés sans borne ;
    les mots, eux, seulement s'ils figurent dans `_ANY_NUMERAL`, donc un mot
    comme « vingt » passe inaperçu. La valeur 1 est exclue des deux branches
    car « un »/« one » sont des distributifs (« one per frozen case ») et
    produiraient des faux positifs sur de la prose exacte. Les gardes qui
    utilisent cette fonction exigent EN PLUS la présence de `len(IDS)`, ce qui
    fait échouer un énoncé dont tous les numéraux lui sont inconnus.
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


class EveryLotAnnouncementOfTheDocsIsGuarded(unittest.TestCase):
    """Toute phrase des docs qui CHIFFRE ou NOMME le lot doit être liée au code.

    Bloquant de contre-revue : la garde du prévol ne couvrait qu'une phrase
    d'annonce, alors que deux autres chiffrent ou nomment le lot figé dans les
    mêmes documents. Les falsifier rejouait le premier NO-GO sans bruit.
    """

    def test_the_second_lot_size_sentence_of_the_preflight_is_guarded(self):
        text = _PREFLIGHT_DOC.read_text(encoding="utf-8")
        match = re.search(r"protocole\n?\s*DRAFT, (\w+) cas choisis sur des résultats historiques", text)
        self.assertIsNotNone(
            match, "seconde phrase de taille du lot introuvable dans le prévol")
        word = match.group(1)
        self.assertIn(word, _FRENCH_NUMERALS, f"numéral inconnu : {word!r}")
        self.assertEqual(
            _FRENCH_NUMERALS[word], len(IDS),
            f"le prévol annonce {word!r} cas alors que le code en gèle {len(IDS)}",
        )

    def test_the_positive_control_ids_named_by_both_docs_match_the_code(self):
        for document in (_PREFLIGHT_DOC, _CONTRACT_DOC):
            with self.subTest(document=document.name):
                text = document.read_text(encoding="utf-8")
                named = re.findall(r"`(m-[0-9]+-[a-z]+)`", text)
                for case_id in POSITIVE_CONTROL_IDS:
                    self.assertIn(
                        case_id, named,
                        f"{document.name} ne nomme pas le témoin positif {case_id}",
                    )
                strangers = [case_id for case_id in named if case_id not in IDS]
                self.assertEqual(
                    strangers, [],
                    f"{document.name} nomme des case_id absents du lot figé : "
                    f"{strangers}",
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
    """Cardinalité du journal : témoin PRODUCTIBLE, et chaque site pincé à part.

    Deux versions précédentes de ce contrôle ont été falsifiées par contre-revue.
    La première construisait un journal rejeté pour un vice de forme. La seconde
    le rejetait pour l'arithmétique de ses `counts` : son marqueur portait
    `terminal_status_count=8`, une forme que `run_micro` n'écrit JAMAIS — il pose
    toujours `terminal_status_count=len(terminal)=len(IDS)` et des `counts`
    dérivés des statuts terminaux (scripts/run_g1_micro_diagnostic.py:998). Le
    journal réaliste d'un run où seuls huit cas atteignent le générateur porte
    donc dix statuts déclarés et des `counts` sommant à dix, et c'était
    précisément la forme jamais soumise à la garde.

    Ici le témoin est la forme PRODUCTIBLE, et les trois sites structurels de
    cardinalité sont pincés séparément à partir d'un journal complet valide, de
    sorte qu'une seule différence sépare chaque cas de test du cas nominal.
    """

    @staticmethod
    def _journal(cases_with_calls, *, case_order=None, call_indices=None,
                 staged=None):
        """Journal à la forme du producteur : le marqueur déclare TOUT le lot.

        `cases_with_calls` = cas ayant atteint le générateur. `case_order`,
        `call_indices` et `staged` permettent de falsifier UN site à la fois.
        """
        cases_with_calls = list(cases_with_calls)
        order = list(case_order if case_order is not None else cases_with_calls)
        indices = list(call_indices if call_indices is not None
                       else range(1, len(order) + 1))
        staged = list(staged if staged is not None else cases_with_calls)
        records = []
        stage_index = 0
        for case_id in staged:
            for stage in ("generation", "citations"):
                stage_index += 1
                records.append({"kind": "stage", "case_id": case_id,
                                "call": stage_index, "stage": stage,
                                "status": "ok"})
        calls = []
        for case_id, index in zip(order, indices):
            calls.append({"kind": "call", "case_id": case_id, "call": index,
                          "failed": False, "transport_attempts": 1})
        # Les phases d'un cas doivent précéder son enregistrement d'appel.
        records = records + calls
        answered = len(staged)
        records.append({"kind": "run_complete",
                        "generator_call_count": len(calls),
                        "terminal_status_count": len(IDS),
                        "counts": {"answered": answered,
                                   "backend_error": len(IDS) - answered}})
        return records

    def test_the_witness_marker_is_the_one_the_producer_actually_writes(self):
        """Sans cette fidélité, le refus testé plus bas viserait un journal impossible."""
        marker = self._journal(DIAGNOSTIC_IDS)[-1]
        self.assertEqual(
            marker["terminal_status_count"], len(IDS),
            "run_micro pose terminal_status_count = len(terminal) = len(IDS) "
            "même quand moins de cas atteignent le générateur",
        )
        self.assertEqual(
            sum(marker["counts"].values()), len(IDS),
            "les counts du producteur somment toujours au lot complet",
        )

    def test_a_complete_full_lot_journal_is_accepted(self):
        # Référence : sans ce succès, les refus ci-dessous ne prouveraient rien.
        self.assertTrue(
            _journal_is_complete(self._journal(IDS), False),
            "le journal témoin du lot complet est refusé : les tests de "
            "cardinalité qui suivent seraient vides",
        )

    def test_a_producible_journal_covering_only_the_diagnostic_subset_is_incomplete(self):
        """Le cas réaliste : dix statuts déclarés, huit cas seulement au générateur."""
        self.assertFalse(
            _journal_is_complete(self._journal(DIAGNOSTIC_IDS), False),
            f"un journal à la forme du producteur ne couvrant que "
            f"{len(DIAGNOSTIC_IDS)} cas est déclaré complet alors que le lot "
            f"en compte {len(IDS)}",
        )

    def test_call_case_ids_out_of_the_frozen_order_are_incomplete(self):
        """Pince la comparaison `[case_id] != list(IDS)`."""
        swapped = list(IDS)
        swapped[0], swapped[1] = swapped[1], swapped[0]
        self.assertFalse(
            _journal_is_complete(self._journal(IDS, case_order=swapped), False),
            "deux case_id permutés sont acceptés : l'ordre figé n'est plus exigé",
        )

    def test_call_indices_not_covering_the_frozen_range_are_incomplete(self):
        """Pince la comparaison des indices d'appel `1..len(IDS)`."""
        shifted = [index + 1 for index in range(1, len(IDS) + 1)]
        self.assertFalse(
            _journal_is_complete(self._journal(IDS, call_indices=shifted), False),
            "des indices d'appel décalés sont acceptés : la séquence complète "
            "n'est plus exigée",
        )

    def test_a_case_without_its_stage_verdicts_is_incomplete(self):
        """Pince la boucle de `_consistent_stages` qui exige chaque cas de `IDS`."""
        self.assertFalse(
            _journal_is_complete(
                self._journal(IDS, staged=list(IDS)[:-1]), False),
            "un cas privé de ses verdicts de phase est accepté : la couverture "
            "de tout le lot n'est plus exigée",
        )


if __name__ == "__main__":
    unittest.main()
