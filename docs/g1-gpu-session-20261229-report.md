# Compte rendu technique — session GPU G1 n°1 (29/12/2026)

Ce document est un **compte rendu**, pas un reçu. Aucune ligne ci-dessous ne vaut
attestation machine : les reçus consommables du projet sont les fichiers
`gpu_execution_receipt.v2` rechargeables par `load_consumable_receipt_v2`, et
**aucun n'a été produit par cette session**. Le document sépare donc quatre
registres, jamais mélangés : faits **déclarés** par le propriétaire, preuves
**disponibles** et rejouables, informations **manquantes**, validations **non
réalisées**.

## 1. Code exécuté

- Révision : `880be24cb7285e4a4c9c244c7d8783a711d22d9e`, commit de fusion de la
  PR #178 sur `main` (fusionnée le 29/12/2026 à 15:27 UTC).
- Contenu du lot #178 : `scripts/g1_qdrant_session.py` (gestion de session
  Qdrant avec preuve d'identité PID/socket), `scripts/integration_g1_qdrant_session.py`
  (banc d'intégration réel), `scripts/runpod_g1.sh` (phases de session),
  `scripts/check_g1_preflight_hardware.py` (garde matérielle), le workflow
  `.github/workflows/qdrant-session-integration.yml` et l'extension de
  `qdrant/runtime.lock.json` au bloc `archives` (aarch64 **et** x86_64).
- Manifeste de campagne épinglé : `manifests/gpu/g1-human-154.json`,
  SHA-256 `68df1a8b766134182d6901d4ce949ebc8d4990829533ba2c59fb8f7cedc07f29`.

## 2. Faits déclarés par le propriétaire

Source : captures de la session RunPod et confirmations orales du propriétaire.
Ces captures **ne sont pas** sur l'hôte d'audit (dernière capture présente :
28/12/2026). Elles ne sont donc ni citables ni vérifiables ici ; elles sont
reproduites comme déclarations.

| Déclaration | Nature |
| --- | --- |
| GPU NVIDIA A40, 44,99 Gio annoncés par le prévol | matériel |
| Architecture x86_64, Python 3.12.3 | plateforme |
| Prévol G1 : PASS, aucun bloqueur | verdict de script |
| Dataset historique : 154 questions | entrée |
| Qdrant 1.19.0, empreinte d'archive vérifiée | runtime |
| Dépendances installées, CUDA disponible | environnement |
| Audit Qdrant réel réussi ; ACL falsifiée refusée | contrôle |
| Indexation BGE-M3 terminée | mutation |
| 461 documents, 7 367 points vectoriels | cardinalités |
| Dense 1024, distance Cosine, collection `hermes_g1_rag_human_154_v2` | schéma |
| Statut collection `green`, optimiseur `ok` | état serveur |
| VRAM 0 Mio utilisés après indexation | ressource |
| Snapshot natif Qdrant ≈ 111 Mo créé | artefact |
| Snapshot + `SHA256SUMS.txt` rapatriés sur Windows, empreintes source et destination concordantes | transfert |
| Instances Qdrant arrêtées, pod supprimé | clôture |

## 3. Preuves disponibles et rejouables

Vérifiées sur l'hôte d'audit le 29/12/2026 :

1. **CI distante sur le SHA exact `880be24`** : deux workflows en `success`,
   runs `52552425663` et `52552425651` (« Lock install x86_64 Python 3.12 » et
   « Qdrant session integration (CPU, x86_64) »). Le second exerce un Qdrant
   1.19.0 réel **sans aucun double** et exige dix propriétés textuelles, dont
   le refus d'une collection ou d'un alias préexistant et 154 points
   synthétiques. Il prouve l'**infrastructure de session**, pas la qualité
   sémantique, et n'a jamais touché la collection G1.
2. **Cardinalités d'entrée recalculées localement**, concordantes avec les
   empreintes déjà publiées dans `docs/g1-micro-cpu-preflight.md` :
   - corpus `data/generated/hermes_public_documents-human-154.jsonl` :
     **461 lignes**, SHA-256 `af0631abbffaab14b180abc4531497665a6104d6685328d6abbe53a565c53866` ;
   - questions `data/benchmark/dataset-v2-human-154.jsonl` : **154 lignes**,
     SHA-256 `4613e8b3b84fb7b24ad66cf01329f40d95934bec189fe7f6cddf1eb751c767d4`.
   Le « 461 documents » déclaré concorde donc avec le corpus épinglé ; le
   nombre de points, lui, reste invérifiable hors de l'index.
3. **Schéma attendu** épinglé par le code et le manifeste, donc opposable au
   snapshot lors de la restauration : dense 1024 (`embedding.dense_dimension`,
   contrôlé en dur par `scripts/index_g1_runpod.py:60`), vecteurs sparse
   activés (`provision_collection(..., sparse=True)`), onze index de payload
   déclarés par `qdrant/payload-indexes.json` dont `tenant_id` en
   `is_tenant: true`, `visibility`, `owner_id`, `allowed_group_ids`,
   `allowed_user_ids`, `classification`, `tombstone`, `document_id`,
   `doc_version`, `acl_version`, `source_sha`.
4. **Empreintes d'archives Qdrant 1.19.0** des deux architectures dans
   `qdrant/runtime.lock.json` (`server_commit` `74f3e85b…`), ce qui rend la
   restauration reproductible sur l'une ou l'autre plateforme.

## 4. Informations manquantes

Aucune de ces valeurs n'est connue de l'hôte d'audit ; elles ne doivent être ni
devinées ni reconstituées de mémoire :

- Le **nom de fichier exact** du snapshot et son **SHA-256** (le propriétaire
  déclare une concordance source/destination, mais la valeur n'a pas été
  transmise ; sans elle, aucun contrôle indépendant n'est possible).
- La **taille exacte** en octets (« environ 111 Mo » n'est pas une empreinte).
- L'**empreinte logique de l'index** retournée par l'indexeur
  (`RAG_G1_INDEX_SNAPSHOT_SHA256`, le digest de manifeste de payload canonique).
  C'est la clé de voûte de toute réutilisation : sans elle, un index restauré ne
  peut pas être rattaché à la campagne à venir.
- La sortie JSON complète de l'audit d'ouverture/clôture, l'inventaire `scroll`
  par `document_id`/`chunk_id`, et le détail des **points dense-only** éventuels
  (un mapping lexical vide est valide : la collection peut légitimement contenir
  des points sans vecteur sparse, ce que le compte global ne révèle pas).
- La répartition des 7 367 points par document, donc la preuve qu'aucun document
  n'est partiellement indexé.
- Les mesures de **VRAM pendant** l'indexation (le « 0 Mio » déclaré est un état
  *après* libération, pas un pic), la **durée** des phases et le **coût** réel
  de la session.
- La version exacte renvoyée par `qdrant --version` sur le pod et l'empreinte du
  binaire effectivement lancé.

## 5. Validations non réalisées

- **Aucune mesure de qualité RAG** : ni recherche dense, ni sparse, ni hybride,
  ni reranking, ni génération, ni citation. L'index n'a jamais servi une requête.
- **Aucun reçu de campagne** : l'index et son éventuel digest ne constituent ni
  un reçu, ni un verdict. Aucune campagne G1, même partielle, n'a été lancée.
- **Aucune relecture du snapshot** : il n'a jamais été restauré, donc jamais
  relu. Un fichier dont l'empreinte est stable peut être un snapshot
  structurellement inutilisable ; la seule preuve d'un snapshot est une
  restauration qui rend les mêmes cardinalités et le même schéma.
- **Portabilité d'architecture non testée** : le snapshot a été produit par un
  Qdrant x86_64. Sa restauration par un binaire aarch64 de même version n'est
  documentée ni comme garantie ni comme interdite par l'éditeur ; c'est une
  hypothèse à éprouver, pas un acquis.
- **Aucun contrôle ACL sur l'index restauré** : le refus d'une ACL falsifiée
  déclaré pendant la session portait sur l'index vivant du pod, désormais
  détruit avec lui.
- **Aucune vérification que le pod a bien été détruit** côté facturation.

## 6. Reçus supplémentaires nécessaires

Classés par possibilité de production. Le pod ayant été supprimé, une partie des
reçus de la session n°1 est **définitivement perdue** ; ne pas la réclamer, la
reconstituer lors de la session n°2.

**Produisibles maintenant, sans GPU, à partir du snapshot :**

1. `sha256sum` du fichier de snapshot et contenu de `SHA256SUMS.txt`, transmis
   comme texte (jamais comme capture) — préalable absolu à toute restauration.
2. Taille en octets et nom de fichier exact.
3. Après restauration isolée : `/collections/<cible>` (statut, optimiseur,
   `vectors.size`, `distance`, présence des vecteurs sparse nommés), le compte
   exact via `points/count {"exact": true}`, l'inventaire `scroll` paginé
   jusqu'à `next_page_offset: null` sur `document_id`/`chunk_id`, la liste des
   index de payload, et le recalcul de l'empreinte logique comparée à celle de
   l'indexation.
4. Dix recherches de qualification (dense, sparse, hybride) sur l'index
   restauré, avec filtre ACL et avec ACL falsifiée refusée.

**Perdus avec le pod, à reproduire en session n°2 :**

5. Sortie machine du prévol matériel et de `nvidia-smi` sur le pod.
6. Pic de VRAM pendant l'encodage, durées de phase, journal de l'indexeur.
7. Sortie JSON de l'audit d'ouverture/clôture de la collection d'origine et la
   valeur `RAG_G1_INDEX_SNAPSHOT_SHA256` émise par l'indexeur. **Si cette valeur
   figure sur une capture de la session, la transmettre en texte : elle évite de
   réindexer pour rattacher l'index restauré à la campagne.**

## 7. Règles de conservation

- **Le snapshot n'est pas publié dans GitHub**, ni en release, ni en LFS, ni en
  pièce jointe d'issue : 111 Mo d'un index dérivé du corpus, dans un dépôt
  public. Il reste un artefact privé, référencé uniquement par son empreinte.
- Les empreintes, elles, sont publiables et doivent l'être : ce sont elles qui
  rendent la restauration vérifiable.
- Les datasets verrouillés (`dataset-v2-human-154.jsonl`, corpus associé) ne
  sont pas modifiés par ces travaux.
