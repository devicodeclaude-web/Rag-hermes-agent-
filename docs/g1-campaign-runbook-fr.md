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
  Pour les nouvelles exécutions, chaque échec `backend_error` porte aussi un
  `failure_code` borné (`empty_window`, `zero_valid_citations`,
  `generator_missing_citations`, `generator_out_of_window_citations`,
  `invalid_or_missing_citations` [message générique historique/composant injecté],
  `invalid_citation`, `generator_unavailable`, `other_generation_error`) ;
  les cas réussis portent `null`. Le générateur fourni distingue désormais
  « aucune citation reconnue » d'un marqueur `[Sn]` hors fenêtre, sans accepter
  davantage de réponses ni transformer un échec en abstention. Aucun texte brut
  d'exception ni réponse rejetée ne sort dans ce champ. Le code qualifie un
  symptôme local, pas une preuve indépendante de cause : un composant injecté
  peut lever une `GenerationError` dont le message ressemble à celui du
  générateur fourni. Un record exact mais fabriqué peut également substituer
  un autre code autorisé : le contrôle de publication ne certifie que le
  vocabulaire et l'alignement des statuts, jamais la cause. Aucun verdict ou
  seuil de qualité ne doit dépendre de ce diagnostic. Les anciens reçus restent
  inchangés et ne doivent pas recevoir de codes déduits a posteriori.
  Pour lire un reçu v2 **local** sans afficher les questions, réponses, passages
  ni identifiants de cas, utiliser
  `PYTHONPATH=. python scripts/summarize_g1_receipt.py --receipt <fichier>`. Ce
  résumé vérifie l'enveloppe et la cohérence des statuts/comptes du rapport,
  mais pas l'identité du modèle ni la cause réelle des erreurs ; il affiche
  seulement les comptes, jamais les portes de sécurité ou de qualité. Un ancien
  reçu sans champ `failure_code` renvoie `diagnostics_available=false` et
  `failure_codes=null` : aucune classification rétroactive n'est produite. Ne
  jamais passer de fichier privé `data/review/` à cet outil ; ne jamais publier
  le reçu complet ou une sortie brute contenant des réponses.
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

Un premier essai G1, le 13 décembre 2026, a produit le reçu suivi
`data/results/g1_human_154_execution_receipt.json` : 31 réponses, 22 abstentions,
101 erreurs backend sur 154 cas. `scripts/summarize_g1_receipt.py` valide son
enveloppe et ses comptes, mais ses codes de panne sont indisponibles (ancien
format) : cette absence de codes ne concerne que cet essai. Ce reçu reste
`quality_gate_passed=false` et ne prouve ni la qualité
ni la correction des erreurs. Les étapes ci-dessous concernent un **nouvel**
essai externe, seulement après diagnostic et accord humain sur le coût.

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

**Aucun pod n'est présumé prêt.** Distinguer un pod **arrêté** (dont le stockage
peut encore contenir la collection) d'un pod **supprimé** (ne présumer ni index
ni cache conservés) : inspecter les volumes et la collection avant de décider
de réindexer. Ne jamais relancer l'indexeur sur une collection existante.
Sur un pod x86_64 avec **une NVIDIA A40** (≥40 GiB), Python **3.12**, CUDA et
Qdrant **1.19.0** accessible seulement sur `127.0.0.1:6333` (ne pas publier le
port), partir d'un clone propre du commit contenant ce parcours. Installer les
dépendances GPU du dépôt dans un venv Python
3.12 avec `python3.12 -m venv .venv` puis
`.venv/bin/python -m pip install --require-hashes -r requirements-gpu.lock.txt`.
Vérifier le serveur Qdrant, sa version, sa portée loopback et les permissions
avant d'exécuter : ce script ne démarre pas Qdrant, n'installe pas CUDA et ne
crée pas de pod. La collection nommée dans le manifeste doit être **absente**,
y compris comme alias ; ne pas effacer une collection existante pour la réutiliser.

```bash
# Depuis la racine du clone propre SUR LE POD (pas sur l'hôte CPU).
export RAG_CODE_REVISION="$(git rev-parse HEAD)"
export RAG_G1_MANIFEST_SHA256="$(sha256sum manifests/gpu/g1-human-154.json | cut -d' ' -f1)"
PYTHONPATH=. .venv/bin/python scripts/index_g1_runpod.py
# Si, et seulement si, le script sort sans erreur et affiche un SHA audité :
export RAG_G1_INDEX_SNAPSHOT_SHA256='<SHA affiché par le script>'
# Après contrôle indépendant de la configuration réelle du serveur vLLM :
export RAG_GENERATOR_BASE_URL='http://127.0.0.1:8000/v1'
export RAG_GENERATOR_MODEL='qwen2.5-7b-instruct'
PYTHONPATH=. .venv/bin/python scripts/run_g1_campaign_with_receipt.py --code-revision "$RAG_CODE_REVISION"
```

L'indexeur vérifie clone/manifeste/dataset/corpus/révision, les 461 documents,
les verrous de modèles BGE et le chunker du worker ; il valide les chunks
contre leurs documents (texte, ACL et provenance) et prépare le manifeste
canonique avant mutation. Le manifeste v2 impose l'encodeur BGE-M3 en **fp32**
(le reranker reste en fp16). L'indexeur pré-encode une seule fois **tous** les
chunks et valide leurs vecteurs avant de créer la collection. Un poids lexical
vide (`{}`) est un résultat admissible : le point correspondant est stocké en
dense seul ; `None` et les vecteurs mal formés restent des erreurs avant
création. Les vecteurs validés sont conservés en mémoire et réutilisés tels
quels à l'ingestion : aucun deuxième appel au modèle ne modifie les poids
lexicaux après création. Une erreur ultérieure de Qdrant ou d'audit peut
néanmoins laisser une collection partielle : inspecter, ne jamais relancer à
l'aveugle.
Le manifeste v2 cible `hermes_g1_rag_human_154_v2` : si la collection
est absente, l'indexeur peut la créer ; si elle existe, en vérifier l'état
avant tout run et ne pas la recréer par-dessus. L'ancienne v1 partielle est
conservée pour diagnostic ; ni sa présence ni un ancien SHA affiché ne prouvent
que v2 existe sur le pod courant. Après création dense+sparse et des index de
payload, l'indexeur ingère avec `QdrantChunkRepository`, puis confronte
l'empreinte canonique dérivée des chunks au scan non filtré
`audit_qdrant_index`. La sortie JSON affiche
`RAG_G1_INDEX_SNAPSHOT_SHA256`, `point_count` et `document_count` ; **ce n'est
pas un reçu GPU**. L'empreinte concerne les payloads/IDs, pas les vecteurs.
**Pas de rollback** : une erreur après création peut laisser une collection
partielle ; inspecter manuellement, ne jamais relancer aveuglément ni prendre
une sortie ancienne pour un succès. La méthode de blocage effectif des écritures
Qdrant pendant toute la campagne (audit ouverture/clôture insuffisant) et
l'identité du checkpoint réellement servi par vLLM restent à vérifier et à
consigner séparément. Le protocole est encore **DRAFT**.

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
