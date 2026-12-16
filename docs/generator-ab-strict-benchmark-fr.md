# Banc A/B du vrai générateur — citations strictes V1

Statut : **préparé hors ligne, aucun vrai modèle exécuté**. Le défaut V1 reste `RAG_STRICT_CITATIONS=0` ; ce banc appelle explicitement le garde `strict_citations=False`, puis `True`, sans modifier ce défaut. Son résultat ne décide pas d'un basculement : décision humaine.

## Portée et limites

- 154 questions du jeu `human-154` et corpus public suivi, chargés une seule fois ; 122 questions avec une réponse de référence et 32 cas `no_answer`. Les passages de référence sont vérifiés par empreinte et bornes avant tout appel au modèle.
- Fenêtre figée par question : pour les cas répondables, passage de référence avec 200 caractères de contexte de chaque côté (fenêtre *oracle*) ; pour les cas sans réponse, premier chunk lexicalement le mieux classé parmi les premiers chunks de chaque document public. Même question, même fenêtre, même prompt, même modèle demandé, température 0 et maximum 512 tokens dans les deux runs ; seul le contrôle strict **après** génération change. Les sorties peuvent néanmoins différer si le serveur n'est pas déterministe. L'identité effective du modèle côté serveur n'est pas vérifiable par ce client.
- Ce n'est **ni** une campagne G1 avec récupération/ACL/reranking de bout en bout, **ni** un holdout indépendant, **ni** un résultat admissible à une décision qualité. La fenêtre oracle réduit artificiellement le risque d'absence de passage pertinent. Les cas `no_answer` peuvent recevoir un passage lexical sans que celui-ci réponde réellement.
- La validité des citations est **syntaxique et limitée à la fenêtre** (`[S1]` ici), pas une vérification sémantique du soutien factuel. Une réponse brute sans marqueur ou avec un marqueur hors fenêtre compte comme « brute invalide ou sans source », même si le service la rejette. Le taux « servie invalide ou sans source » ne compte que les réponses effectivement rendues. Les rejets du générateur (p. ex. citation absente) et les rejets du garde après génération (p. ex. marqueur non fiable dans la citation publiée en mode strict) ont des compteurs et pourcentages **distincts** ; aucun n'est une abstention. Une panne réseau ou une réponse sans contenu textuel brut interrompt le run : le fichier reste incomplet et aucun taux ne doit être publié.
- Abstention = réponse effectivement servie sous la phrase exacte d'abstention. Abstention à tort = abstention sur l'une des 122 questions avec passage de référence vérifié ; le pourcentage correspondant a **122** pour dénominateur, les autres pourcentages ont **154** pour dénominateur. Latences en millisecondes par appel complet de question (génération + garde), p50 médiane, p95 rang le plus proche supérieur. Le rapport donne aussi les comptes et les erreurs pour éviter de cacher des échecs.

## Exécution

Créer un répertoire privé hors du dépôt, mode 0700, puis tester le protocole sans modèle :

    install -d -m 700 /root/.hermes/cache/scratch/generator-ab-run-unique
    PYTHONPATH=. python scripts/run_generator_strict_ab.py --output-dir /root/.hermes/cache/scratch/generator-ab-run-unique --preflight

Quand un endpoint **réel** OpenAI-compatible est disponible, renseigner l'URL et l'identifiant du modèle réellement servi. La clé, si nécessaire, vient de `RAG_GENERATOR_API_KEY` dans l'environnement ; ne jamais la mettre dans la ligne de commande ou le rapport. Vérifier coûts, disponibilité, versions et autorisation avant 308 appels ; le script ne provisionne aucun pod :

    PYTHONPATH=. python scripts/run_generator_strict_ab.py --output-dir /root/.hermes/cache/scratch/generator-ab-run-unique --base-url https://ENDPOINT/v1 --model IDENTIFIANT_MODELE

Les fichiers `strict-off.jsonl` et `strict-on.jsonl` sont créés exclusivement en 0600, hors dépôt. Chaque fichier contient l'en-tête (empreintes du corpus, jeu, ordre et fenêtres), les réponses **brutes** et le compte rendu final `kind=complete`, incluant jusqu'à dix exemples d'abstentions à tort avec question, fenêtre et sortie brute. Un fichier sans `kind=complete` est un run **incomplet** : ne pas en tirer de pourcentages. Si le second run échoue, un premier fichier complet **ne constitue pas** une paire A/B et ne permet aucune conclusion comparative. Un rerun exige un nouveau répertoire privé pour éviter tout écrasement. La sortie standard exclut les réponses brutes mais donne les métriques lorsque les deux runs sont terminés.

Si moins de dix abstentions à tort surviennent en mode strict, le rapport donne seulement le nombre réellement observé ; ne pas en fabriquer. Les sorties brutes restent privées tant qu'une revue humaine n'a pas confirmé leur partage. Un modèle simulé ne valide que le câblage, **jamais** les métriques de qualité demandées.
