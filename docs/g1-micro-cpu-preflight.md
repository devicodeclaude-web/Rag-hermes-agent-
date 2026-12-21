# Prévol CPU du micro-diagnostic G1 — 21 décembre 2026

**Verdict : GO uniquement pour la vérification CPU et le transport factice ; NO-GO pour appeler un modèle, louer un GPU, ou conclure sur la qualité.** Le programme `scripts/run_g1_micro_diagnostic.py` est un noyau de test et un prévol local sans lanceur réseau. `python scripts/run_g1_micro_diagnostic.py` n'appelle aucun endpoint ; il imprime un prévol JSON avec `go_live=false` et `model_calls=0`.

## Reproduction

Depuis un worktree de `origin/main` à `a85f639df681259344bb9a8e1a8289663ec26af7` (plus ce changement) :

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. /root/work/venv/bin/python scripts/run_g1_micro_diagnostic.py
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:tests /root/work/venv/bin/python -m unittest -q test_g1_micro_diagnostic
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:tests /root/work/venv/bin/python -O -m unittest -q test_g1_micro_diagnostic
PYTHONDONTWRITEBYTECODE=1 TMPDIR=/root/.hermes/cache/scratch PYTHONPATH=. /root/work/venv/bin/python -m unittest discover -s tests -q
```

Le prévol constaté : huit IDs dans l'ordre `m-004-en`, `m-004-fr`, `m-007-en`, `m-007-fr`, `m-028-fr`, `m-064-en`, `m-077-en`, `m-130-fr` ; SHA-256 manifeste `68df1a8b766134182d6901d4ce949ebc8d4990829533ba2c59fb8f7cedc07f29`, dataset `4613e8b3b84fb7b24ad66cf01329f40d95934bec189fe7f6cddf1eb751c767d4`, corpus `af0631abbffaab14b180abc4531497665a6104d6685328d6abbe53a565c53866`. Ces trois empreintes concordent avec le reçu historique du 13 décembre, mais ce reçu n'atteste pas l'index **actuellement** servi. Son digest d'index historique `1bc022a3d07e7ce2273e087c8df79d8f41dab005174d6f7ada4c3e979d5d5849` et la révision de modèle **demandée** `a09a35458c702b33eeacc393d103063234e8bc28` sont affichés comme références, jamais comme attestations du serveur courant. Protocole local `51671e82c9055c657b684404eb64551ed4db21d4af110f2e50cb21cca8ebd8c3`, différent du protocole du reçu historique `02d363367f28af388a5327c9dc59ec6aa573580b38f289a83ad48af25f8aa781` : **pas de comparabilité présumée**. Aucune disponibilité d'index ou de checkpoint servi vérifiée.

Le noyau `run_micro` prend uniquement les huit cas, borne les appels à huit (sans retry, une question unique par appel), pose un délai réel process de 1 à 1 200 s et refuse les statuts terminaux incomplets, dupliqués ou hors vocabulaire. `InstrumentedGenerator` conserve en mémoire privée la réponse HTTP brute (jusqu'au plafond du générateur), le contenu pré-rejet, la durée de l'appel, `usage`/`finish_reason` si fournis, et les codes `HTTP`, `TIMEOUT`, `DECODE`, `CITATIONS` ou `UNKNOWN`. Il n'infère jamais `CONTEXT`, `OOM`, `ACL` d'un message d'erreur libre. `run_micro_to_private` refuse un chemin relatif/dans n'importe quel worktree Git, un parent non privé ou une cible déjà présente et crée le résultat complet en mode 0600 ; le retour public contient seulement comptes de statuts et nombre d'appels, sans question, sortie, citation ni message d'erreur. **Ces tests simulent le transport ; ils ne prouvent aucun comportement du modèle.**

## Raccordement au VRAI chemin audité (CPU, doubles uniquement)

`bind_audited_executor(**runtime)` rend l'exécuteur du noyau : il appelle
`scripts/run_g1_campaign.execute_g1_campaign` (donc
`run_bound_audited_g1_campaign_with_records` + `build_g1_report`), jamais un
`answer_fn` arbitraire. Le seam ne possède que deux choses — les huit cas
(re-filtrés par `select_cases` au moment de l'appel) et le générateur borné —
et refuse qu'un appelant lui passe `cases`, `generator` ou `answer_fn` : tout le
reste du runtime (client d'audit, client de requête, collection, source
canonique épinglée, étage hybride, reranker, attestations) reste au propriétaire
du runtime audité. Aucune garantie n'est ajoutée ni relâchée : audit d'ouverture
avant tous les cas, audit de clôture avant le rapport, snapshot de provenance,
barrière ACL canonique et `CaseExecutionError` réservé restent dans le chemin
existant.

Vérifié sur CPU avec clients Qdrant factices, reranker/tokenizer factices et
transport HTTP factice : huit statuts terminaux uniques et ordonnés, rapport
réel (`configuration=G1`, `status=intermediate_g1_rag_campaign`,
`quality_gate_passed=false`), huit rerank, un audit d'ouverture et un de
clôture. **Aucun Qdrant vivant, aucun GPU, aucun appel modèle sur cet hôte** :
la couture est prouvée sur doubles, pas sur un index réel.

## Journal privé durable et progressif

`PrivateJournal(path)` crée le journal en `O_CREAT|O_EXCL|O_NOFOLLOW` mode 0600
sous un parent privé vérifié par descripteur, hors de **tout** worktree Git,
puis `fsync` l'entrée de répertoire. Chaque enregistrement est écrit en
`O_APPEND` par un seul `os.write` puis `fsync` **avant** que l'appelant
continue : une interruption conserve tous les enregistrements déjà acquittés.
`run_micro(..., journal=...)` écrit un enregistrement par appel générateur
(case_id, index d'appel, durée, `failed`, code de transport, `http_status`,
`usage`, `finish_reason`, sortie brute) **dans le `finally` de l'appel**, donc
avant que le rejet strict des citations n'atteigne l'adaptateur audité ; le
marqueur `run_complete` n'est écrit qu'après validation des huit statuts.
`read_private_journal` rejoue un journal interrompu : la dernière ligne
partiellement écrite est signalée (`truncated_tail`) et jamais analysée, un
enregistrement dupliqué échoue fermé. `summarize_private_journal` ne rend que
des **comptes** (appels, échecs, codes, statuts HTTP) — jamais un ID de cas, une
question, une réponse, une citation ni un corps brut. Un journal qui ne peut pas
persister avorte le run plutôt que de produire un résultat non diagnosticable.

## Verrous non implémentés — NO-GO live

1. **Index et checkpoint réellement servis.** Le raccordement au chemin audité
   est testé sur doubles : rien ici n'établit qu'une collection Qdrant existe,
   que ses vecteurs concordent, ni quel checkpoint un endpoint sert. Le CLI
   `scripts/run_g1_micro_diagnostic.py` n'a toujours aucune option de lancement
   (`go_live=false`, `model_calls=0`) : il est impossible de le confondre avec
   un essai du modèle. Avant tout run payant : provisionnement dense+sparse,
   ingestion avec chunker/encodeur épinglés, digest canonique recalculé,
   audit paginé complet, arrêt automatique du pod et accord humain sur le coût.
2. **Corrélation avec le journal serveur.** Le journal privé corrèle par
   `case_id` côté client seulement ; aucun identifiant de requête côté serveur
   n'est encore apparié, et `fsync` ne protège pas d'un disque menteur.
3. **Preuves causales.** `CONTEXT`, `OOM` et `ACL` resteraient des hypothèses :
   seuls `HTTP`, `TIMEOUT`, `DECODE`, `CITATIONS` sont des constats directs, et
   `UNKNOWN` est le seul verdict causal honnête à défaut.
4. **Pas de reçu G1 v2 ni de métrique de qualité** depuis ce prévol : protocole
   DRAFT, huit cas choisis sur des résultats historiques (exploratoires, pas
   holdout), rapport privé non comparable à une campagne de 154 cas.
5. **`acl_error` reste impossible sur ce chemin** (par conception : une
   divergence ACL/provenance avorte toute la campagne). Une fuite ne se lirait
   que via `security_gate_passed`/`leaked_chunk_ids`, jamais via un compteur
   d'erreurs par cas.
