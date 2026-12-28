# Convergence sur fixtures — issue #171

## Frontière de preuve

Une fixture renvoie un corps brut par `createDemoFixtureTransport`, sans `fetch`,
XHR, WebSocket ni serveur. `createEngineSession` contrôle l'identité, le mode et
les rangs ; `parseTurn` valide le corps ; `projectTurn` choisit les champs des
niveaux Essentiel / Professionnel / Expert ; `toViewReply` fournit le seul modèle
lu par React. On ne convertit **pas** un ancien `DemoReply` en confirmation
serveur. Tous les identifiants, passages et URI de cette démonstration sont
fictifs. Le changement de niveau reprojette le même `TurnResult` : il ne rappelle
ni le transport ni le moteur et ne modifie aucun budget.

La citation conserve document, fragment, URI d'origine et extrait. Faute de
titre dans le contrat, l'interface affiche l'identifiant confirmé du document,
jamais un titre attribué artificiellement ; l'URI reste du **texte non fiable**,
non un lien actif. Les abstentions ne portent aucune citation. Une valeur
`retrieval_question: null` est une absence de reformulation *confirmée par la
fixture*, distincte d'un champ manquant : un corps sans ce champ est rejeté
comme erreur de protocole, jamais affiché comme « inconnu confirmé ».

Les réponses courtes, longues et multilingues parcourent ce chemin, tout comme
les abstentions et les erreurs. Une panne de transport (y compris un `AbortError`
non déclenché par l'interface) ou un corps 200 rejeté par le protocole peut
laisser un tour consommé ou encore actif : la démo bloque l'envoi et le rejeu
dans cette conversation, tout en laissant ouvrir une nouvelle discussion.
Deux citations portant les mêmes identifiants de document et de fragment
gardent des cartes et un ciblage distincts dans le tour, sans déduire un rang
serveur. La réconciliation de ces situations avec un **vrai** serveur reste à
définir et vérifier dans #169. Ni la simulation ni un test navigateur local ne
constituent une validation du moteur, de sa disponibilité ou de ses données.

## Contrôles et limites

Les tests de cette tranche exercent la réponse et l'abstention aux trois niveaux,
le changement de niveau sans nouvel appel, les rangs, l'identité et les réponses
tardives, le fil long multisource et les citations aux largeurs 320, 360, 390,
768 et 1280 px dans Obsidian et Porcelain. Les mesures de débordement horizontal
ne remplacent pas une revue des captures ; toute appréciation artistique de
90/100 reste limitée aux douze captures antérieures au dernier correctif de
v0.4.b et ne vaut pas validation visuelle exhaustive de v0.4.c.

Aucun raccordement HTTP, modification CORS/CSP/ACL, modification du moteur RAG,
GPU, campagne G1 ni modification des datasets verrouillés. #169 est obligatoire
avant transport réel. Les essais Android natifs et l'audit humain d'accessibilité
restent dans #165 ; #164 est une PR de sécurité distincte, non fusionnée ici.
