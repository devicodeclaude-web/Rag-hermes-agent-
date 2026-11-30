# Issue #71 — outil de migration de réingestion (hors-ligne, opt-in)

Cette tranche câble `OriginalIngestionCoordinator` à un **driver de migration** hors-ligne, sans le relier au service ni à un endpoint HTTP. Elle complète la voie « génération neuve » : après avoir provisionné une collection physique absente (voir la tranche de provisionnement), on réingère les **documents originaux de confiance** dans cette génération, document par document.

## Ce que fait `rag_hermes.reingest_migration.migrate_documents`

Pilote le coordinateur sur un lot de `Document` fournis par l'opérateur :

1. Valide le **lot entier avant toute écriture** : type exact `Document`, aucun doublon `(tenant_id, document_id)`. Un lot invalide ne laisse aucune génération à moitié migrée.
2. Pour chaque document : refuse un **re-import silencieux** d'un document déjà actif dans le registre canonique (sinon une ré-exécution ajouterait une ligne dupliquée), puis découpe avec le chunker épinglé et appelle `coordinator.ingest`.
3. **Échec fermé** : un `OriginalIngestionUncertain` sur un document (état Qdrant ambigu) **arrête immédiatement** le lot, sans retry, et laisse les documents suivants intacts pour réconciliation manuelle.

Toute la sécurité canonique/documentaire/Qdrant (prévol de génération, bail canonique → bail documentaire, intention `pending_ingestion`, confirmation après upsert `completed` + relecture payload/vecteur + scan terminal) vit dans le coordinateur, le registre et le dépôt appelés — déjà testés. Le driver n'ajoute que l'orchestration.

## Limites (par conception)

- Le driver **n'établit ni** l'authenticité des documents de confiance **ni** la garde indépendante du reçu de génération : la source documentaire doit être indépendante de l'index (jamais reconstruite depuis les payloads Qdrant), et le couple reçu/SHA-256 doit provenir d'une custody opérateur hors de cet hôte. Ce sont des obligations opérateur.
- La vérification de « document déjà actif » est **consultative** sur un hôte coopératif mono-processus : le coordinateur tient les baux canonique+documentaire pendant l'écriture elle-même, mais le pré-contrôle du driver n'est pas une garantie de concurrence.
- **Aucun** raccordement au service, endpoint HTTP, alias, échange de collection ni activation de bascule. L'entrée CLI (lecture d'un fichier de documents de confiance privé, reçu depuis un fichier privé, SHA/clé admin depuis l'environnement, embedder réel) et la réconciliation G0/G1 restent des tranches suivantes.

## Tests

- `tests/test_reingest_migration.py` : 8 tests CPU contre le **vrai coordinateur** (client Qdrant factice, comme la suite de confirmation) — refus d'objet non-coordinateur, lot vide, entrée non-`Document`, doublon, document déjà actif (sans réécriture), deux documents neufs réingérés et actifs, arrêt sur `OriginalIngestionUncertain` épargnant les documents suivants, reçu non concordant refusé avant écriture.
- 1 test d'intégration Qdrant réel (skipUnless `QDRANT_INTEGRATION_URL`) : provisionne une génération neuve, réingère deux documents, vérifie leur activation dans un registre relu à froid et la présence des points dans Qdrant, puis refuse une seconde exécution (re-import dupliqué).
- Vérifié sur Qdrant **1.19.0** local et par la suite CPU complète. Le `embed` du test d'intégration renvoie un vecteur trivial : il prouve l'orchestration et les écritures/relectures Qdrant, **pas** la qualité d'embedding ni le checkpoint GPU.
