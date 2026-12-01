# Provenance et intégrité — preuve « contrat de tokens » (Lot 2)

Ce document accompagne trois fichiers de preuve HISTORIQUES récupérés par SALVAGE
ciblé. Il ne modifie aucun de ces fichiers ; il documente leur origine, leur
intégrité, leur méthode et leurs limites, et le verdict de reproductibilité sur
`main` actuel. Les preuves elles-mêmes sont conservées octet pour octet.

## 1. Origine (provenance Git)

- Commit source unique : `39f0039bf1f619d71807d4265dfc7f308f695c70`
  (« fix(reranker): close token budget contract (Option A: per-pair reject + continue) », 2026-10-08).
- Parent du commit = merge-base avec `main` : `cc041e7a0eff651264f9ed52f8b2ec15daa4a517`.
  Autrement dit la branche `fix/token-contract` = `main@cc041e7` + ce seul commit.
- Branche d'origine `fix/token-contract`, PR #2 : **CLOSED, jamais mergée**.
  Au moment du SALVAGE la branche était à **422 commits de retard** sur `main`.
- Récupération effectuée par extraction verbatim des blobs (`git cat-file blob`),
  **sans cherry-pick** du commit, **sans** récupérer le code runtime « Option A »
  ni les autres fichiers du commit.

## 2. Intégrité des octets (vérifiée)

Les fichiers sur disque sont identiques bit pour bit aux blobs de `39f0039`
(`git hash-object` sur disque == hash du blob d'origine) :

| Fichier | Octets | Blob Git d'origine (== git hash-object sur disque) | SHA-256 du contenu |
|---|---:|---|---|
| `findings.md` | 4574 | `69a709c37e4897e7f40b630ff3fa6d82983fd480` | `31128bc5eaf78b888b5be62e57e242cbdc80a9be5f694b4ec3c0d88a752dcdfd` |
| `measure_token_budget.py` | 5409 | `ab5361b10864295cbe56f7b67bd837d7066484d5` | `a92713d37072ac889f58ede5491732bb822766e4b37402944a294ddfbe0f8691` |
| `token_budget_measurement.json` | 1169 | `aef55d68d7c011506187e8fa7533652b495251ff` | `4275766648d695f6705afcde186ffa3a87a66005d1af9f3fccc39e37620caede` |

Scan de secrets : aucun motif (clé API, token, secret, clé privée) trouvé dans les
trois fichiers. Le chemin de tokenizer local et la révision HF ne sont pas des secrets.

## 3. Méthode de mesure (telle que décrite dans les preuves)

- Classification déclarée : `exact_token_count_cpu_only_no_gpu`.
- Tokenizer : `BAAI/bge-reranker-v2-m3` @ révision verrouillée
  `953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e`, chargé en local, **CPU uniquement**
  (tokenisation seule ; aucun forward GPU du reranker).
- Corpus : 465 documents (461 publics `data/generated/hermes_public_documents.jsonl`
  + 4 fixtures `data/fixtures/private_and_synthetic_documents.jsonl`) × 10 questions
  (`data/fixtures/smoke_questions.jsonl`).
- Mesure : longueur EXACTE de chaque paire question+passage
  (`len(q) + len(p) + 4` tokens spéciaux XLM-R, invariant vérifié dans le script),
  pour deux stratégies de découpage : ancien par mots (420/40) vs nouveau par
  tokens (384/64). Fenêtre reranker = 512.

## 4. Résultats HISTORIQUES (2026-10-08) — PAS une mesure de `main` actuel

> Avertissement : ces chiffres datent du 2026-10-08 sur le commit `39f0039`.
> Ils ne constituent PAS une mesure de l'état courant de `main` et ne doivent
> jamais être présentés comme tels.

| | Avant (mots 420/40) | Après (tokens 384/64) |
|---|---:|---:|
| chunks | 2 945 | 7 371 |
| passage tokens (min/p50/p95/max) | 28 / 873 / 1252 / 2054 | 28 / 384 / 385 / 386 |
| paires q×chunk (min/p50/p95/max) | 35 / 882 / 1261 / 2065 | 35 / 393 / 395 / 397 |
| paires > 512 | 26 761 / 29 450 (90,87 %) | 0 / 73 710 (0 %) |

## 5. Vérification CPU effectuée MAINTENANT (cohérence interne, sans tokenizer)

Recalcul indépendant à partir du seul JSON (aucune dépendance lourde) :
- `pairs_total` == `chunks` × 10 questions : 2 945×10=29 450 ✓ ; 7 371×10=73 710 ✓.
- `fraction_over` recalculée : 26 761/29 450 = 0,9087 ✓ ; 0/73 710 = 0,0 ✓.
- `derived_passage_budget` : 512 − 96 − 32 = 384 ✓ (marge question nommée 96 + réserve spéciaux 32).
- Contrat paire ≤ 512 : max paire APRÈS = 397 → marge de 115 tokens.

C'est une vérification d'**intégrité arithmétique interne**, pas une re-mesure du
tokenizer. La re-mesure au tokenizer réel est traitée au §6.

## 6. Reproductibilité du script sur `main` actuel — VERDICT : NE TOURNE PAS TEL QUEL

Le script `measure_token_budget.py` n'a **pas** été exécuté ici, pour deux raisons :
d'abord parce que son `main()` **réécrit** `token_budget_measurement.json`
(l'exécuter altérerait la preuve) ; ensuite parce que, testé par résolution
d'imports/signatures (sans appeler `main()`), il rencontre deux blocages sur `main`
actuel :

1. **Dépendance historique absente du code.** Le script importe
   `rag_hermes.reranker_budget.passage_token_budget`. Cette fonction n'a jamais été
   mergée dans `main` (elle vivait uniquement sur la branche) → `ImportError` /
   `AttributeError` à l'import. C'est une limitation **documentée, non corrigée** :
   on ne modifie pas la preuve pour la faire tourner.
2. **Dérive d'environnement.** Le venv courant `/root/work/venv` a `tokenizers==0.22.2`,
   or `transformers` installé exige `tokenizers>=0.23.1,<0.24.0` → `import transformers`
   échoue. Blocage d'environnement, indépendant du script.

Éléments de compatibilité vérifiés (NON bloquants) :
- `rag_hermes.dataset.load_documents` / `load_questions` : présents, importables.
- `rag_hermes.ingestion.chunk_document` / `chunk_document_tokens` : présents ;
  la signature de `chunk_document_tokens` sur `main`
  `(document, tokenizer, *, max_passage_tokens=384, overlap_tokens=64, tokenizer_name, tokenizer_revision)`
  est **compatible** avec l'appel du script.
- `rag_hermes.reranker_budget.count_pair_tokens` : présent.
- Données attendues présentes : 461 + 4 docs, 10 questions.
- Tokenizer local `/root/work/models/bge-reranker-v2-m3` : présent.
- `py_compile` du script : OK (syntaxe valide sur Python courant).

Conséquence : pour rejouer la mesure sur `main`, il faudrait (hors de ce SALVAGE,
et sans jamais écraser le JSON de preuve) soit restaurer un `passage_token_budget`
local, soit dériver 384 autrement (par ex. via le manifeste `gpu_job.py` qui porte
déjà `question/passage/special` sur `main`), ET aligner `tokenizers`/`transformers`.
Ce travail n'est pas requis par le SALVAGE : la preuve historique se suffit comme
archive de provenance, et la re-mesure exacte reste un geste CPU possible ultérieur.

## 7. Résidu 384 → 386 et respect du contrat courant

- `chunk_document_tokens` vise `max_passage_tokens = 384`, mais le passage
  **ré-encodé** atteint jusqu'à 386 tokens (p95 385, max 386). Cause : le découpage
  se fait par offsets de caractères puis re-tokenisation ; cette re-tokenisation
  n'est pas identique au comptage par tokens du span d'origine (dérive ±2). Aucune
  troncature silencieuse n'est introduite — c'est un léger dépassement de la CIBLE
  de passage, pas du budget de paire.
- Le contrat réellement contraignant est **paire ≤ 512**. Avec le résidu, la paire
  maximale mesurée est **397** (= 386 passage + question + 4 spéciaux), soit **115
  tokens de marge** sous 512. Le contrat est donc respecté largement.
- Sur `main` aujourd'hui, la double garde subsiste : à l'ingestion,
  `ingestion_events.py` valide `1 <= token_count <= max_passage_tokens` (niveau
  événement, sur le span) ; au reranking, `reranker_budget.assert_pair_fits` lève
  `RerankerBudgetExceeded` si une paire dépasse 512. Le +2 de ré-encodage reste
  absorbé par la marge (réserve question 96 + spéciaux 32) et n'a jamais rapproché
  la paire de la limite dans la mesure.

## 8. Compatibilité CI (statique)

- `.github/workflows/dataset-qa.yml` : déclenché uniquement par des chemins
  `data/**`, `manifests/locks/**`, scripts QA — **non déclenché** par des fichiers
  sous `AUDIT/`. Aucun benchmark / lock / manifeste touché.
- `.github/workflows/lock-install-x86_64-py312.yml` : contrôle universel.
  `scripts/run_ci_strict.py` ne collecte que `tests/test_*.py` → le script sous
  `AUDIT/` n'est **ni importé ni compilé** par la CI (son import historique manquant
  ne peut donc pas casser la CI). Scan `gitleaks` sur l'historique complet : aucun
  secret dans les fichiers ajoutés.

## 9. Périmètre de ce SALVAGE (ce qui n'a PAS été fait)

- Aucun changement de code runtime, de benchmark gelé, de manifeste G0/G1, de seuil
  d'évaluation.
- Aucun cherry-pick intégral du commit `39f0039`.
- Aucune réintroduction de « Option A » (reject-and-continue) ni de
  `passage_token_budget` / `RejectedPair` / statut `token_budget_error`.
- Aucun lancement GPU.
- La décision produit « Option A vs échec-fermé strict » est consignée séparément
  dans `docs/token-budget-failure-mode-decision.md` comme décision différée.
