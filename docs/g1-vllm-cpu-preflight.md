# G1 / vLLM — tranche CPU bornée (aucun serveur lancé)

Exécuter depuis le clone **uniquement après décision explicite de la fraction**.
Remplacer `FRACTION_DECIDEE_A_REMPLACER` par cette valeur (le texte ci-dessous
n'est pas directement exécutable tant qu'elle n'est pas décidée) :

```bash
PYTHONPATH=. /root/work/venv/bin/python -m scripts.g1_vllm_preflight --gpu-memory-utilization FRACTION_DECIDEE_A_REMPLACER
```

**Aucune fraction VRAM n'est approuvée pour G1 à ce jour.** Le prévol exige donc que l'opérateur en fournisse une explicitement ; il n'en propose, n'en défaut et n'en recommande aucune, et le plan émis porte `gpu_memory_utilization_approved: false`. Deux valeurs existent par ailleurs et **ne valent pas pour G1** :

- `0.85` est appliqué à trois endroits, qui ne franchissent PAS les mêmes frontières :
  - `inference/vllm/launch.sh:10` sert `Qwen2.5-**14B**-Instruct` (ligne 4) avec `--max-model-len 8192` et `--max-num-seqs 4` → frontière de **modèle**.
  - `manifests/models/qwen2.5-14b-bf16-vllm-rtx6000ada.json:18` porte `0.85` dans `runtime.arguments`, et déclare en plus `hardware.gpu_model = "NVIDIA RTX 6000 Ada Generation"` (`:21`) → frontières de **matériel ET de modèle**.
  - `scripts/runpod_g0.sh:74` n'en franchit **ni l'une ni l'autre** : il lit `repo_id` et `revision` dans le manifeste G0 (`:37-38`), lequel épingle `Qwen/Qwen2.5-7B-Instruct` @ `a09a35458c702b33eeacc393d103063234e8bc28` — **octet pour octet le modèle et la révision de G1** — servi par vLLM sur un pod que l'en-tête (`:3`) qualifie d'« A40 recommande ». Les vraies frontières sont ailleurs : G0 fixe `--max-model-len 8192` (`:73`) alors que ce prévol n'en fixe aucune (empreinte de cache KV différente), le manifeste G0 **ne porte AUCUNE section `hardware`** — ses clés sont `job_id`, `classification`, `note`, `generator`, `corpus`, `protocol` — donc l'A40 n'y est **qu'un commentaire de script, jamais mesuré ni même déclaré**, et G0 est *closed-book* : aucun BGE-M3 ni reranker chargés sur la carte, contrairement à G1 (`scripts/run_g1_campaign.py:342,358`, `device="cuda"`).
- `0.70` n'est pas appliqué par `main` : `scripts/runpod_g1.sh:17-18`
  le nomme seulement comme hypothèse non appliquée ni mesurée et ne lance
  aucun serveur vLLM. Le reçu historique BGE-M3 décrit une carte A40, mais
  `report.hardware.vram_gib = 44.423828125` est sa **capacité**, pas la
  consommation de l'embedder. Les pics alloués des phases séparées ne fixent
  aucune fraction vLLM ; il faut mesurer la coexistence sur GPU plus tard.

Cette commande **imprime un plan non exécuté**. Le manifeste `manifests/gpu/g1-human-154.json` exige une NVIDIA A40 unique avec au moins 40 GiB ; le plan demande à vLLM une fraction de mémoire GPU mais n'observe ni la carte ni la fraction effectivement appliquée. Les champs `checkpoint_verified` et `gpu_budget_applied_verified` restent donc `false`. Ne pas déduire une quantité de VRAM utilisable de la seule multiplication du minimum documentaire par la fraction demandée.

Le modèle G1 est `Qwen/Qwen2.5-7B-Instruct` à la révision du manifeste, alias `qwen2.5-7b-instruct`. `inference/vllm/launch.sh`, le manifeste 14B et son verrou de fichiers portent au contraire sur **Qwen2.5-14B / RTX 6000 Ada** : ils ne constituent ni un lancement ni un verrou du générateur G1. `scripts/runpod_g0.sh` est un précédent G0, pas un runner G1 réutilisable tel quel. Le verrou `requirements-gpu.lock.txt` concerne le retrieval et ne fournit pas vLLM. Le plan ne vérifie aucun fichier de poids 7B ni l'identité réelle du checkpoint chargé. La valeur de `--max-model-len` n'est pas fixée par le manifeste G1 ; ce prévol n'en invente pas une. **Le jeu de clés de `generator` et de `hardware` est contrôlé à l'identique, pas en sous-ensemble : TOUTE clé ajoutée ou retirée fait refuser le manifeste**, et le message nomme les clés fautives. Une nouvelle option de lancement exige une extension d'argv ; une nouvelle valeur documentaire ne l'exige pas nécessairement. Ce contrôle strict est une asymétrie assumée avec `scripts/run_g1_campaign.py:144`, qui lit le même artefact toléramment. `scripts/run_g1_micro_diagnostic.py` épingle aussi le SHA-256 du manifeste octet pour octet (`:48`, contrôlé en `:101-102`) : toute modification du manifeste exigerait un nouvel arbitrage de sa baseline et de ses preuves. **Déclarer `checkpoint_sha256` ou une valeur de VRAM mesurée ne vérifierait rien à lui seul** : vérifier séparément les octets du checkpoint réellement chargé et mesurer la mémoire réellement appliquée sur le pod. Les indicateurs restent `false` ici. Le plan ajoute `--tokenizer-revision` à la même révision que le modèle ; il ne valide pas les octets du tokenizer. Avant lancement, décider et figer les dépendances, les fichiers de modèle, le contexte et l'empreinte du checkpoint.

Le plan limite l'adresse d'écoute proposée à `127.0.0.1:8000` et copie les limites du **client actuel** (`temperature=0`, `max_tokens=512`, timeout de transport 60 s). Il ne prouve aucune écoute, réponse HTTP, limite serveur, ni capture d'erreur. Le worker G1 compare déjà `RAG_GENERATOR_MODEL` à l'alias déclaré et conserve `served_checkpoint_verified=false` ; cela n'atteste pas le checkpoint. Aucun appel de génération, Qdrant ou campagne n'est effectué ici.

## Tranche suivante, à faire en RED → GREEN sur CPU avant pod

1. Départ uniquement après contrôle matériel et empreintes des fichiers locaux épinglés ; refus avant tout téléchargement si les prérequis divergent. Démarrer par liste d'arguments (sans shell) sur loopback ; port occupé et échec précoce doivent refuser. Lire `/v1/models` avec timeout borné, sans proxy/redirection et sans secret dans l'URL ; comparer l'ID exact, puis vérifier **séparément** les octets du checkpoint. Une égalité d'alias ne suffit jamais.
2. Tester que la ligne de commande réellement transmise porte la fraction VRAM explicitement approuvée ; rapprocher sur le pod la mémoire physique et le budget effectif retourné par vLLM. L'absence de mesure doit rester « non vérifié ».
3. Borner démarrage, requêtes (512 tokens côté client, timeout 60 s) et cas de panne sans relance aveugle ; distinguer timeout, HTTP invalide et sortie sans citation, sans publier d'exception ni de texte brut. Un journal des sorties brutes éventuelles doit être ouvert hors dépôt dans un répertoire privé 0700, fichiers exclusifs 0600, sans lien symbolique et sans fuite stdout. Le protocole d'arrêt doit ne cibler que le PID du processus lancé par cette session, vérifier sa terminaison et ne jamais tuer par nom/port. Tester chaque panne avec un faux serveur local et un faux processus, pas avec un modèle.
4. Ensuite seulement, avec consentement de coût explicite : vérifications sur pod réel et reçu v2 transféré comme fichier. Les tests CPU ne démontrent ni service GPU réel, ni qualité, ni coût plafonné. Les reçus et datasets existants restent intacts.
