# Prototype CPU : conversation locale, modes documentaire et général

Cette tranche est indépendante de la campagne GPU G1 et ne change ni son manifeste
ni ses reçus. L'interface V1 locale propose un formulaire « Conversation » avec
sélection explicite du mode et `POST /api/conversations` ; l'ancien
`POST /api/questions` reste inchangé.

Corps JSON (jeton Bearer V1 obligatoire) :

- Premier tour documentaire : `{"mode":"documents","question":"Comment installer Hermes ?"}`.
- Tour suivant : `{"mode":"documents","conversation_id":"<id opaque renvoyé>","question":"Et avec quel outil ?","follow_up":true,"standalone_question":"Avec quel outil installer Hermes ?"}`.
- Premier tour général, uniquement si un backend est configuré : `{"mode":"general","question":"Bonjour"}`. Une session créée dans un mode ne peut pas changer de mode ; changer le sélecteur dans l'interface démarre une nouvelle session et tente de fermer la précédente.
- Réponse : `conversation_id`, `mode`, `turn_index`, `response` avec `answer`,
  `abstained` et `citations` propres à CE tour.
- Fermeture authentifiée : `POST /api/conversations/close` avec
  `{"conversation_id":"<id opaque renvoyé>"}` répond `{"closed":true}` et
  libère immédiatement une place. Une session étrangère ou inconnue répond 404,
  une session dont un tour est en cours répond 409 sans perdre son ID.

`follow_up=true` marque le tour, mais ne concatène PAS la question précédente :
cela pouvait diluer le score et provoquer une fausse abstention. La recherche
utilise la question actuelle, ou `standalone_question` si l'utilisateur fournit
explicitement sa reformulation. Ce n'est **pas** une reformulation automatique ;
sans reformulation, une ellipse peut être manquée. Une
question documentaire sans preuve reste une abstention ; elle ne bascule jamais
en chat libre. Sans configuration générale explicite, `mode=general` est refusé.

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

L'ID opaque est lié au tenant, à l'utilisateur, aux groupes et au niveau d'accès
issus du jeton courant. Le service RAG revérifie les ACL et la provenance des
candidats à chaque tour ; aucune ancienne réponse ni citation n'est injectée au
modèle ou dans une nouvelle requête. Une session d'autrui ou sous un autre niveau
d'accès répond 404 sans révéler son existence. Les réponses et leurs citations
sont affichées par tour dans la page sans insertion HTML dynamique. Changer de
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
4000 caractères par question ; pas de stockage PostgreSQL, de streaming, de
routeur automatique, de véritable reformulateur ni d'outils. Le chat général
est injectable et désactivé sans configuration du modèle ; aucun backend réel
ni qualité de ses réponses n'est garanti par ces tests CPU.
Ces limites excluent tout déploiement multi-worker ou exposé au public. Pour la
suite : stockage transactionnel avec politiques d'accès et de rétention, gestion
de révocation et revalidation avant lecture d'historique, reformulation évaluée
sur questions de suivi, puis benchmark des modes séparément. Ne pas tirer de
conclusion G1 ou de qualité du modèle de ce prototype CPU.
