# Issue #71 — CLI de réconciliation (lecture seule, sans bascule)

Dernière étape avant une **décision de bascule manuelle** : après réingestion dans une génération neuve, vérifier que l'index concorde avec la copie canonique, et lister les divergences pour l'opérateur.

## Ce que fait `scripts/reconcile_generation.py`

CLI opt-in en **lecture seule** au-dessus de la bibliothèque de réconciliation déjà testée :

- `plan_canonical_index_reconciliation` énumère les points **manquants / inattendus / divergents** (noms de champs seulement) ;
- `audit_canonical_copy_index` est la **porte fail-closed** (concordant ou non) ;
- `render_divergence_report` rend un rapport sûr : formes d'identifiants de points et **noms de champs** uniquement, jamais le texte des documents, les valeurs ACL, la clé d'audit ou l'ancre.

Entrées sensibles depuis l'**environnement, jamais argv** : `RAG_CANONICAL_ANCHOR_SHA256` (ancre canonique approuvée hors bande, requise) et `RAG_QDRANT_AUDIT_API_KEY` (credential Qdrant **lecture seule** ; vide = Qdrant non authentifié/local). Le client d'audit est un scroller non filtré sans méthode de mutation.

Codes de sortie : **0** concordant · **3** divergences énumérées pour réparation · **2** erreur/état ambigu (message générique, sans fuite).

## Ce que cette commande ne fait PAS (par conception)

- **Aucune bascule** : pas d'alias, d'échange de collection, de restauration `inactive→active` ni d'endpoint. La décision de bascule reste **manuelle**, par l'opérateur, après lecture de ce rapport.
- N'établit pas l'identité réseau du serveur ni l'immutabilité : un rapport concordant atteste les IDs/payloads observés au moment du scan, pas les vecteurs, ni l'absence d'écritures cachées, ni les requêtes ultérieures (limites héritées de la bibliothèque).

## Tests

- `tests/test_reconcile_generation_cli.py` : 7 tests CPU via contexte injecté (concordant → code 0, point manquant/inattendu → code 3 avec énumération, rapport log-safe, clé depuis l'environnement, ancre manquante/erronée → code 2 sans scan) + 1 intégration Qdrant réel (skipUnless `QDRANT_INTEGRATION_URL`) qui réingère puis réconcilie une génération comme concordante.
- Suite CPU complète OK. Qdrant **1.19.0** local OK (chunker de test ; le chemin modèle n'est pas requis pour la réconciliation, qui ne relit pas les vecteurs).
