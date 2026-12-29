# Protocole de la session GPU G1 n°2 — réutiliser l'index, mesurer le RAG

La session n°1 a prouvé l'infrastructure. La session n°2 doit produire les
**premières mesures** du RAG : récupération, reranking réel, génération citée.
Elle ne réindexe pas : réencoder 7 367 chunks avec BGE-M3 coûterait du temps GPU
pour reproduire un résultat déjà sauvegardé.

**Aucune campagne G1 complète n'est autorisée par ce document.** Le micro-diagnostic
de dix cas est le plafond ; la campagne sur 154 cas exige un accord distinct.

## 1. Prérequis bloquants — aucune location avant qu'ils soient tous verts

1. Le snapshot est qualifié selon `docs/g1-snapshot-restore-protocol.md`, verdict
   PASS tracé, empreinte connue **en texte**.
2. La tranche CPU de restauration est fusionnée (ou au moins approuvée au SHA
   exact), donc le script de restauration est versionné et testé, pas improvisé
   sur le pod.
3. Les prévols CPU vLLM (#179) et reranker (#180) sont verts en CI **sur leur
   SHA exact**, blocage de scan de secrets résolu. Lancer un serveur vLLM sans
   ces prévols, c'est relouer du GPU pour découvrir une erreur de manifeste.
4. Une décision écrite existe sur `--max-model-len` : le manifeste G1 ne la fixe
   pas, et le prévol refuse d'en inventer une.
5. Le micro-diagnostic de dix cas rend `go_live=false, model_calls=0` en local.
6. Le transfert du snapshot **vers** le pod est prévu et chiffré en temps (111 Mo),
   avec son empreinte revérifiée **sur le pod** avant restauration.

## 2. Phases, dans l'ordre, une commande par échange

| # | Phase | Attendu | Durée indicative |
| --- | --- | --- | --- |
| 1 | Prévol matériel : A40, 1 GPU, VRAM ≥ 40 Gio comparés au manifeste | refus hors cible | 1 min |
| 2 | Clone propre, SHA relu, venv Python 3.12, dépendances du verrou | empreintes identiques au code attendu | 10–15 min |
| 3 | Qdrant 1.19.0 x86_64 vérifié par empreinte, session isolée | identité PID/socket prouvée | 5 min |
| 4 | Transfert du snapshot + revérification `sha256sum` **sur le pod** | empreinte identique | 5–10 min |
| 5 | Restauration dans une collection isolée, `priority=snapshot` | douze portes de §2 du protocole de restauration | 10 min |
| 6 | Qualification en lecture seule : compte 7 367, 461 documents, schéma, ACL, empreinte logique | verdict PASS ou BLOCKED nommé | 10 min |
| 7 | Mesure des tokens spéciaux et du budget : paires question/passage encodées par le tokenizer épinglé, réserve de 32 tokens spéciaux vérifiée, refus d'une paire hors budget **avant** tout scoring | aucun appel modèle sur paire hors budget | 15 min |
| 8 | Reranker réel `bge-reranker-v2-m3` fp16 : rescoring de candidats canoniques, VRAM mesurée, politique de troncature `reject` éprouvée | réordonne sans jamais autoriser | 20–30 min |
| 9 | Récupération dense, sparse et hybride (RRF pondéré, k=60, 40+40 candidats, dédup `chunk_id`) sur requêtes témoins, avec et sans filtre ACL, plus une ACL falsifiée | les trois voies rendent des résultats ; la voie sparse n'est pas silencieusement vide ; l'ACL falsifiée est refusée | 20 min |
| 10 | Serveur vLLM Qwen2.5-7B-Instruct, révision `a09a35458c702b33eeacc393d103063234e8bc28`, loopback, `--gpu-memory-utilization` décidé explicitement ; `/v1/models` relu, octets du checkpoint vérifiés séparément | identité servie prouvée, pas seulement l'alias | 20–40 min (téléchargement des poids inclus) |
| 11 | Micro-diagnostic G1 de **dix** cas via le chemin audité, reçu v2 transféré par fichier et validé par `load_consumable_receipt_v2` | reçu rechargeable, cardinalités cohérentes | 20–30 min |
| 12 | Clôture : audit de fermeture, arrêt de toutes les instances nommées, snapshot éventuel, suppression du pod | aucune instance au statut incertain | 10 min |

Total hors imprévus : **2 h 30 à 3 h 30**. Les phases 1 à 6 sont sans modèle :
une panne à ce stade coûte peu et ne justifie jamais de « continuer pour ne pas
perdre la location ».

## 3. Mesures exigées, et ce qu'elles ne prouvent pas

- **VRAM** : relever le pic *pendant* chaque charge (reranker, puis vLLM), pas
  seulement l'état après libération. Un chiffre lu sous `report.hardware.*`
  décrit la **machine**, jamais la charge. La coexistence reranker + générateur
  sur 45 Gio doit être mesurée, pas supposée.
- **Tokens spéciaux** : mesurer la réserve réellement consommée par le gabarit
  de chat, par paire, avec le tokenizer épinglé — une réserve de 32 annoncée
  n'est pas une réserve de 32 observée.
- **Reranking** : un changement d'ordre n'est pas une amélioration de qualité ;
  consigner les deux ordres, sans conclure.
- **Génération** : dix réponses ne sont pas un résultat de qualité. Aucun chiffre
  de la session n°2 ne doit être présenté comme une mesure de performance du RAG
  tant que la revue humaine aveugle n'a pas eu lieu.
- Toute sortie brute éventuelle va dans un répertoire privé `0700`, fichiers
  `0600`, hors dépôt, jamais dans stdout ni dans une capture.

## 4. Budget et garde-fous de dépense

- Relever le **tarif horaire affiché** de l'A40 au moment de la location et le
  consigner avant de démarrer ; ne pas se fier à un tarif mémorisé.
- Plafond de session : **4 heures**, arrêt impératif au-delà même si les phases
  restantes sont « presque finies ».
- Le disque du pod sature vite : `_new_model_run_root` crée un dossier modèle
  neuf (~3,5 Go) **à chaque** exécution d'indexeur ou de sondage. Nettoyer entre
  les exécutions ; prévoir que BGE-M3, le reranker et Qwen-7B coexistent.
- Aucune dépense GPU n'est engagée automatiquement par ce document : chaque
  location exige un accord explicite du propriétaire, et la suppression du pod
  est vérifiée en fin de session.

## 5. Critères d'arrêt

- La restauration échoue ou une porte de qualification tombe → arrêt avant tout
  chargement de modèle. Le pod est conservé en lecture seule pour diagnostic, ou
  supprimé si le diagnostic est possible hors ligne.
- La récupération sparse rend systématiquement du vide → arrêt avant le
  générateur : c'est un défaut de représentation, pas un défaut de génération.
- L'identité du checkpoint servi n'est pas prouvée → pas de micro-diagnostic.
- Un reçu v2 ne se recharge pas → le résultat est nul et non avenu ; ne pas le
  committer, ne pas le citer.
- Plafond horaire atteint → clôture propre, quelles que soient les phases
  restantes.
