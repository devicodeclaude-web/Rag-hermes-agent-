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

## Verrous non implémentés — NO-GO live

1. Brancher le noyau sur `execute_g1_campaign`/le runtime audité réel avec audit Qdrant avant/après, attestations de code et de fichiers, contrôle de l'index effectivement présent, sans régression de la barrière ACL. Le CLI actuel ne possède volontairement aucune option de lancement : il est impossible de le confondre avec un essai du modèle.
2. Journal privé **incrémental et durable avant chaque rejet** : la version CPU n'écrit qu'un résultat complet après le retour de l'exécuteur. En cas d'arrêt, elle n'a pas de trace persistée et ne doit pas servir à un essai payant. Relier chaque réponse HTTP à l'ID du cas et au journal serveur corrélé ; vérifier l'absence de fuite dans les exceptions et tracebacks.
3. Vérifier indépendamment le checkpoint réellement servi et l'index courant ; recueillir des preuves explicites pour `CONTEXT`, `OOM` ou `ACL` avant d'émettre ces codes. À défaut, `UNKNOWN` est le seul verdict causal honnête. Contrôler budget de pod incluant démarrage et arrêt automatique, Qdrant en lecture seule, autorisation humaine du coût.
4. Ne pas publier de reçu G1 v2 ni métrique de qualité depuis ce prévol ; le protocole est DRAFT et les huit cas sont sélectionnés sur les résultats historiques (exploratoires, pas holdout). Le rapport privé complet n'est pas comparable au rapport de campagne 154 cas.
