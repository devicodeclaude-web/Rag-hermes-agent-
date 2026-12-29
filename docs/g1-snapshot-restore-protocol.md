# Protocole de restauration du snapshot Qdrant G1 (tranche CPU)

Objet : restaurer, **sans GPU**, le snapshot natif produit par la session G1 du
29/12/2026 et le **qualifier** avant toute réutilisation. Tant que ce protocole
n'a pas rendu un verdict PASS, l'index sauvegardé est un fichier, pas un index.

Non-objectifs : aucune mesure de qualité RAG, aucune génération, aucune
campagne, aucune modification des datasets verrouillés, aucune dépense GPU.

## 1. Ce que l'éditeur garantit, et ce qu'il ne garantit pas

Documentation Qdrant (à revérifier à l'étiquette exacte avant exécution) :

- **Compatibilité de version** : un snapshot se restaure sur la même version
  mineure ou la suivante. Produit par 1.19.0, il est donc restaurable par
  1.19.x et 1.20.x. Notre verrou `qdrant/runtime.lock.json` épingle 1.19.0 sur
  les deux architectures : la restauration se fait sur **1.19.0 exactement**,
  pas sur « une version récente ».
- **Trois voies de restauration** : URL ou fichier local
  (`PUT /collections/{c}/snapshots/recover`), téléversement
  (`POST /collections/{c}/snapshots/upload`), ou au démarrage du serveur.
  `service.enable_snapshot_url_recovery: false` — notre durcissement contre le
  SSRF — laisse fonctionner **le fichier local et le téléversement**. On
  n'utilise donc jamais d'URL.
- **Le serveur ÉCRASE** : « this will overwrite any collection data stored on
  the node ; if the collection does not exist, it will be created ». Le refus
  d'écrasement **n'existe pas côté serveur** : il doit être posé côté client,
  avant l'appel, exactement comme la garde de l'indexeur (`scripts/index_g1_runpod.py:102`
  teste `list_collections()` **et** `collection_exists()` pour attraper aussi un
  alias).
- **Piège du `priority`** : la valeur par défaut est `replica`, qui privilégie
  les données *existantes*. Restaurer une collection neuve avec la valeur par
  défaut rend une collection **vide** avec un statut `ok` : c'est le faux vert
  le plus dangereux de cette tranche. La restauration exige `priority=snapshot`,
  et la garde doit refuser toute autre valeur.
- **Option `checksum`** : les deux endpoints acceptent un SHA-256 vérifié par le
  serveur avant restauration. On le passe **en plus** de notre propre
  `sha256sum` local, jamais à la place.
- **Aucune garantie de portabilité entre architectures** : rien n'affirme qu'un
  snapshot x86_64 se restaure sur aarch64. C'est une hypothèse à éprouver
  empiriquement, avec un repli prévu (§3).

## 2. Portes de qualification (G-R1 … G-R12)

Chaque porte est bloquante et fail-closed ; aucune n'est franchissable par un
affichage. L'ordre est contraignant.

| Porte | Contrôle | Refus |
| --- | --- | --- |
| G-R1 | SHA-256 du fichier recalculé localement == valeur transmise par le propriétaire, **avant** toute lecture par Qdrant | empreinte absente, divergente, ou fournie sous forme d'image |
| G-R2 | Binaire Qdrant 1.19.0 vérifié par l'empreinte d'archive du verrou, et `--version` relue | toute autre version ou empreinte |
| G-R3 | Instance isolée : stockage de session neuf hors dépôt, environnement purgé de toute variable `QDRANT__*` héritée, `cluster.enabled=false`, CORS et télémétrie off, `enable_snapshot_url_recovery=false`, ports HTTP/gRPC/P2P disjoints et libres | stockage préexistant, port occupé, variable héritée |
| G-R4 | Collection de destination **absente**, nom distinct de la collection d'origine, vérifié par `list_collections()` ET `collection_exists()` (alias compris) | collection ou alias présent → refus, jamais d'écrasement |
| G-R5 | Appel de restauration en fichier local ou téléversement, `priority=snapshot` explicite, `checksum` transmis, sans URL | priorité par défaut ou absente, URL, redirection |
| G-R6 | Compte exact `points/count {"exact": true}` == **7 367** | tout écart, y compris supérieur |
| G-R7 | Inventaire `scroll` paginé jusqu'à `next_page_offset: null`, `document_id` distincts == **461**, et chunks par document comparés à l'ordre d'ingestion du corpus | document absent, document partiel, point inattendu |
| G-R8 | Schéma : dense `size: 1024`, `distance: Cosine`, vecteur sparse nommé présent dans la configuration, statut `green`, optimiseur `ok` | dimension, distance ou configuration sparse divergente |
| G-R9 | Les onze index de payload de `qdrant/payload-indexes.json` sont présents, dont `tenant_id` en `is_tenant: true` | index manquant ou schéma différent |
| G-R10 | Métadonnées ACL présentes et typées sur un échantillon paginé complet : `tenant_id`, `visibility`, `owner_id`, `allowed_group_ids`, `allowed_user_ids`, `classification`, `tombstone`, `doc_version`, `acl_version`, `source_sha` | champ absent ou type inattendu |
| G-R11 | Empreinte logique recalculée par `audit_qdrant_index` et comparée à l'empreinte d'indexation ; les points **dense-only** (mapping lexical vide, légitime) sont comptés et déclarés, pas lissés | divergence d'empreinte, ou empreinte d'origine inconnue → verdict `UNKNOWN`, jamais PASS |
| G-R12 | Recherches de qualification : dense, sparse et hybride sur des requêtes témoins, filtre ACL appliqué, et **ACL falsifiée refusée** | résultat vide sur toutes les voies, ou fuite sous ACL falsifiée |

Deux verdicts seulement : `PASS` (les douze portes franchies et tracées) ou
`BLOCKED/FAIL` avec la porte nommée. Un verdict non prononçable est un échec.

**Restauration partielle.** Qdrant peut créer la collection puis échouer. La
réponse est la même que pour l'indexeur : **aucun rejeu aveugle**, aucune
suppression automatique. La collection fautive est conservée pour diagnostic en
lecture seule, et une éventuelle seconde tentative vise un **nouveau nom** de
collection. Le script doit distinguer et nommer : échec avant création, échec
pendant la restauration, restauration terminée mais cardinalité fausse.

## 3. Où exécuter, sans louer de GPU

Trois plans, à décider explicitement.

**Plan A — banc synthétique en CI x86_64 (gratuit, immédiat, recommandé en premier).**
Le workflow `qdrant-session-integration.yml` démarre déjà un Qdrant 1.19.0 réel
vérifié par empreinte sur `ubuntu-24.04`, c'est-à-dire **la même architecture que
le pod**. On y ajoute un banc `integration_g1_qdrant_restore.py` qui, sans aucun
double : crée une collection miniature dense 1024 + sparse avec les onze index de
payload, y écrit quelques points porteurs de métadonnées ACL, produit un
snapshot natif, le restaure dans une collection isolée, puis exerce les douze
portes — y compris les refus (collection existante, `priority` par défaut,
empreinte fausse, snapshot tronqué). Cela qualifie **l'outillage** et prouve les
refus sur un vrai serveur ; cela ne touche pas le snapshot réel, qui n'entre
jamais dans la CI d'un dépôt public.

**Plan B — restauration du snapshot réel sur cet hôte aarch64 (gratuit, à éprouver).**
Possible en principe : archive aarch64 déjà épinglée par empreinte, 141 Gio
libres, 111 Mo à transférer. Deux limites connues et à déclarer : `/proc/net/tcp`
est inaccessible ici, donc la preuve de liaison socket↔PID de
`g1_qdrant_session.py` n'est pas prononçable sur cet hôte (c'est la raison même
du banc CI séparé) ; et la portabilité x86_64 → aarch64 du snapshot est
inconnue. Si la restauration échoue sur une erreur de format, ce n'est **pas**
un défaut du snapshot : c'est le repli C qui s'applique.

**Plan C — pod CPU x86_64 loué quelques dizaines de minutes (coût marginal, fidèle).**
Même architecture que la création, donc portabilité hors de cause et
`/proc` complet. C'est le plan de référence si B échoue, et il ne consomme
**aucun GPU** : une instance CPU se facture à l'heure sans carte graphique. À
chiffrer avant de décider ; aucune location n'est engagée sans accord explicite.

Un quatrième plan — Docker `qdrant/qdrant:v1.19.0` sur le PC Windows du
propriétaire — est le moins coûteux de tous mais exige des manipulations
locales ; il reste une option si le transfert du fichier vers cet hôte pose
problème.

## 4. Tranche CPU : TDD RED puis GREEN

Périmètre du lot : un module `scripts/g1_qdrant_restore.py` (orchestration et
portes), un banc `scripts/integration_g1_qdrant_restore.py` (serveur réel, sans
double), `tests/test_g1_qdrant_restore.py` (logique des portes, avec clients
factices), une étape dédiée dans le workflow d'intégration Qdrant, et ce
document. Aucune modification de `rag_hermes/` n'est prévue ; si elle devient
nécessaire, elle fait l'objet d'un arbitrage séparé.

Tests RED à écrire **avant** l'implémentation, un défaut par test :

1. `test_refuse_empreinte_absente_ou_divergente` — aucune lecture du fichier par
   Qdrant tant que G-R1 n'est pas franchie ; un test prouve que zéro appel HTTP
   n'est émis en cas d'empreinte fausse.
2. `test_refuse_collection_ou_alias_existant` — les deux voies de détection, et
   le refus survient **avant** l'appel de restauration.
3. `test_refuse_priorite_par_defaut` — un appel sans `priority=snapshot` est
   refusé par le client, et la valeur est bien celle transmise au serveur.
4. `test_refuse_version_de_serveur_non_epinglee`.
5. `test_refuse_environnement_qdrant_herite` — variables `QDRANT__*` du parent
   injectées, exigence qu'elles n'atteignent pas l'enfant.
6. `test_compte_exact_divergent_fait_echouer` — 7 366, 7 368 et 0 points
   échouent tous les trois ; en particulier **0 point avec statut `ok`** doit
   échouer (le faux vert de la priorité par défaut).
7. `test_inventaire_incomplet_fait_echouer` — 460 documents, ou un document
   amputé d'un chunk, échouent ; le témoin est construit depuis le **producteur**
   (pagination réelle), jamais écrit à la main.
8. `test_pagination_suivie_jusqu_a_la_fin` — un `next_page_offset` non suivi est
   un défaut ; une page courte ne clôt pas l'inventaire.
9. `test_schema_divergent_fait_echouer` — dimension, distance, absence de
   configuration sparse.
10. `test_index_de_payload_manquant_fait_echouer`, y compris la perte du
    `is_tenant` de `tenant_id`.
11. `test_metadonnees_acl_manquantes_font_echouer`.
12. `test_points_dense_only_sont_comptes_et_declares` — un mapping lexical vide
    est **valide** : il ne doit ni faire échouer la porte, ni disparaître du
    rapport.
13. `test_empreinte_logique_inconnue_rend_unknown_pas_pass`.
14. `test_restauration_partielle_n_est_jamais_rejouee` — après un échec
    post-création, aucune suppression, aucun second appel sur le même nom.
15. `test_arret_de_session_reste_possible_sans_gpu_et_nomme_les_instances_incertaines`.

GREEN ensuite, avec pour chaque porte la preuve que le refus vient **du site
nommé** : muter le site et son voisin dans une copie hors-git et exiger que le
test tombe ; si le voisin suffit à refuser, écrire « atteste le comportement,
aucun site pincé » plutôt que de revendiquer un pinçage.

Puis : suite complète en mode normal **et** `-O` sur le SHA exact, corps de PR
relu octet pour octet, CI distante sur ce SHA, et **contre-revue adversariale
indépendante** dans un worktree séparé avant toute fusion. PR en brouillon ;
aucune fusion automatique.

## 5. Critères d'arrêt

- Arrêt **immédiat** si l'empreinte du snapshot n'est pas transmise en texte.
- Arrêt si deux tentatives de restauration échouent sur la même erreur de
  format : conclure à un problème de portabilité ou de fichier, basculer sur le
  plan C, ne pas multiplier les essais.
- Arrêt si une porte échoue : la nommer, conserver l'état, ne rien supprimer.
- Arrêt de la tranche dès que les douze portes sont franchies et tracées : la
  qualification de l'index n'autorise **aucune** campagne par elle-même.
