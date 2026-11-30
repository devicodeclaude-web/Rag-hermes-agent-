# Issue #71 — runbook « génération neuve » (bout en bout, opt-in)

Procédure opérateur pour sortir du demi-échec d'ingestion **sans réparer le legacy** : on crée une génération Qdrant neuve, on y réingère les documents originaux de confiance, on réconcilie, puis on décide la bascule **à la main**. Chaque étape est opt-in, fail-closed, et n'active rien d'elle-même.

Principe cadre : une ancienne collection/ingestion sans preuve contemporaine d'upsert ni reçu de génération approuvé (conservé hors de cet hôte) n'est **pas** réparable automatiquement. On ne bénit jamais l'index existant ; on reconstruit proprement à côté.

Préalables (obligations opérateur, non établies par le code) :
- Documents originaux **de confiance**, dans une source indépendante de l'index (jamais reconstruits depuis les payloads Qdrant).
- Un endroit de **custody indépendant** de cet hôte, du registre et de Qdrant, pour archiver le reçu de génération et approuver son SHA-256.
- Un credential admin Qdrant (écriture) et un credential **lecture seule** distinct pour l'audit.

## 1. Provisionner une génération physique absente

    RAG_QDRANT_ADMIN_API_KEY=<clé-admin> \
    PYTHONPATH=. python scripts/provision_new_generation.py \
      --url <https://qdrant | http://127.0.0.1:6333> \
      --collection <hermes_chunks_v2> --vector-size <1024> \
      --index-spec qdrant/payload-indexes.json \
      --candidate-output /chemin/prive/hors-repo/generation.json

Crée la collection (refuse une collection préexistante) et écrit un **candidat de reçu** (fichier `0600`, hors dépôt, répertoire privé). La sortie `candidate_only_not_approved` + `candidate_sha256` n'est **pas** une approbation.

Puis, hors de cet hôte : copier les **octets exacts** du fichier et leur SHA-256 dans la custody indépendante, enregistrer séparément la décision d'approbation et la date. Sans ce transfert+approbation, ne pas réingérer. Ne jamais publier ces octets sur un dépôt public.

## 2. Réingérer les documents de confiance (driver ou CLI)

CLI :

    RAG_QDRANT_ADMIN_API_KEY=<clé-admin> \
    RAG_QDRANT_OPERATOR_RECEIPT_SHA256=<sha256-approuvé> \
    PYTHONPATH=. python scripts/migrate_reingest.py \
      --url <…> --collection <hermes_chunks_v2> \
      --generation-uuid <uuid-de-la-génération> \
      --documents /chemin/prive/documents.jsonl \
      --receipt-file /chemin/prive/hors-repo/generation.json \
      --lock-dir /chemin/verrous --store-dir /chemin/registre-canonique \
      --tokenizer-lock <lock.json> --tokenizer-file <tokenizer.json>

Secrets depuis l'environnement, jamais argv. Valide le lot entier avant toute écriture (type `Document` exact, pas de doublon `document_id`, refus d'un document déjà actif). Par document : intention `pending_ingestion` → upsert `completed` → relecture payload/vecteur → scan terminal → confirmation. Un `OriginalIngestionUncertain` **arrête** le lot sans retry (état Qdrant ambigu à réconcilier à la main). `embed` réel = hôte GPU.

(Programmatique : `rag_hermes.reingest_migration.migrate_documents(coordinator, documents, …)`.)

## 3. Réconcilier l'index neuf (lecture seule, aucune bascule)

Calculer d'abord le SHA-256 de l'ancre du registre canonique et l'approuver hors bande (c'est la copie vérifiée).

    RAG_CANONICAL_ANCHOR_SHA256=<sha256-ancre-approuvé> \
    RAG_QDRANT_AUDIT_API_KEY=<clé-lecture-seule> \
    PYTHONPATH=. python scripts/reconcile_generation.py \
      --url <…> --collection <hermes_chunks_v2> \
      --store-dir /chemin/registre-canonique \
      --tokenizer-lock <lock.json> --tokenizer-file <tokenizer.json>

Compare **tous** les IDs/payloads/ACL de la copie canonique aux pages Qdrant non filtrées (porte fail-closed) et énumère les divergences (formes d'ID + noms de champs seulement, jamais de valeurs). Codes : **0** concordant · **3** divergences à réparer (rapport) · **2** erreur/état ambigu. Un rapport concordant atteste les IDs/payloads observés au scan, **pas** les vecteurs, l'immutabilité, l'identité réseau du serveur ni les requêtes ultérieures.

## 4. Bascule — décision MANUELLE de l'opérateur (aucun code)

Aucun outil de ce dépôt ne bascule : pas d'alias, d'échange de collection, de remplacement du magasin source, de restauration `inactive→active` ni d'endpoint. Après un rapport **concordant** (étape 3, code 0) et une relecture humaine des cas multi-tenant/provenance, l'opérateur, hors de cet outillage :

1. garde l'ancienne collection et l'ancien registre **isolés en lecture seule** (sauvegardés) jusqu'à la décision ;
2. pointe la collection configurée du service vers la nouvelle génération (changement de configuration opérateur), en s'assurant que les lecteurs à snapshot figé revalident l'ACL canonique vivante ;
3. ne considère l'ancienne génération supprimable qu'après une période de confiance et une sauvegarde conservée.

Le protocole G0/G1 et ses reçus GPU sont une porte **distincte** : la concordance d'index n'est pas une validation de qualité de récupération.

## Limites rappelées

Périmètre mono-hôte, écrivains coopérants, gel administratif du cycle de vie pendant la réparation. Un autre hôte, un accès Qdrant direct ou un admin `manage` contourne les baux. Le candidat de reçu et sa vérification SHA-256 n'établissent pas sa garde indépendante. Aucune de ces étapes ne répare un ancien document.
