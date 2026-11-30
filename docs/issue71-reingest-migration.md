# Issue #71 — outil de migration de réingestion (hors-ligne, opt-in)

Cette tranche câble `OriginalIngestionCoordinator` à un **driver de migration** hors-ligne, sans le relier au service ni à un endpoint HTTP. Elle complète la voie « génération neuve » : après avoir provisionné une collection physique absente (voir la tranche de provisionnement), on réingère les **documents originaux de confiance** dans cette génération, document par document.

## Ce que fait `rag_hermes.reingest_migration.migrate_documents`

Pilote le coordinateur sur un lot de `Document` fournis par l'opérateur :

1. **Phase 1 — validation du lot entier avant toute écriture** : type exact `Document`, aucun doublon `document_id`, et refus d'un **re-import silencieux** d'un document déjà **actif** dans le registre canonique (sinon une ré-exécution ajouterait une ligne dupliquée). L'autorité canonique indexe par `document_id` seul : deux tenants partageant un `document_id` sont donc un doublon. Si un seul document du lot échoue ces contrôles, **aucune** écriture n'a lieu (tout-ou-rien pour ces conditions pré-vérifiables).
2. **Phase 2 — par document** : découpe avec le chunker épinglé et appelle `coordinator.ingest`.
3. **Échec fermé** : un `OriginalIngestionUncertain` sur un document (état Qdrant ambigu) **arrête immédiatement** le lot, sans retry, et laisse les documents suivants intacts pour réconciliation manuelle. Un échec en Phase 2 est **par document** (chaque document est sa propre ligne canonique atomique) : les documents déjà confirmés avant lui restent actifs.

Toute la sécurité canonique/documentaire/Qdrant (prévol de génération, bail canonique → bail documentaire, intention `pending_ingestion`, confirmation après upsert `completed` + relecture payload/vecteur + scan terminal) vit dans le coordinateur, le registre et le dépôt appelés — déjà testés. Le driver n'ajoute que l'orchestration.

## Limites (par conception)

- Le driver **n'établit ni** l'authenticité des documents de confiance **ni** la garde indépendante du reçu de génération : la source documentaire doit être indépendante de l'index (jamais reconstruite depuis les payloads Qdrant), et le couple reçu/SHA-256 doit provenir d'une custody opérateur hors de cet hôte. Ce sont des obligations opérateur.
- Le contrôle « document déjà actif » est **consultatif** sur un hôte coopératif mono-processus (la vraie exclusion vient des baux tenus par le coordinateur pendant l'écriture) **et ne couvre que l'état `active`** : une ligne laissée `pending_ingestion` par un run précédent arrêté sur `OriginalIngestionUncertain` est lue comme absente ici. Re-passer un tel document crée une **nouvelle** ligne (jamais de confirmation rétroactive) dont le coordinateur, sous verrou, gère réellement l'état pending ; un re-run naïf du lot complet reste de toute façon bloqué sur les documents redevenus actifs. La réconciliation d'un état incertain reste une décision opérateur.
- **Aucun** raccordement au service, endpoint HTTP, alias, échange de collection ni activation de bascule. L'entrée CLI (lecture d'un fichier de documents de confiance privé, reçu depuis un fichier privé, SHA/clé admin depuis l'environnement, embedder réel) et la réconciliation G0/G1 restent des tranches suivantes.

## Tests

- `tests/test_reingest_migration.py` : 8 tests CPU contre le **vrai coordinateur** (client Qdrant factice, comme la suite de confirmation) — refus d'objet non-coordinateur, lot vide, entrée non-`Document`, doublon, document déjà actif (sans réécriture), deux documents neufs réingérés et actifs, arrêt sur `OriginalIngestionUncertain` épargnant les documents suivants, reçu non concordant refusé avant écriture.
- 1 test d'intégration Qdrant réel (skipUnless `QDRANT_INTEGRATION_URL`) : provisionne une génération neuve, réingère deux documents, vérifie leur activation dans un registre relu à froid et la présence des points dans Qdrant, puis refuse une seconde exécution (re-import dupliqué).
- Vérifié sur Qdrant **1.19.0** local et par la suite CPU complète. Le `embed` du test d'intégration renvoie un vecteur trivial : il prouve l'orchestration et les écritures/relectures Qdrant, **pas** la qualité d'embedding ni le checkpoint GPU.
