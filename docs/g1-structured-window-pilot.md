# Pilote exploratoire de génération citée (fenêtres fixes)

Objectif unique : comparer le générateur historique et le générateur JSON cité
sur **les mêmes quatre fenêtres de preuve contrôlées**, hors des questions et
documents utilisés par `human-154` et `dataset-v2`. Deux questions sont posées
chacune avec un extrait pertinent puis un extrait voisin non pertinent. Ce ne sont
**pas** des `no_answer` à l'échelle du corpus : « abstained » signifie ici que
la fenêtre fournie ne contient pas la réponse. Questions rédigées par un LLM,
attentes provisoires, sans validation humaine indépendante.

La fixture `data/fixtures/g1-structured-window-pilot.json` épingle les octets du
corpus. Le test `tests/test_g1_pilot_fixture.py` vérifie les quatre extraits,
leur disjonction des deux jeux existants, les paires et l'empreinte. Ce pilote
n'utilise ni Qdrant ni retrieval/reranking ni ACL d'une campagne réelle. Il ne
produit **pas** de reçu G1, ne vérifie pas l'identité réelle du modèle servi et
ne prouve ni la justesse des réponses ni un gain de qualité.

Sur une machine dotée d'un endpoint OpenAI-compatible de confiance et d'un modèle
acceptant `response_format=json_schema` (vérifier le modèle/révision réellement
servis séparément), depuis la racine du dépôt :

    PYTHONPATH=. .venv/bin/python scripts/run_g1_structured_window_pilot.py \
      --base-url http://127.0.0.1:8000/v1 --model <nom-servi> \
      --output /chemin/prive/g1-pilot-resultats.json

Si nécessaire, passer la clé par `RAG_GENERATOR_API_KEY` dans l'environnement,
jamais dans la commande ou dans une URL. Le fichier de sortie doit être nouveau ;
il contient le texte brut de la réponse du modèle (`raw_model_output`), **y
compris lorsqu'une réponse sans citation est rejetée** (`answer=null`, statut
`backend_error`). Le fichier reçoit dès sa création des permissions `0600`.
Une panne de transport ou une réponse HTTP sans contenu textuel décodable laisse
`raw_model_output=null` ; ne jamais déduire une réponse de ce `null`. La sortie
standard ne contient que la classification, les comptes et le chemin, jamais
le texte brut.
Le dossier parent doit appartenir à l'opérateur et être privé (`0700`), sans
lien symbolique ; ses ancêtres ne doivent pas être inscriptibles par d'autres
utilisateurs (un dossier directement sous `/tmp` est donc refusé). Le script
refuse un chemin de sortie dans le dépôt (même sous `data/review/`) et crée le
fichier avec `0600` dès l'ouverture. Ces gardes ne protègent pas contre un
processus malveillant opérant déjà sous la MÊME identité que l'opérateur :
il peut déplacer ses propres répertoires ou lire ses fichiers. Conserver le
fichier hors du dépôt et le faire lire par un humain. Le rapport expose les
attentes et des ID révélateurs : cette relecture n'est pas aveugle et ne compte
pas comme revue indépendante. Aucun endpoint n'est configuré
sur l'hôte CPU actuel : les tests locaux utilisent un serveur simulé, pas Qwen.
Ne pas démarrer de pod payant sans accord explicite et vérification des prérequis.

Pour chaque ligne, contrôler séparément : statut `answered`/`abstained`/
`backend_error` ; en cas de panne, `failure_code` est un code local borné,
non une preuve indépendante de cause ; si réponse, chaque affirmation est-elle
soutenue par l'extrait, et les citations résolues pointent-elles vers ce même
extrait ? Une citation
syntaxiquement valide sur un fait faux est un échec. Une panne n'est jamais une
abstention. Les comptes affichés sur stdout sont descriptifs, pas un score :
quatre cas dirigés et non indépendants ne permettent aucune estimation de
qualité. Toute sélection de format/prompt sur les 154 questions historiques
rendrait ce jeu exploratoire, et non un holdout indépendant.
