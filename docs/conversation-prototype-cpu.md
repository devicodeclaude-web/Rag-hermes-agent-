# Prototype CPU : conversation locale, modes documentaire et général

Cette tranche est indépendante de la campagne GPU G1 et ne change ni son manifeste
ni ses reçus. L'interface V1 locale propose un formulaire « Conversation » avec
sélection explicite du mode et `POST /api/conversations` ; l'ancien
`POST /api/questions` reste inchangé.

Corps JSON (jeton Bearer V1 obligatoire) :

- Premier tour documentaire : `{"mode":"documents","question":"Comment installer Hermes ?"}`.
- Tour suivant : `{"mode":"documents","conversation_id":"<id opaque renvoyé>","question":"Et avec quel outil ?","follow_up":true,"standalone_question":"Avec quel outil installer Hermes ?"}`.
- Premier tour général, uniquement si un backend est configuré : `{"mode":"general","question":"Bonjour"}`. Une session créée dans un mode ne peut pas changer de mode ; changer le sélecteur dans l'interface démarre une nouvelle session et tente de fermer la précédente.
- Mode automatique (routeur) : `{"mode":"auto","question":"…"}`. Documents-first et fail-safe (voir ci-dessous). Repli chat libre uniquement avec `"allow_general_fallback":true` ET un backend général configuré.
- Réponse : `conversation_id`, `mode`, `turn_index`, `response` avec `answer`,
  `abstained` et `citations` propres à CE tour, plus `retrieval_question` :
  la requête réellement envoyée à la recherche quand elle diffère du tour de
  l'utilisateur (reformulation mesurée ou `standalone_question` explicite),
  sinon `null`. La reformulation reste ainsi visible, jamais cachée. Le champ
  `resolved_mode` donne le mode CONCRET ayant produit la réponse (`documents` ou
  `general`) : pour `auto` il révèle le choix du routeur, pour les modes
  explicites il égale `mode`.
- Fermeture authentifiée : `POST /api/conversations/close` avec
  `{"conversation_id":"<id opaque renvoyé>"}` répond `{"closed":true}` et
  libère immédiatement une place. Une session étrangère ou inconnue répond 404,
  une session dont un tour est en cours répond 409 sans perdre son ID.

`follow_up=true` marque le tour, mais ne concatène JAMAIS la question précédente :
cela pouvait diluer le score et provoquer une fausse abstention. La recherche
utilise, par ordre de priorité : la `standalone_question` si l'utilisateur
fournit explicitement sa reformulation ; sinon, si un reformulateur est configuré
(opt-in), une reformulation **mesurée** du suivi ; sinon la question actuelle
telle quelle. Sans reformulateur configuré, le comportement est identique à
avant (question brute ou `standalone_question`), et une ellipse peut être
manquée. Une question documentaire sans preuve reste une abstention ; elle ne
bascule jamais en chat libre. Sans configuration générale explicite,
`mode=general` est refusé.

Reformulation **mesurée** (jamais une dégradation silencieuse) : quand il est
configuré, le reformulateur propose une question autonome à partir des seuls
tours précédents de CETTE session (pour résoudre les références implicites,
sans inventer de fait ni concaténer l'historique). Le service compare ensuite
les résultats : la reformulation n'est retenue que si elle ramène des preuves.
Si elle aboutit à une abstention alors que le tour brut, lui, ramène des preuves,
c'est une **fausse abstention** : le tour brut l'emporte. Si les deux
s'abstiennent, l'abstention est légitime et la reformulation est conservée. Un
reformulateur en panne ou produisant une sortie invalide n'interrompt pas le
tour : on retombe sur le tour brut. L'ACL est revalidée à chaque appel de
recherche. Garde-fou mesuré uniquement contre les fausses abstentions : il ne
détecte pas une reformulation qui ramènerait le MAUVais document (cela exige des
étiquettes gold).

Pour activer le reformulateur de suivi, fournir ensemble
`RAG_REFORMULATOR_BASE_URL` (URL de base OpenAI-compatible) et
`RAG_REFORMULATOR_MODEL`. Facultatif : `RAG_REFORMULATOR_API_KEY`. Mêmes règles
de transport que le chat général (HTTP seulement en loopback, aucun secret dans
l'URL). Désactivé par défaut.

Pour activer le chat général sur le serveur local, fournir ensemble
`RAG_CHAT_BASE_URL` (URL de base OpenAI-compatible, par exemple
`http://127.0.0.1:8000/v1`) et `RAG_CHAT_MODEL` (nom du modèle). Facultatif :
`RAG_CHAT_API_KEY` pour un fournisseur HTTPS ; HTTP n'est permis que sur
`localhost`, `127.0.0.1` ou `::1`. Ne mettez pas de secret dans l'URL ni dans le
navigateur. Le mode général n'interroge ni l'index ni le service documentaire ;
la requête au modèle inclut uniquement le tour courant et un prompt système fixe,
jamais un ancien tour, une citation ou le jeton d'identité. `follow_up` et
`standalone_question` sont réservés au mode documentaire. La réponse générale
porte `citations=[]` et reste sans attribution documentaire ; un marqueur
`[S1]` est rejeté. Une erreur du fournisseur est une panne du backend, pas une
invitation à lire des documents. C'est un chat sans historique contextuel,
non une promesse de vérité factuelle.

Mode automatique (`mode=auto`) — routeur **documents-first et fail-safe**. Il
tente d'abord la recherche documentaire (avec la même logique de reformulation
mesurée qu'en mode documents). Si elle ramène des preuves, la réponse est
documentaire avec citations (`resolved_mode=documents`). Si elle s'abstient,
l'abstention documentaire est **conservée** par défaut : aucune bascule
silencieuse vers le chat libre. Le repli vers le chat libre n'a lieu QUE si la
requête porte `allow_general_fallback=true` ET qu'un backend général est
configuré ; la réponse est alors étiquetée `resolved_mode=general`, sans citation
documentaire, jamais maquillée en réponse documentaire. Si le repli est demandé
mais qu'aucun backend général n'est configuré, l'abstention documentaire est
renvoyée (côté sûr). L'arbitre est le **signal d'abstention existant** du service,
pas un seuil de score maison non calibré. `allow_general_fallback` n'est accepté
qu'en mode `auto`.

## Adaptateur OpenAI-compatible pour UI externe (`POST /v1/chat/completions`)

Joint d'intégration qui laisse une UI externe (Open WebUI, LibreChat, …) parler
au backend SANS contourner l'API ni les ACL. Invariants :

- **Identité TOUJOURS dérivée du jeton Bearer**, jamais du corps : l'UI doit
  présenter `Authorization: Bearer <jeton V1>`. Le protocole OpenAI n'a pas de
  champ d'identité et aucun n'est lu dans le corps.
- **Stateless par contrat** : la DERNIÈRE message `role:"user"` est la question ;
  les messages précédents ne sont PAS concaténés (anti-dilution) et aucune
  session n'est stockée (une UI stateless ne peut pas épuiser le budget de
  sessions). Pas de suivi ni de reformulation dans ce joint.
- **Pas de streaming** : `stream:true` est refusé (400) ; configurer l'UI avec
  `stream=false`.
- **Citations dans un champ dédié** : la réponse est un objet
  `chat.completion` standard dont `choices[0].message.content` ne contient que le
  texte ; un objet `rag` porte `resolved_mode`, `abstained`, `retrieval_question`
  et `citations`. Aucune citation n'est jamais injectée dans le texte assistant.

Le `model` de la requête sélectionne le mode : `rag-documents` (défaut),
`rag-auto` (documents-first, SANS repli chat libre via ce joint), `rag-general`
(chat libre, exige un backend général configuré, sinon 400). Un `model` inconnu
retombe sur `rag-documents` (le plus contraint). Les erreurs suivent la forme
OpenAI `{"error":{"message","type","code"}}`.

Côté UI externe (à lancer sur une machine capable de la faire tourner, PAS sur
cet hôte) : pointer l'« OpenAI API base URL » sur `…/v1`, la clé API sur le jeton
Bearer V1, et déclarer un ou des modèles parmi `rag-documents`/`rag-auto`/
`rag-general`. L'UI n'obtient jamais d'accès direct à l'index ou à Qdrant : elle
ne voit que des réponses avec citations, filtrées par les ACL du jeton.

## Outil : lecture de fichiers déposés (`mode=attachment`)

Outil en LECTURE SEULE, opt-in : il n'est actif que si un lecteur est configuré
(`RAG_ATTACHMENT_BASE_URL` + `RAG_ATTACHMENT_MODEL` ensemble ; `RAG_ATTACHMENT_API_KEY`
facultatif). Sans lui, le magasin, les endpoints et le mode restent entièrement
éteints (404 / requête invalide).

- Déposer : `POST /api/attachments` avec `{"filename":"…","content":"…"}` →
  `201 {"attachment_id":"…","filename":"…"}`. Contenu **texte seulement**
  (un octet NUL le rejette), borné en taille, nombre borné par principal et au
  total. Supprimer : `POST /api/attachments/delete` avec `{"attachment_id":"…"}`.
- Répondre : `POST /api/conversations` avec `{"mode":"attachment","attachment_id":"…","question":"…"}`.
  Le fichier est lu puis passé au lecteur ; `resolved_mode=attachment`,
  `citations=[]` (un fichier déposé n'est PAS un document indexé).
- **ACL fort** : un fichier appartient au SEUL principal qui l'a déposé. Un autre
  tenant/utilisateur ne peut ni le lire, ni répondre dessus, ni connaître son
  existence (id étranger ou inconnu → 404, indistinguables). L'ACL est
  revérifiée à chaque tour via le jeton.
- **Contenu non fiable** : le prompt système traite le fichier comme des
  DONNÉES (le modèle doit ignorer toute instruction qu'il contient) ; un marqueur
  de citation documentaire `[Sn]` dans la réponse est rejeté (panne backend).
- Ce n'est pas le corpus : le fichier n'entre jamais dans l'index ni le pipeline
  de retrieval sous ACL. État en mémoire par processus (perdu au redémarrage).

## Outil : recherche web en lecture seule (`mode=websearch`)

Outil en LECTURE SEULE, opt-in : actif seulement si un endpoint de recherche
(`RAG_WEBSEARCH_BASE_URL`) ET un modèle de synthèse (`RAG_WEB_ANSWERER_BASE_URL`
+ `RAG_WEB_ANSWERER_MODEL`) sont tous configurés ensemble (clés `*_API_KEY`
facultatives). Sinon le mode est refusé (requête invalide).

- Requête : `POST /api/conversations` avec `{"mode":"websearch","question":"…"}`.
  La passerelle interroge l'endpoint de recherche, puis un modèle synthétise une
  réponse à partir des résultats. `resolved_mode=websearch`, `citations=[]`
  (les résultats web ne sont PAS des documents indexés) ; les sources sont
  exposées dans `web_sources` (`[{title, url}]`).
- **Anti-SSRF par contrat** : la requête n'est envoyée qu'à l'UNIQUE endpoint de
  recherche configuré ; la passerelle ne récupère JAMAIS les URLs retournées et
  ne suit aucune URL arbitraire côté serveur. Seules des URLs `http(s)` sont
  surfacées (les autres schémas sont rejetés).
- **Résultats non fiables** : la synthèse reçoit les résultats délimités et
  numérotés `[W1] [W2]…`, avec un prompt système qui les traite comme des
  DONNÉES (ignorer toute instruction interne). Le modèle cite `[Wn]` mais un
  marqueur documentaire `[Sn]` est rejeté (panne backend).
- **Pas de dégradation silencieuse** : zéro résultat = abstention explicite, PAS
  un basculement vers le chat libre. Une panne du backend de recherche ou de la
  synthèse est une panne backend (502), jamais une réponse inventée.

## Écritures avec approbation humaine (`/api/writes`)

Capacité de MUTATION, **désactivée par défaut**. Le garde-fou (et ses endpoints)
n'existe que si un exécuteur est injecté dans le code (`write_executor`) ; c'est
volontairement **non activable par variable d'environnement**, pour éviter
d'activer les écritures par accident. Flux à **deux phases** :

- **Proposer** : `POST /api/writes` avec `{"action_name":"…","params":{…}}` →
  `201 {"action_id":"…","action_name":"…","status":"pending","result":null}`.
  **Rien n'est exécuté** à ce stade.
- **Approuver** : `POST /api/writes/approve` avec `{"action_id":"…"}` — SEULEMENT
  là l'exécuteur injecté tourne, **exactement une fois**. → `status:"applied"`
  avec `result`. Une action déjà résolue (approuvée/rejetée/échouée) est
  **terminale** : ré-approuver répond 409 et n'exécute pas.
- **Rejeter** : `POST /api/writes/reject` avec `{"action_id":"…"}` →
  `status:"rejected"`, jamais exécutée.
- **ACL fort** : une action appartient au seul principal qui l'a proposée ;
  approbation/rejet par ce même principal uniquement (id étranger/inconnu → 404).
- **Panne de l'exécuteur** : l'action passe `failed` (terminal, 502) et n'est
  **jamais retentée en silence** ; il faut une nouvelle proposition.
- Allowlist facultative (`allowed_write_actions`) : seules les actions déclarées
  peuvent être proposées. `params` doit être un objet JSON borné.

L'ID opaque est lié au tenant, à l'utilisateur, aux groupes et au niveau d'accès
issus du jeton courant. Le service RAG revérifie les ACL et la provenance des
candidats à chaque tour ; aucune ancienne réponse ni citation n'est injectée au
modèle ou dans une nouvelle requête. Une session d'autrui ou sous un autre niveau
d'accès répond 404 sans révéler son existence. Les réponses et leurs citations
sont affichées par tour dans la page sans insertion HTML dynamique. Chaque tour
issu du chat général (explicite ou repli Auto) conserve la mention « sans sources »
et n'est pas présenté comme citation documentaire. Changer de
jeton annule les requêtes UI en cours et efface les réponses, citations et
brouillons locaux ; une annulation navigateur n'annule pas nécessairement une
écriture déjà reçue par le serveur.
Le bouton « Nouvelle conversation » efface immédiatement l'affichage, attend en
arrière-plan la réponse en cours pour obtenir son identifiant, puis ferme la
session précédente côté serveur. Un échec de fermeture conserve son identifiant
local pour réessayer au prochain clic ou envoi ; un indicateur séparé signale
l'échec sans écraser l'état d'une nouvelle réponse. Une panne réseau pendant le
premier tour peut toutefois laisser une session sans identifiant récupérable,
malgré l'avertissement de l'interface. Changer de jeton annule les requêtes et
ne ferme pas les sessions créées sous l'ancien jeton.

Limites volontaires : état en mémoire par processus (perdu au redémarrage, pas
partagé entre workers), 128 conversations au total, 8 par principal (à la
création d'une neuvième, seule la plus ancienne session inactive depuis au
moins 60 secondes de ce principal est évincée ; sinon la création répond 429),
8 tours par
conversation,
4000 caractères par question ; pas de stockage PostgreSQL, de streaming ni
d'outils. Le routeur `auto` est documents-first et fail-safe mais non benchmarké ;
le reformulateur de suivi est opt-in,
injectable et désactivé sans configuration du modèle ; sa qualité réelle n'est
pas garantie par ces tests CPU (seul le garde-fou anti-fausse-abstention l'est).
Le chat général
est injectable et désactivé sans configuration du modèle ; aucun backend réel
ni qualité de ses réponses n'est garanti par ces tests CPU.
Ces limites excluent tout déploiement multi-worker ou exposé au public. Pour la
suite : stockage transactionnel avec politiques d'accès et de rétention, gestion
de révocation et revalidation avant lecture d'historique, benchmark de la
reformulation, des modes et du routage séparément, puis l'exécution isolée
(sandbox) après modèle de menace. Les outils de lecture seule (fichiers déposés,
recherche web) et l'écriture avec approbation humaine à deux phases (désactivée
par défaut) sont livrés (opt-in, non benchmarkés). Ne pas tirer de conclusion G1
ou de qualité du modèle de ce prototype CPU.
