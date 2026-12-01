# Décision d'architecture différée — mode d'échec du budget de tokens du reranker

Statut : **DIFFÉRÉE** — à examiner APRÈS les runs G0/G1. Aucune implémentation,
aucun changement de code runtime n'accompagne ce document.

## Contexte

Quand une paire (question, passage) dépasse la fenêtre 512 tokens du reranker,
deux politiques sont possibles :

- **Échec-fermé strict (politique actuelle de `main`).** `score_authorized_pairs`
  (`rag_hermes/retrieval.py`) et `BudgetedCrossEncoderReranker` (`rag_hermes/reranker.py`)
  appellent `assert_pair_fits`, qui lève `RerankerBudgetExceeded` dès qu'UNE paire
  dépasse. Toute la requête échoue (`ERROR_TOKEN_BUDGET`, capté par `http_api.py`).
  Aucun scoring partiel, aucune troncature. Avec le chunking par tokens 384/64 déjà
  intégré, un dépassement signale une violation du contrat de chunking, qui doit
  remonter bruyamment.
- **Dégradation gracieuse « Option A » (historique, branche `fix/token-contract`,
  PR #2 CLOSED, NON intégrée).** Écarter la seule paire hors budget (journalisée),
  scorer le reste, n'échouer que si TOUTES les paires dépassent. Preuve historique
  et rationnel : `AUDIT/2026-10-08-token-contract/`.

## Pourquoi différer

Le choix dépend de mesures qu'on n'a pas encore : l'impact d'un écartement de paire
sur la qualité de classement (Recall/MRR/nDCG) n'est pas mesuré, et le protocole
d'éval v2 est encore un BROUILLON non pré-inscrit. Trancher avant G0/G1 reviendrait
à fixer une politique produit sans données. L'échec-fermé strict reste le défaut
sûr et reproductible pour le benchmark gelé en attendant.

## Garanties exigées de toute future dégradation gracieuse

Si « Option A » (ou toute variante gracieuse) est un jour adoptée, elle DEVRA
garantir, preuves à l'appui :

1. **Zéro contournement ACL** — l'écartement d'une paire pour budget n'altère jamais
   le filtrage d'autorisation ; seules des paires déjà autorisées sont concernées.
2. **Zéro troncature silencieuse** — aucune paire n'est raccourcie pour « tenir » ;
   on écarte, on ne tronque pas.
3. **Zéro dissimulation des candidats rejetés** — chaque paire écartée est tracée
   (document, nombre de tokens, raison) et exposée dans les compteurs/sorties.
4. **Distinction explicite des trois issues** — réponse COMPLÈTE (aucun écartement),
   réponse DÉGRADÉE (≥1 écartement, reste scoré), ERREUR (toutes écartées) doivent
   être des statuts distincts et non confondables, propagés jusqu'à l'API.
5. **Abstention si preuves insuffisantes** — si les passages restants ne suffisent
   pas à étayer une réponse citée, abstention plutôt que réponse dégradée trompeuse.
6. **Protection contre la manipulation du budget** — une entrée hostile ne doit pas
   pouvoir forcer l'écartement de passages pertinents (p. ex. question gonflée) pour
   biaiser le classement ; bornes et compteurs doivent résister au rejeu.
7. **Mesure de la perte de qualité** — Recall, MRR et nDCG mesurés AVEC et SANS
   écartement, sur le snapshot d'éval, pour quantifier le coût de la dégradation.
8. **Séparation stricte politique produit / politique benchmark scientifique** — le
   benchmark gelé reste en échec-fermé strict (reproductibilité) ; une dégradation
   gracieuse ne peut être activée que côté produit, derrière un drapeau explicite,
   sans jamais altérer les chiffres du benchmark.

## Rappel de périmètre

Ce document est une note de décision. Il n'introduit ni code, ni drapeau, ni
changement de benchmark/manifeste/seuil. Toute mise en œuvre fera l'objet d'un lot
dédié, revu indépendamment, après G0/G1.
