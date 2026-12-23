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

import ast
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
_CORE = _ROOT / "scripts/run_g1_micro_diagnostic.py"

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
    """Toutes les cardinalités nommées dans `text`, en mots ou en chiffres."""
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


class ProductionDocstringsDoNotNameAFalseCardinality(unittest.TestCase):
    """Les docstrings et commentaires du noyau sont aussi du contrat.

    La première garde ne regardait qu'une phrase de doc Markdown et deux
    messages d'erreur. Une contre-revue indépendante a trouvé que la ligne de
    résumé de la docstring de `_journal_is_complete` annonçait encore « the
    EIGHT expected cases » — au site même du contrôle de complétude — parce que
    seul le CORPS de cette docstring avait été réécrit. Les cardinalités
    autorisées sont celles que le code applique réellement.
    """

    def _offending_numerals(self, text: str, where: str) -> list[str]:
        allowed = {len(IDS), len(DIAGNOSTIC_IDS), len(POSITIVE_CONTROL_IDS)}
        offenders = []
        for word in re.findall(r"[A-Za-z]+", text):
            value = _ANY_NUMERAL.get(word.lower())
            if value is not None and value not in allowed:
                offenders.append(f"{where}: {word!r} dans {text.strip()[:90]!r}")
        return offenders

    def test_no_docstring_of_the_core_names_a_cardinality_the_code_rejects(self):
        """Parcourt TOUTES les docstrings du module, résumé et corps compris."""
        tree = ast.parse(_CORE.read_text(encoding="utf-8"), filename=str(_CORE))
        offenders: list[str] = []
        for node in ast.walk(tree):
            if not isinstance(node, (ast.Module, ast.FunctionDef,
                                     ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            doc = ast.get_docstring(node)
            if not doc:
                continue
            name = getattr(node, "name", "<module>")
            line = getattr(node, "lineno", 1)
            offenders.extend(
                self._offending_numerals(doc, f"{_CORE.name}:{line} {name}")
            )
        self.assertEqual(
            offenders, [],
            "une docstring du noyau nomme une cardinalité que le code "
            f"n'applique pas : {offenders}",
        )

    def test_the_completeness_docstring_agrees_with_its_own_behaviour(self):
        """La fonction exige len(IDS) cas : sa docstring ne doit pas en annoncer moins."""
        doc = _journal_is_complete.__doc__ or ""
        named = _named_cardinalities(doc)
        self.assertNotIn(
            len(DIAGNOSTIC_IDS), named - {len(IDS)},
            "la docstring de _journal_is_complete annonce la cardinalité des "
            f"seuls cas diagnostiqués ({len(DIAGNOSTIC_IDS)}) alors que la "
            f"fonction en exige {len(IDS)} : {doc.splitlines()[0]!r}",
        )
        # Contrôle comportemental : un journal couvrant seulement les cas
        # diagnostiqués ne doit PAS être déclaré complet.
        records = []
        for index, case_id in enumerate(DIAGNOSTIC_IDS, 1):
            records.append({"kind": "call", "case_id": case_id, "call": index,
                            "failed": False, "transport_attempts": 1})
            for stage in ("generation", "citations"):
                records.append({"kind": "stage", "case_id": case_id,
                                "call": index, "stage": stage, "status": "ok"})
        records.append({"kind": "run_complete",
                        "generator_call_count": len(DIAGNOSTIC_IDS),
                        "terminal_status_count": len(DIAGNOSTIC_IDS),
                        "counts": {"answered": len(DIAGNOSTIC_IDS)}})
        self.assertFalse(
            _journal_is_complete(records, False),
            "un journal couvrant seulement les cas diagnostiqués est déclaré complet",
        )


if __name__ == "__main__":
    unittest.main()
