# ADR — Hermes RAG Core partagé (proposition)

Statut : proposé, 22 décembre 2026. Base de lecture : `a85f639df681259344bb9a8e1a8289663ec26af7`. Ce texte n'active aucun profil produit, ne change pas V1 et ne gèle aucun protocole d'évaluation. Décision de raccordement et de seuils réservée au propriétaire.

## Contexte vérifiable

La campagne G1 possède un runtime audité lié à la collection, au corpus canonique épinglé, à la récupération hybride et au reranking (`rag_hermes/g1_audited_candidates.py`, `g1_hybrid_candidates.py`, `g1_reranking.py`). Le service V1 construit par `rag_hermes/app_factory.py:59-221` n'injecte pas de reranker, prend `top_k=1` par défaut, un seuil persistant `_MINIMUM_SCORE=0.2` et les citations permissives par défaut. Le rendu cité partagé est `rag_hermes/answering.py:64-166` ; partager ce module n'établit PAS à lui seul l'équivalence des deux chemins.

Le reçu G1 du 13 décembre 2026 (`data/results/g1_human_154_execution_receipt.json`) est historique, sur une autre révision ; il ne valide ni une migration produit ni la qualité G1. Le protocole `docs/evaluation-protocol-v2.md` est BROUILLON. Le benchmark verrouillé et son corpus sont séparés des composants de service.

## Décision proposée

Un seul noyau de composants critiques, avec deux adaptateurs d'entrée et des responsabilités distinctes :

- `ProductAdapter` : authentification et contexte par requête, import/recherche/HTTP, profil servi explicite ; ne reçoit aucun gold, aucun scoreur et aucun dataset d'évaluation.
- `BenchmarkAdapter` : charge des cas et contextes d'évaluation, exécute exactement le noyau configuré sous audit indépendant et transmet les traces APRÈS exécution au scoreur ; il ne peut fournir au noyau ni `relevance_spans`, ni `should_abstain`, ni réponse de référence, ni classement gold, ni seuil décidé à partir du cas en cours.
- `RagCore` (nom conceptuel, pas nouvelle implémentation aujourd'hui) : récupération dense+sparse/RRF, vérification ACL et provenance contre autorité canonique indépendante de Qdrant, reranking/tokenizer et budget, sélection bornée, politique d'abstention versionnée et calibrée séparément, générateur interchangeable, validation stricte et résolution des citations dans la seule fenêtre autorisée. Les contrôles ACL et provenance se répètent aux frontières critiques avant modèle et avant publication. Une fenêtre vide, une divergence de provenance et une panne de génération gardent des statuts distincts.
- `Audit/Evaluation` : prévol, vérification d'index, scoreur, agrégats, reçus et revue humaine vivent HORS du noyau ; l'audit d'ouverture/clôture ne prouve ni le gel des écritures ni l'identité des vecteurs ou du checkpoint servi.
- `Quiet Intelligence` : client distinct de l'API authentifiée, sans accès Qdrant ni secrets fournisseur ; son mock et ses sources fictives ne sont pas un profil RAG.

La migration doit d'abord extraire des contrats et tests de conformité autour des composants existants, pas créer un second moteur ou rebaptiser la V1. Pour chacun de retrieval, ACL/provenance, reranking/budget et citations : même code appelé, mêmes fixtures de frontière et tests adversariaux ; comparer les traces du benchmark et du produit sur le même index/configuration pour une question identique, hors scoreur. Les différences nécessaires (audit, politique d'abstention, transport) sont déclarées et testées. La V1 historique reste inchangée sans validation spécifique. Aucun relâchement ACL, aucune correction de score par document gold, aucun fallback silencieux à un backend moins sûr.

## Identité reproductible envisagée

Un futur manifeste `rag_profile_schema_version`, version explicite de profil et empreinte canonique calculée sur la configuration résolue (clés triées, octets encodés, règles de null explicites). Il référencera : SHA du code ; modèles et révisions réellement servis (générateur, embedding, reranker), quantification ; chunker/tokenizer et paramètres ; recherche hybride (limites, poids, RRF) ; collection/index et empreintes des payloads ET contrôle des vecteurs ; source canonique et corpus ; prompt/décodage et leurs empreintes ; version des politiques ACL/citations/abstention et calibration ; versions des dépendances ; matériel pertinent. Identités demandées et identités constatées sont deux champs distincts. Aucune clé API, texte privé ou réponse brute dans le manifeste public. Une empreinte auto-calculée ne constitue pas une attestation indépendante de provenance. Si un composant requis n'est pas attesté, le profil strict refuse de démarrer plutôt que de retomber sur lexical, top-1, extractif ou citations permissives.

Cette identité est une proposition de contrat, NON un nouveau manifeste actif. Une décision ultérieure fixera format, compatibilité, migration et qui signe/atteste chaque valeur. Ne pas modifier les manifests et locks historiques en place.

## Non-régression et critères de migration

- Sécurité : aucune fuite ACL, divergence de propriétaire/provenance, citation hors fenêtre ou texte non autorisé ; pannes et cas non exécutés empêchent toute porte verte vacante. Exercer des tests adversariaux, `python -O`, serveur Qdrant réel lorsque la frontière réseau le demande, et contre-revue du SHA exact.
- Retrieval : rappel document ET span à même k/index/corpus, avant/après reranking ; les erreurs backend gardent leur dénominateur, les métriques de retrieval-only sont explicitement NON des reçus de qualité générative.
- Réponses : justesse/abstention et support factuel par revue humaine indépendante ; citation syntaxique distincte de support. Séparer jeux de développement, calibration, validation et sécurité sans recycler un holdout testé lors des réglages.
- Exploitation : p50/p95 latence, tokens entrée/sortie, appels/tentatives/retries, mémoire CPU/GPU, coût avec prix et durée observés ; ne pas inventer de métrique si le fournisseur ne la renvoie pas. Comparer à matériel et quantification identiques, avec bornes et seuils approuvés AVANT la validation.
- Produit : tests de contrat configuration → service → HTTP, identité principale et reset UI, sources documentaire/web/générale distinctes, CI frontend et audit humain d'accessibilité. Aucun raccordement sans accord.

Une phase CPU de tests de contrat ne valide ni le coût GPU ni la qualité du modèle. La campagne réduite G1 est exploratoire ; la campagne complète exige autorisation distincte, protocole gelé et preuve d'index/checkpoint. Le passage à 21 milliards de paramètres est différé ; le noyau accepte à terme des générateurs/profils alternatifs sans changer les protections.

## Alternatives rejetées / risques

Deux pipelines indépendants : dérive des ACL, de la provenance et des citations. Fusion du scoreur dans `RagCore` : fuite des golds et contamination du benchmark. Activation automatique de G1 dans V1 : changement silencieux des défauts et de la sémantique du score 0,2. Risques restants : égalité de modules ≠ égalité de chemins exécutés ; audit d'index à deux instants ≠ gel d'écriture ; contrat Qdrant réel et calibration du seuil non démontrés ; propriété mémoire non persistante. Issue #71 reste ouverte.
