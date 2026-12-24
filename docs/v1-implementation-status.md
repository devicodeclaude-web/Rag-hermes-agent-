# État d'implémentation de la V1 locale

Ce document trace la correspondance entre les composants livrés et les critères
d'acceptation (`docs/acceptance-criteria.md`). Il ne remplace aucune
spécification : il indique seulement ce qui est réellement implémenté et vérifié,
et ce qui reste à faire. Aucun score de qualité n'est probant avant une piste
finale gelée, annotée et conforme à tous les critères de couverture.

## Composants livrés (code + tests + revue indépendante)

| Composant | Module / script | Vérification |
|---|---|---|
| Générateur RAG OpenAI-compatible (optionnel) | `rag_hermes/generator.py` (`RAG_GENERATOR_*`) | Anti-SSRF loopback-only, no-redirect, cap réponse, citations `[Sn]` validées par chaîne (pas d'`int()`), abstention exacte, fail-closed |
| Format JSON cité opt-in sur V1 | `rag_hermes/app_factory.py` (`RAG_GENERATOR_FORMAT=structured`, exige `RAG_STRICT_CITATIONS=1`) | Le service mémoire et le service Qdrant sélectionnent `StructuredCitedGenerator` seulement sur option ; le chemin HTTP testé rend les sources autorisées et refuse les sorties filtrées/tronquées (ou sans `finish_reason=stop`) par 502. Ce test CPU simulé n'est ni un run de modèle réel ni une preuve de qualité. Défaut `legacy` inchangé |
| Import local en mémoire (chunker injectable) | `rag_hermes/service.py` | Avant de remplacer une révision, compare chaque passage à un instantané du document pris avant le découpage : ACL, provenance, SHA du contenu et texte aux offsets ; refuse les identifiants en doublon **dans le même lot** et copie les passages validés. Une contradiction du chunker, un échec de son contrat ou zéro passage pour un document non vide est une panne serveur (HTTP 502), pas une erreur client ; le document blanc reste refusé par 400. La voie Qdrant garde sa propre barrière à l'écriture. **Limite : `chunk_id` n'est pas unique entre documents** ; une citation inclut aussi `document_id` et `source_uri`, et un consommateur ne doit pas indexer les sources par `chunk_id` seul. Même leur combinaison n'atteste pas l'identité de locataire en cas de collision ; ce prototype n'offre pas d'ID global de citation. Ce contrôle CPU ne prouve ni l'intégrité de l'index Qdrant ni une exécution GPU |
| Rendu de réponse citée, partagé V1/G1 | `rag_hermes/answering.py` (`answer_from_evidence`) | Module neutre (aucun import de `service`, donc pas de cycle lors du câblage G1→service) ; refuse une évidence vide en `GenerationError` (panne serveur → 502, jamais un 400 imputé au demandeur) ; marqueurs `[Sn]` résolus par chaîne sur la seule fenêtre fournie, dédupliqués, et réponse non-abstention sans citation refusée. **`strict_citations` vaut `True` par défaut** (un marqueur hors fenêtre fait échouer la réponse ; tout marqueur non fiable présent dans une réponse extractive ou un `quote` cité est refusé). `RagService` reste permissif par défaut pour compatibilité, avec opt-in explicite pour le strict. N'autorise rien : l'appelant doit avoir déjà passé la barrière ACL/provenance |
| Reranker cross-encodeur budgété (optionnel) | `rag_hermes/reranker.py` (`RAG_RETRIEVAL_K`/`RAG_TOP_K`) | Ne réordonne que des chunks autorisés ; budget de tokens vérifié avant scoring ; défaillance de composant → `GenerationError` → HTTP 502 |
| Runner d'évaluation chunking-indépendant | `rag_hermes/evaluation_runner.py` | Validation schéma stricte avant scoring ; offsets/texte canoniques ; détection de fuite ; anti-collision de labels |
| Statut terminal exclusif par cas (contrat de sortie du scoreur) | `rag_hermes/evaluation.py` | `answered`/`abstained`/`acl_error`/`backend_error` exclusifs, imposés au constructeur (`EvaluationCase.__post_init__`) **et re-vérifiés dans `evaluate()`** car `object.__new__`/`deepcopy`/`pickle` contournent `__post_init__` ; `case_id` str obligatoire ; publiés triés par `case_id` ; `terminal_status_source` déclare ce qui a été observé |
| Alimentation des statuts d'erreur par le pipeline | `rag_hermes/evaluation_runner.py` | `CaseExecutionError` est le **seul** canal : l'adaptateur de service traduit `PermissionError`→`acl_error` et `GenerationError`→`backend_error`, toute autre exception avorte la campagne (pas de réétiquetage d'une classe large en cause précise) ; cause dans `__cause__`, texte jamais publié ; un cas en panne garde ses étiquettes de pertinence avec zéro récupération (anti-gonflement du rappel) ; frontière abstention-honnête vs barrière-en-échec testée des deux côtés |
| Bornes basses anti-gonflement des précisions | `rag_hermes/evaluation.py`, `rag_hermes/campaign_summary.py`, `rag_hermes/threshold_gate.py` (protocole v2 §6) | Une panne ne peut plus relever une précision en quittant le dénominateur : imputation des pannes sur cas non-abstenants (abstention, pire cas borné). Pour les **citations** le pire cas n'est pas calculable (nombre inconnu de citations non émises) → bornes **non concluantes** (`null`) sur campagne incomplète. Le résumé synthétique relaie ces bornes **si** son rapport source les porte ; sinon il marque `legacy_missing_failure_bounds`, ne transforme pas un ancien verdict vert en preuve, et bloque la complétion. La porte de seuils existe en diagnostic explicite, mais la spec est brouillon et les rapports actuels n'offrent qu'une cellule agrégée : aucun PASS opposable |
| Porte de sécurité non blanchissable par une panne | `rag_hermes/evaluation.py` | `security_gate_passed` exige `executed_case_count == case_count` : sinon une campagne 100 % en panne ou une fuite effacée pouvait passer au vert. Le parcours audité refuse aussi de publier un rapport si un chunk autorisé récupéré/cité ne correspond pas à l'ID et au payload du manifeste contrôlé, tout en conservant les fuites ACL comme incidents distincts. Cela ne lie pas encore l'appelable à la collection effectivement interrogée. Monotonie sous panne vérifiée antérieurement (24 comparaisons déterministes + 4000 campagnes aléatoires) ; nouvelle réconciliation vérifiée sur CPU uniquement |
| Baseline générative SANS retrieval (closed-book) | `rag_hermes/closed_book.py`, `closed_book_eval.py` (`RAG_BASELINE_*`) | Sans sources, sans citations, abstention honnête, durcissement réseau partagé ; harnais d'abstention hors-ligne |
| Comparateur RAG vs closed-book | `rag_hermes/campaign_compare.py`, `scripts/compare_campaigns.py` | Abstention des deux campagnes (sentinelles distinctes) ; échantillon de revue humaine déterministe ≥ 20 % |
| Piste d'évaluation synthétique | `rag_hermes/synthetic_dataset.py`, `scripts/migrate_v1_to_synthetic.py` | 100 cas, provenance `synthetic_generated_from_corpus` jamais quality-eligible (non-circularité), spans document entier |
| Rapport-témoin synthétique | `rag_hermes/synthetic_report.py`, `scripts/synthetic_eval_report.py` | recall@k document-niveau sur corpus réel ; leak_count 0, gate actif |
| Rapport lexical humain | `rag_hermes/human_report.py`, `scripts/human_eval_report.py` | 154 cas humains revus ; résultats globaux, EN→EN, FR→EN et catégories ; publication checksum puis rapport-marqueur + vérification SHA-256 ; FR→EN diagnostic seulement |
| Rapport dense persisté (plomberie) | `rag_hermes/dense_report.py`, `scripts/dense_eval_report.py` | Pipeline persisté réel : ingestion corpus → Qdrant 1.19.0 → recherche ANN → préfiltre ACL → scoring ; embedder **déterministe, pas une embedding sémantique** → `quality_eligible=false`, `retriever=qdrant_deterministic_not_an_embedding` ; prouve la plomberie (leak_count 0), pas la qualité ; BGE-M3 réel injecté seulement au smoke GPU |
| Outillage d'annotation humaine | `scripts/annotate_eval_case.py`, `scripts/precheck_manual_batch.py`, `scripts/ingest_manual_batch.py`, `scripts/corpus_lookup.py`, `templates/manual_eval_batch.template.jsonl` | Écrit uniquement dans `data/benchmark/dataset-v2-quality-candidate.jsonl`, initialisé comme copie exacte du snapshot humain 154 ; refuse une candidate absente ou dont le préfixe gelé dérive ; n'écrit jamais dans le QA actif ni dans le snapshot immuable ; ingestion atomique fail-closed, provenance humaine et validation stricte du schéma |
| Durcissement HTTP / UI | `rag_hermes/http_api.py`, `rag_hermes/web_ui.py` | En-têtes de sécurité sur toutes les réponses, CSP stricte, JS externalisé (`/app.js`), host loopback-only |

## Correspondance avec les critères d'acceptation

| Critère (`acceptance-criteria.md`) | État |
|---|---|
| Baseline sans retrieval exécutée avec les mêmes paramètres | **Implémentée** (closed-book activable par `RAG_BASELINE_*`) ; exécution avec un vrai endpoint LLM à venir |
| Revue humaine ≥ 20 % | **Outillée** (échantillon déterministe produit par le comparateur) ; la revue elle-même reste à réaliser |
| Fuite inter-tenant 0 absolu | Barrière ACL Qdrant réelle validée par ailleurs ; le rapport synthétique confirme leak_count 0 (corpus 100 % public) |
| Élargissement de recherche après erreur ACL 0 absolu | Garanti par le service (refus fermé) ; couvert par la suite de tests |
| Validité structurelle des citations 1,00 | Générateur RAG fourni fail-closed sur citations invalides (`generator.py`, refus avant le service). **Avec un générateur injecté**, le rendu V1 est permissif par défaut : un marqueur hors fenêtre reste dans le texte publié malgré des citations résolues valides. `RAG_STRICT_CITATIONS=1` active un refus strict en V1 sans changer son défaut ; la voie G1 est déjà stricte. Ni cette option ni la métrique de résolution ne prouvent le support sémantique. Réserve reportée dans `acceptance-criteria.md` et le protocole v2 §6 |
| ≥ 300 questions gelées + couverture (privé, abstention, contradictions, injections) | **Critère non atteint** : après revue indépendante, deux cas invalides ont été rejetés et archivés (`v3na-115`, `v3cb-091`). Le dataset QA actif contient 300 cas actifs uniques, tous aux statuts `validated`, et passe `check_dataset_qa.py` (76 simples, 60 paraphrases, 60 distracteurs proches, 44 frontières de chunks, 60 sans réponse). Le plancher numérique de 300 est atteint (deux `no_answer` ajoutés, `v3na-169`/`v3na-170`, rédigés par l'humain à partir d'un scaffold et en attente de revue indépendante — l'auteur ne vaut pas réviseur indépendant) ; les rejets restent exclus. Cette piste reste distincte du snapshot de 154 cas humains éligibles qualité et ne couvre pas explicitement privé, contradictions et injections. |
| Seuils de recall/MRR/abstention | Baseline lexicale humaine mesurée : Recall@10 global 0,3361, MRR 0,1737, rappel d'abstention 0 ; comparaison dense/rerankée et intervalles de confiance encore absents |

## Reste à faire

1. **Qualifier et compléter le jeu final** : préserver séparément les 300 cas
   actifs revus du schéma QA, les deux rejets archivés et le snapshot historique
   de 154 cas humains. Soumettre à revue indépendante les deux cas ajoutés
   (`v3na-169`/`v3na-170`), puis revoir, dans une piste finale gelée et éligible
   qualité, les catégories privé, contradictions et injections ; ne pas assimiler
   le seul compte de 300 à une satisfaction du critère d'acceptation.
2. **Endpoint LLM réel** : brancher `RAG_GENERATOR_*` et `RAG_BASELINE_*` sur un
   serveur OpenAI-compatible pour produire de vraies réponses RAG et closed-book,
   puis relancer le comparateur.
3. **Revue humaine ≥ 20 %** : juger la justesse des réponses appariées
   (fichier `data/results/campaign-review-sample.jsonl`).
4. **Smoke GPU** : réexécuter avec `rejected_pairs = 0` avant de retenir le
   reranker (nécessite un GPU cloud ; voir `docs/smoke-gpu-runbook.md`).
5. **Récupérateur dense/reranké réel** : la **plomberie** dense persistée est
   faite et vérifiée sur Qdrant réel (`scripts/dense_eval_report.py`, embedder
   déterministe, `leak_count 0`). Reste à injecter le **vrai** BGE-M3 au smoke
   GPU pour mesurer le gain sémantique par rapport au plancher lexical.

## Discipline de développement

Chaque incrément ci-dessus a suivi : TDD (rouge → vert), suite complète avec
Qdrant 1.19.0 réel (0 skip), puis revue indépendante fail-closed jusqu'à
`passed=true`. Les verdicts sont conservés dans `.reviews/`.
