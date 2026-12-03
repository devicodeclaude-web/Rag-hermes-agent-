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

## Ce qui reste à câbler (exécution EXTERNE, GPU + Qdrant)

Le worker réel n'est pas exécutable sur l'hôte Hermes (pas de GPU, pas de Qdrant).
Il s'exécute sur le pod, calqué sur `scripts/run_bge_gpu_smoke.py` (modèles) et
`scripts/run_closed_book_campaign.py` (reçu) :

1. **Index Qdrant** : ingérer le corpus `human-154` dans une collection dédiée,
   vecteurs dense+sparse BGE-M3, payloads ACL complets et index payload
   (`qdrant/payload-indexes.json`). Figer les écritures pendant la campagne.
2. **Worker `scripts/run_g1_campaign.py`** : construit l'encodeur hybride BGE-M3,
   le reranker BGE-reranker-v2-m3 + son tokenizer, et le générateur
   `rag_hermes.generator.OpenAICompatibleGenerator` (endpoint vLLM, modèle épinglé
   du reçu G0). Projette les lignes `human-154` en `cases` (schéma evaluation-v2),
   `documents` et `context_for_case`. Appelle
   `run_bound_audited_g1_campaign_with_records(...)` puis `build_g1_report(...)`,
   et publie le rapport de staging (`RAG_G1_OUTPUT`) de façon atomique.
   - Décodage verrouillé identique au reçu G0 (`temperature:0, max_tokens:512`).
   - `embed_hybrid(query) -> (dense_list, {token_id: weight})` ; `reranker` expose
     `compute_score(pairs, batch_size, max_length, normalize)` ; `tokenizer` est
     appelable. Pour un test CPU, ces composants (plus `QdrantAuditClient`/
     `QdrantRestClient`) sont injectables/patchables — cf. `test_g1_report.py`.
3. **Wrapper `scripts/run_g1_campaign_with_receipt.py`** : identique en structure à
   `scripts/run_bge_gpu_campaign.py`/`run_closed_book_campaign.py`. Passe le
   manifeste attesté, la révision de code propre et les chemins protégés à
   `run_with_receipt`. Le seul artefact consommable est le reçu v2.
4. **Manifeste `manifests/gpu/g1-human-154.json`** : `job_id`, `generator`
   (repo_id/revision/decoding = reçu G0), `corpus.questions` = dataset human-154,
   `models.embedding_lock`/`reranker_lock`, `qdrant.collection`, `retrieval`
   (R3, top-8 après reranking), `protocol` (DRAFT, non gelé).

## Discipline de preuve (rappels)

- `quality_gate_passed=False` et statut `intermediate_g1_rag_campaign` tant que le
  protocole `docs/evaluation-protocol-v2.md` n'est pas gelé et le run pré-inscrit.
- Rapatrier le reçu depuis le pod et le vérifier avec `load_consumable_receipt_v2`
  AVANT tout commit ; ne jamais committer une recopie-photo comme reçu.
- Une campagne G1 complète seule n'établit NI non-régression NI gain vs G0 : il faut
  les deux configurations sur les mêmes cas sous protocole gelé.
- La justesse des réponses n'est pas scorée hors-ligne : `answer_records` alimente
  la revue humaine aveugle ≥20 %.
