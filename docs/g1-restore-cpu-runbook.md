# Restauration Qdrant G1 — procédure CPU x86_64 (sans GPU)

Ce document complète le protocole `docs/g1-snapshot-restore-protocol.md` de la PR de documentation séparée. **Aucun snapshot G1 réel ni corpus verrouillé n'est fourni à la CI.** Le banc `scripts/integration_g1_qdrant_restore.py` construit quatre points synthétiques, crée un snapshot natif sur un vrai serveur 1.19.0, exerce les refus, puis restaure vers une autre instance de stockage. Il ne valide pas le snapshot de l'utilisateur. Le verdict réel sur x86_64 n'est disponible qu'après exécution du workflow sur le SHA de cette branche ; sur l'hôte ARM/PRoot, `/proc/net/tcp` est inaccessible et le banc est BLOCKED, jamais PASS.

## Préparer indépendamment les quatre preuves privées

1. Fichier `snapshot.snapshot` original provenant du propriétaire, copié hors dépôt dans un volume privé ; demander son **SHA-256 en texte** et comparer localement avant toute lecture Qdrant. Une capture ou une valeur déduite du fichier copié ne remplace pas l'attestation du propriétaire. Ne pas exécuter sans ce SHA.
2. Archive officielle `qdrant-x86_64-unknown-linux-musl.tar.gz` v1.19.0 : l'orchestrateur vérifie le SHA épinglé par `qdrant/runtime.lock.json`, extrait uniquement le binaire et vérifie `--version`. N'utiliser ni un Docker tag flottant, ni un binaire non vérifié.
3. `producer-chunks.json` privé : tableau JSON de champs correspondant exactement aux `Chunk` **produits lors de l'ingestion** dans l'ordre producteur (7 367 chunks, 461 `document_id`). Générer indépendamment à partir du producteur et du corpus autorisé, pas par `scroll` du snapshot restauré. L'outil ne fournit pas de commande de reconstitution de ces chunks depuis le corpus verrouillé : si cette preuve n'existe pas, **G-R7/G-R11 restent BLOCKED**, pas de PASS.
4. SHA logique original `RAG_G1_INDEX_SNAPSHOT_SHA256` en texte, distinct du SHA du fichier, et `probe.json` privé : objet `dense` (vecteur de 1024 flottants issu du même encodeur), `sparse` (`indices`/`values` issus du même encodeur), `context` et `forged` (objets `AuthorizationContext` avec `tenant_id`, `user_id`, `groups`, `clearance`). Le témoin doit répondre dans les trois voies et la requête falsifiée ne doit rien trouver. Si digest ou témoins indépendants absents, ne pas qualifier ; le digest absent ou contradictoire avec les chunks est refusé **avant tout upload**. Le banc synthétique vérifie aussi un intrus du même tenant mais d'un autre propriétaire.

Aucune clé API ne doit être placée dans la ligne de commande ou le dépôt ; le gestionnaire de session lance un Qdrant local **sans authentification sur loopback**. Ne pas l'utiliser sur un loopback partagé avec des processus non fiables. Choisir un hôte Linux x86_64 CPU dont `/proc/net/tcp`, `/proc/<pid>/stat`, les ports 6333/6334/6335 et un répertoire privé neuf sont disponibles. Avant toute commande : vérifier que le chemin de travail neuf et le snapshot sont hors dépôt, sur un stockage privé ; n'utiliser aucune URL de récupération. Sur la machine actuelle ARM/PRoot, ne pas lancer un essai en prétendant prouver cette intégration.

```bash
# Sur l'hôte x86_64 privé UNIQUEMENT ; valeurs réelles communiquées par l'opérateur.
sha256sum /chemin/prive/snapshot.snapshot
PYTHONPATH=. python3.12 scripts/g1_qdrant_restore.py \
  --snapshot /chemin/prive/snapshot.snapshot \
  --sha256 "${SHA256_SNAPSHOT_TRANSMIS_EN_TEXTE}" \
  --archive /chemin/prive/qdrant-x86_64-unknown-linux-musl.tar.gz \
  --architecture x86_64-unknown-linux-musl \
  --workdir /chemin/prive/session-neuve-absente \
  --original hermes_g1_rag_human_154_v2 \
  --target hermes_g1_rag_human_154_v2_restored_NEW \
  --producer-chunks /chemin/prive/producer-chunks.json \
  --logical-sha256 "${RAG_G1_INDEX_SNAPSHOT_SHA256_ORIGINAL}" \
  --probe /chemin/prive/probe.json
```

L'orchestrateur vérifie fichier et binaire avant démarrage, lance `g1_qdrant_session` avec environnement QDRANT nettoyé, ports distincts et stockage neuf, vérifie le PID et ses sockets, refuse collection **et alias** existants, effectue un seul upload multipart `priority=snapshot` + `checksum`, puis compte exact, inventaire paginé, schéma/ACL, audit logique, requêtes dense/sparse/RRF avec ACL falsifiée. `PASS` ne sort qu'après arrêt confirmé de l'instance. Une erreur laisse le stockage et la collection intacts ; **jamais de suppression ni de rejeu sur le même nom**. Si un upload a pu créer une collection partielle, l'inspecter en lecture seule et choisir un nouveau nom ainsi qu'un nouveau stockage pour une seconde tentative explicitement approuvée. Un refus de schéma/empreinte signifie BLOCKED/FAIL, pas une permission d'indexer ou de lancer une campagne.

Pour le banc gratuit, la PR brouillon #182 déclenche `qdrant-session-integration` sur `ubuntu-24.04` ; conserver son log de preuve, le SHA de commit et le verdict **du nouveau SHA après chaque correction**. Une ancienne CI verte ne couvre pas ce nouveau diff. Aucun GPU, snapshot utilisateur, dataset verrouillé ou location n'est nécessaire au banc synthétique.

Limites : garde d'absence et comptages ne sont pas transactionnels avec les écritures concurrentes ; digest logique couvre les payloads, pas les vecteurs (`vector_identity_verified: false`, `model_quality_verified: false` dans le verdict) ; un snapshot modifié après le hachage local avant l'upload serait une course TOCTOU (checksum serveur protège seulement le contenu attendu) ; l'authentification locale n'est pas activée. Ne jamais présenter ce PASS comme une preuve de qualité RAG ou d'immuabilité.
