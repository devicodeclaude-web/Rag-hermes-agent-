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

CE QUI EST TENU, ET CE QUI NE L'EST PAS. La garde de cardinalité du journal
tient une propriété DE BOUT EN BOUT : un run du chemin audité réel n'atteignant
qu'une partie du lot figé n'est jamais déclaré complet. Elle ne tient PAS un
pinçage site par site : seuls DEUX sites sont épinglés isolément par ce fichier
(le marqueur `terminal_status_count` et la séquence d'indices d'appel), mesuré
par mutation. La boucle de couverture de `_consistent_stages` ne peut pas
l'être : elle est redondante avec le sous-contrôle par appel de la même
fonction, si bien que retirer l'une laisse l'autre refuser. Ce sous-contrôle,
lui, est épinglé — mais par `tests/test_g1_micro_minimal_contract.py`, qui
neutralise d'abord la boucle. Une contre-revue a mesuré que huit des onze contrôles
de cardinalité et de cohérence du noyau peuvent être supprimés un à un sans
qu'aucun test ne tombe — ces sites restent donc sans garde individuelle, et
aucune docstring de ce fichier ne doit prétendre le contraire.

TÉMOINS CAPTURÉS, NON IMITÉS. Les journaux témoins des gardes de cardinalité
traversent `_BoundFixture().executor()` — le runtime G1 audité réel câblé à des
clients Qdrant factices — puis sont mutés d'un seul défaut. Six contre-revues
ont falsifié des témoins plus légers : un journal écrit à la main, puis un
journal écrit par le producteur mais à travers un exécuteur sans
`stage_observer`, qui n'émettait que deux des cinq genres de phase. Chaque fois,
un relâchement taillé sur l'écart de forme restait invisible. Ne pas alléger ce
témoin : un genre de phase manquant rouvre la même faille.

PORTÉE DES DOCSTRINGS DE CE FICHIER : elles décrivent l'ORIGINE d'un défaut
au passé et le site d'émission gardé ; elles n'affirment jamais l'état présent
d'un document, qui est lu à l'exécution. Aucune garde ne relit ces docstrings :
les y faire mentir n'est détecté par rien.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from scripts.run_g1_micro_diagnostic import (
    DIAGNOSTIC_IDS,
    IDS,
    InstrumentedGenerator,
    POSITIVE_CONTROL_IDS,
    _STAGES,
    _journal_is_complete,
    run_micro,
    run_micro_to_private,
    select_cases,
)
from tests.test_g1_micro_diagnostic import _BoundFixture, _micro_cases

# Cas atteignant le générateur dans le témoin « incomplet ». Ce sont les
# PREMIERS du lot figé, et non `DIAGNOSTIC_IDS` : `_finished_shape` n'accepte
# d'écrire un journal « terminé » que si les case_id d'appel forment un PRÉFIXE
# de `IDS` (scripts/run_g1_micro_diagnostic.py:521). `IDS` entrelaçant les deux
# témoins positifs, `DIAGNOSTIC_IDS` n'est pas un préfixe : le producteur
# refuserait d'écrire ce journal, et le témoin serait de nouveau une forme
# impossible. C'est exactement ce préfixe que la contre-revue a utilisé pour
# publier un run partiel en campagne terminée.
_SHORT_LOT = IDS[:-2]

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
    """Le plafond de transport ANNONCÉ doit être celui que le code applique.

    Origine du défaut, au PASSÉ : `docs/g1-micro-cpu-preflight.md` a décrit un
    second plafond de huit tentatives au seam de transport HTTP alors que le
    code posait déjà `generator._request_cap = len(IDS)`, soit dix depuis
    `d2c4ef8` — une borne de sûreté annoncée plus serrée que celle appliquée.
    La phrase a été corrigée ; cette garde interdit qu'elle redérive, en
    comparant le numéral du document au plafond observé pendant un vrai
    `run_micro`. Elle ne décrit PAS l'état actuel du document : celui-ci est
    lu à l'exécution.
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

    def test_the_section_title_announcing_the_lot_change_is_guarded(self):
        """« le lot passe de huit à dix cas » : les DEUX numéraux sont liés au code."""
        text = _PREFLIGHT_DOC.read_text(encoding="utf-8")
        match = re.search(r"le lot passe de (\w+) à (\w+) cas", text)
        self.assertIsNotNone(
            match, "titre d'annonce du changement de lot introuvable")
        before, after = match.group(1), match.group(2)
        for word in (before, after):
            self.assertIn(word, _FRENCH_NUMERALS, f"numéral inconnu : {word!r}")
        self.assertEqual(
            (_FRENCH_NUMERALS[before], _FRENCH_NUMERALS[after]),
            (len(DIAGNOSTIC_IDS), len(IDS)),
            f"le titre annonce un passage de {before!r} à {after!r} cas alors "
            f"que le code passe de {len(DIAGNOSTIC_IDS)} à {len(IDS)}",
        )

    def test_the_historical_subset_size_sentence_is_guarded(self):
        """« les huit cas historiques, inchangés » doit suivre DIAGNOSTIC_IDS."""
        text = _PREFLIGHT_DOC.read_text(encoding="utf-8")
        match = re.search(r"\(les (\w+) cas historiques", text)
        self.assertIsNotNone(
            match, "phrase du sous-ensemble historique introuvable")
        word = match.group(1)
        self.assertIn(word, _FRENCH_NUMERALS, f"numéral inconnu : {word!r}")
        self.assertEqual(
            _FRENCH_NUMERALS[word], len(DIAGNOSTIC_IDS),
            f"le prévol annonce {word!r} cas historiques alors que "
            f"DIAGNOSTIC_IDS en compte {len(DIAGNOSTIC_IDS)}",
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
    """Cardinalité du journal, éprouvée sur le journal du CHEMIN AUDITÉ réel.

    Six contre-revues ont falsifié les versions antérieures de cette garde,
    toutes par le même vecteur, descendu à chaque fois d'une couche : le témoin
    n'était pas la forme réellement émise, et un relâchement taillé sur l'écart
    passait inaperçu. Dernier écart en date : le témoin était bien écrit par
    `run_micro_to_private`, mais à travers un exécuteur léger SANS attribut
    `stage_observer`, si bien que `run_micro` ne lui installait aucun
    observateur d'étages et que le journal n'émettait que `generation` et
    `citations` — deux genres sur cinq. Un relâchement conditionné à la
    couverture `retrieval` du lot laissait donc toute la suite verte pendant
    qu'un run audité réel de huit cas sur dix publiait `complete: true` et
    `integrity_state: verified`.

    Les témoins traversent maintenant `_BoundFixture().executor()`, c'est-à-dire
    le runtime G1 audité réel câblé à des clients Qdrant factices, qui expose
    `stage_observer` et émet les cinq genres de phase. Les cas « non atteints »
    le sont par une fenêtre de candidats VIDE, comme en production. Chaque cas
    de falsification mute ce journal réel d'un seul défaut.
    """

    maxDiff = None

    def _audited_journal(self, empty_tail):
        """Journal du chemin audité réel ; les `empty_tail` derniers cas ont une
        fenêtre de candidats VIDE et n'atteignent donc pas le générateur."""
        with TemporaryDirectory() as work, \
                TemporaryDirectory(dir=Path.home()) as out:
            fixture = _BoundFixture(Path(work))
            self.addCleanup(fixture.stop)
            real_query = fixture.query.query
            seen = {"n": 0}

            def query(collection, vector, *, query_filter, limit):
                seen["n"] += 1
                if seen["n"] > len(IDS) - empty_tail:
                    fixture.query.events.append(("dense", collection, limit))
                    return []
                return real_query(collection, vector,
                                  query_filter=query_filter, limit=limit)

            fixture.query.query = query
            generator = InstrumentedGenerator(
                "http://127.0.0.1:8000/v1", "fixture",
                lambda request, *, timeout:
                    b'{"choices":[{"message":{"content":"x [S1]"}}],'
                    b'"usage":{"prompt_tokens":1,"completion_tokens":1}}')
            journal_path = Path(out) / "journal.jsonl"
            run_micro_to_private(_micro_cases(), fixture.executor(), generator,
                                 Path(out) / "report.json", 1200,
                                 journal_path=journal_path)
            return [json.loads(line) for line
                    in journal_path.read_text(encoding="utf-8").splitlines()
                    if line.strip()]

    def test_the_witness_carries_every_stage_kind_the_audited_path_emits(self):
        """Garde de FIDÉLITÉ : c'est l'écart de forme qui a porté chaque contournement.

        Un témoin amputé d'un genre de phase rend invisible tout relâchement
        conditionné à ce genre. Ce test échoue si le témoin cesse de traverser
        le chemin audité, ou si celui-ci se met à émettre un genre de plus.
        """
        records = self._audited_journal(2)
        kinds = {r["stage"] for r in records if r.get("kind") == "stage"}
        self.assertEqual(
            kinds, set(_STAGES),
            "le témoin n'émet pas tous les genres de phase du chemin audité : "
            "un relâchement conditionné à un genre manquant serait invisible",
        )
        retrieved = {r["case_id"] for r in records
                     if r.get("kind") == "stage" and r["stage"] == "retrieval"}
        self.assertEqual(
            retrieved, set(IDS),
            "le chemin audité pose un verdict de récupération pour TOUS les cas "
            "du lot, y compris ceux dont la fenêtre est vide",
        )

    def test_a_full_audited_run_is_accepted(self):
        # Référence : sans ce succès, les refus ci-dessous ne prouveraient rien.
        self.assertTrue(
            _journal_is_complete(self._audited_journal(0), False),
            "le journal du chemin audité complet est refusé : les tests de "
            "cardinalité qui suivent seraient vides",
        )

    def test_an_audited_run_reaching_only_part_of_the_lot_is_incomplete(self):
        """LA propriété de bout en bout : un run réel partiel n'est pas complet.

        C'est l'énoncé que chaque contournement a violé en publiant
        `complete: true` sur huit cas atteints sur dix.
        """
        records = self._audited_journal(2)
        calls = [r for r in records if r.get("kind") == "call"]
        self.assertEqual(
            len(calls), len(IDS) - 2,
            "le témoin doit bien être un run où deux cas n'atteignent pas le "
            "générateur",
        )
        self.assertFalse(
            _journal_is_complete(records, False),
            f"un journal du chemin audité où seuls {len(IDS) - 2} des "
            f"{len(IDS)} cas figés atteignent le générateur est déclaré complet",
        )

    def test_call_indices_not_covering_the_frozen_range_are_incomplete(self):
        """Pince la séquence d'indices d'appel `1..len(IDS)`, et elle seule.

        Pinçage vérifié isolé : le retrait de ce seul site ne fait tomber que ce
        test.
        """
        records = self._audited_journal(0)
        for record in records:
            if record.get("kind") == "call":
                record["call"] += 1
        self.assertFalse(
            _journal_is_complete(records, False),
            "des indices d'appel décalés sont acceptés : la séquence complète "
            "n'est plus exigée",
        )

    def test_a_case_without_its_citation_verdict_is_incomplete(self):
        """Portée RÉELLE, mesurée : le COMPORTEMENT, aucun site.

        Deux sites de `_consistent_stages` refusent ce témoin et ils sont
        REDONDANTS : la boucle de couverture (`_REQUIRED_CASE_STAGES`) est
        atteinte la première, et le sous-contrôle `"citations" not in
        by_case[case_id]` de la boucle des appels refuse exactement les mêmes
        journaux. Mesuré par mutation, dans les deux sens : retirer l'une des
        deux laisse ce test VERT, retirer les deux donne un `KeyError`. Ce test
        atteste donc qu'un cas privé de son verdict de citations est refusé,
        sans attester aucun site — comme
        `test_permuted_call_case_ids_are_incomplete` plus bas. Le pinçage du
        sous-contrôle par appel est tenu par
        `tests/test_g1_micro_minimal_contract.py`, qui neutralise la boucle
        avant de muter le journal.

        Une réserve historique notait que, sous ce relâchement, le noyau levait
        `KeyError` au lieu de rendre un verdict de refus. Le site de refus de
        `_consistent_stages` rend désormais `False` pour un appel privé d'un de
        ses verdicts de seam, et c'est cette absence de plantage que le test du
        contrat minimal exige.
        """
        records = self._audited_journal(0)
        citations = [r for r in records
                     if r.get("kind") == "stage" and r.get("stage") == "citations"]
        self.assertEqual(
            len(citations), len(IDS),
            "le chemin audité pose un verdict de citations par cas du lot",
        )
        records.remove(citations[-1])
        self.assertFalse(
            _journal_is_complete(records, False),
            "un cas privé de son verdict de citations est accepté : la "
            "couverture de tout le lot par phase n'est plus exigée",
        )

    def test_a_marker_declaring_fewer_terminal_statuses_is_incomplete(self):
        """Pince `marker["terminal_status_count"] != len(IDS)`, et lui seul."""
        records = self._audited_journal(0)
        marker = [r for r in records if r.get("kind") == "run_complete"][-1]
        marker["terminal_status_count"] = len(IDS) - 1
        self.assertFalse(
            _journal_is_complete(records, False),
            "un marqueur déclarant moins de statuts terminaux que le lot figé "
            "est accepté",
        )

    def test_permuted_call_case_ids_are_incomplete(self):
        """Portée RÉELLE, mesurée, et volontairement modeste.

        Ce test NE pince PAS l'égalité `[case_id] != list(IDS)` : le retrait de
        ce seul site le laisse vert, car la permutation est en fait refusée par
        « un appel exige une phase `generation` antérieure ». Il atteste donc
        le comportement — un ordre d'appel permuté est refusé — sans attester
        un site. Ne pas le lire comme la garde de l'ordre figé.
        """
        records = self._audited_journal(0)
        calls = [r for r in records if r.get("kind") == "call"]
        calls[0]["case_id"], calls[1]["case_id"] = (
            calls[1]["case_id"], calls[0]["case_id"])
        self.assertFalse(
            _journal_is_complete(records, False),
            "deux case_id d'appel permutés sont acceptés",
        )

    def test_the_summary_line_does_not_promise_a_smaller_lot_than_it_enforces(self):
        """Garde restaurée. Portée : la PREMIÈRE ligne de la docstring seulement."""
        summary = (_journal_is_complete.__doc__ or "").splitlines()[0]
        self.assertEqual(
            _named_cardinalities(summary) - {len(IDS)}, set(),
            "la ligne de résumé de _journal_is_complete nomme une cardinalité "
            f"que la fonction n'applique pas : {summary!r}",
        )


if __name__ == "__main__":
    unittest.main()
