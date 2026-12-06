# Runner de campagne G1 — reçu auditable (human-154)

Ce document décrit le runner de la campagne **G1** (RAG de production : récupération
R3 + barrière ACL canonique + génération citée) sur la piste humaine immuable
`human-154`, et son reçu `gpu_execution_receipt.v2`. Il complète
`docs/g1-cpu-bridge.md` (câblage CPU) et `docs/g1-input-preflight.md` (prévol).

## Ce qui est DÉJÀ implémenté et testé (CPU)

- `rag_hermes/g1_audited_candidates.run_bound_audited_g1_campaign_with_records`
  exécute la campagne liée au **même runtime Qdrant audité** (URL/collection,
  source canonique épinglée, hybride dense+sparse/RRF, reranking verrouillé,
  générateur, session d'audit) et renvoie `(EvaluationReport, tuple[G1AnswerRecord])`.
  Chaque `G1AnswerRecord` porte la réponse verbatim et les citations par cas
  (`answered`/`abstained`), ou aucune réponse pour un `backend_error`. Les écarts
  de provenance/ACL, les mutations de passage et un composant qui forge un statut
  terminal avortent toute la campagne sans rapport (voir `test_g1_bound_campaign.py`).
- `rag_hermes/g1_report.build_g1_report` assemble le corps du rapport G1 (fonction
  pure, sans IO) : métriques du scoreur, `answer_records` (réponse + citations par
  cas), provenance (manifeste, dataset, source, protocole), `quality_gate_passed=False`
  et limites honnêtes. Le corps est sérialisable en JSON canonical strict, donc
  encapsulable tel quel dans un reçu v2 (voir `test_g1_report.py`).
- `rag_hermes/execution_receipt.run_with_receipt` encapsule n'importe quel worker
  en reçu v2 auto-vérifiant (déjà utilisé par G0 et BGE).

## Worker/wrapper/manifest : IMPLÉMENTÉS (exécution EXTERNE, GPU + Qdrant)

Le worker, son wrapper et le manifeste existent dans le repo. Leur cœur
d'orchestration et les helpers de résolution sont testés sur CPU
(`tests/test_g1_worker.py`) ; seuls la construction des modèles réels
(`_build_components`) et le dialogue avec un Qdrant vivant s'exécutent sur le pod.

- `scripts/run_g1_campaign.py` : `execute_g1_campaign(...)` (cœur SANS IO, testé)
  enchaîne `run_bound_audited_g1_campaign_with_records` puis `build_g1_report`.
  `main()` résout manifeste/dataset/corpus/protocole/git (helpers `_load_cases`,
  `_evaluation_manifest`, `_load_documents`, `_public_context_factory`,
  `_check_protocol_freeze` — testés contre les vrais fichiers human-154), construit
  les composants réels via `_build_components` (BGE-M3 + BGE-reranker + générateur
  vLLM `OpenAICompatibleGenerator`, décodage `temperature:0, max_tokens:512`), puis
  publie le rapport de staging (`RAG_G1_OUTPUT`) atomiquement.
- `scripts/run_g1_campaign_with_receipt.py` : wrapper calqué sur
  `run_closed_book_campaign.py` ; passe manifeste attesté + révision propre +
  chemins protégés (manifeste, dataset, corpus) à `run_with_receipt`.
- `manifests/gpu/g1-human-154.json` : générateur (= reçu G0), modèles BGE verrouillés,
  chunking, hybride RRF, `retrieval` (R3, top-8), `qdrant.collection`, `protocol`
  (DRAFT, non gelé).

### Étapes externes restantes (pod)

1. **Index Qdrant** : ingérer le corpus `human-154`
   (`data/generated/hermes_public_documents-human-154.jsonl`) dans la collection du
   manifeste, vecteurs dense+sparse BGE-M3, payloads ACL complets et index payload
   (`qdrant/payload-indexes.json`). Figer les écritures pendant la campagne.
2. **Sha du snapshot d'index** : exporter `RAG_G1_INDEX_SNAPSHOT_SHA256` = sha
   canonique de la collection ingérée (ce que l'audit d'ouverture/clôture compare).
   Le wrapper refuse une valeur absente ou mal formée ; le sha est inscrit dans
   l'environnement du reçu et dans `report.protocol.index_snapshot_sha256`.
3. **Endpoint générateur** : exporter `RAG_GENERATOR_BASE_URL` et
   `RAG_GENERATOR_MODEL` (clé API optionnelle, jamais inscrite au reçu). L'alias
   doit correspondre à `generator.served_model_name` dans le manifeste. Cela ne
   prouve PAS que le serveur vLLM sert le checkpoint/révision déclarés ; garder
   une preuve externe du lancement et des artefacts du générateur. Le rapport
   porte `served_checkpoint_verified=false` jusqu'à cette vérification.
   Les fichiers BGE sont téléchargés dans un répertoire neuf privé par run,
   vérifiés contre les verrous avant et après le chargement des modèles. Cela
   réduit le risque de cache périmé, mais ne constitue pas une protection contre
   un processus malveillant opérant sous le même compte sur le pod.
   Par défaut, ces fichiers restent hors du dépôt sous
   `~/.cache/rag-hermes/g1-models` (`RAG_G1_MODEL_ROOT` permet de changer ce lieu).
   Pour Qdrant protégé, fournir `RAG_QDRANT_G1_AUDIT_API_KEY` et
   `RAG_QDRANT_G1_QUERY_API_KEY` dans l'environnement du pod : elles sont transmises
   aux clients, jamais copiées dans l'environnement attesté du reçu. Sans clés,
   seule une instance locale isolée et non authentifiée convient.
4. **Lancer** : `PYTHONPATH=. python scripts/run_g1_campaign_with_receipt.py --code-revision <HEAD>`.
   L'URL du générateur doit être un endpoint nu `/v1`, sans identifiants,
   requête ni fragment : l'URL est inscrite dans le reçu, la clé API seulement
   dans la variable dédiée. Si le prévol refuse l'URL, **aucun nouveau run n'a
   eu lieu** : un ancien reçu au même chemin reste une preuve historique et ne
   doit pas être pris pour la sortie de cet essai. Après exécution, vérifier la
   révision et les horodatages du reçu, puis le rapatrier et le valider en v2
   AVANT tout commit.

## Discipline de preuve (rappels)

- `quality_gate_passed=False` et statut `intermediate_g1_rag_campaign` tant que le
  protocole `docs/evaluation-protocol-v2.md` n'est pas gelé et le run pré-inscrit.
- Rapatrier le reçu depuis le pod et le vérifier avec `load_consumable_receipt_v2`
  AVANT tout commit ; ne jamais committer une recopie-photo comme reçu.
- Une campagne G1 complète seule n'établit NI non-régression NI gain vs G0 : il faut
  les deux configurations sur les mêmes cas sous protocole gelé.
- La justesse des réponses n'est pas scorée hors-ligne : `answer_records` alimente
  la revue humaine aveugle ≥20 %.
