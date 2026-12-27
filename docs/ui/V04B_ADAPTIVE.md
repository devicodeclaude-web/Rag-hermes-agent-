# v0.4.b — Présentation adaptative sur fixtures

Cette tranche change la lecture d'une réponse simulée déjà reçue. Le sélecteur Essentiel / Professionnel / Expert vit dans l'état React ; ni le service de démonstration ni l'adaptateur moteur isolé v0.4.a ne sont rappelés au changement de niveau. Le fil, les citations et le composer restent identiques. Aucun HTTP, jeton, budget moteur ou changement de session n'est introduit.

- Essentiel : texte et citations actionnables, question recherchée consultable dans un élément `details` natif, informations secondaires repliées.
- Professionnel : même réponse, question recherchée, mode résolu et accès explicite aux sources de démonstration.
- Expert : mêmes éléments plus modes demandé/résolu, identifiants fictifs de documents/fragments et limites de la démonstration. Un champ absent est affiché comme inconnu ; aucun score, rang ou garantie de sécurité n'est inventé.
- Abstention : la réponse reste visuellement distincte, sans citation ni source inventée. La question recherchée et les modes sont consultables aux mêmes niveaux lorsqu'ils existent dans la fixture ; s'ils manquent, ils sont marqués inconnus. Le bouton « Reformuler » reprend la question posée dans le composer sans appeler de nouveau l'adaptateur.

Les métadonnées des fixtures sont fictives et ne constituent pas une observation du moteur réel. Les réponses affichées par l'UI sont encore celles du `mockConversationService`, et non celles de `frontend/src/engine/session.ts`. Le raccordement entre ces couches est un travail ultérieur, distinct et non autorisé dans cette PR.

## Convergence sur fixtures avant tout transport — issue #171

Les deux chemins ne sont pas interchangeables aujourd'hui : `DemoReply` a des
métadonnées optionnelles, tandis que `TurnResult` est issu de `parseTurn` et
contient des modes, rangs et identifiants validés. Fabriquer un `TurnResult` à
partir d'une réponse de démonstration ferait passer une session inventée pour
une confirmation du serveur. La duplication visible dans `HomeScreen` et
`projectTurn` est une dette limitée à cette démonstration, non une intégration.

Tranche suivante, **toujours sans HTTP** : utiliser `fixtureBody` et le
transport fictif de `createEngineSession` pour produire un `TurnResult` valide ;
faire passer ce résultat dans `projectTurn` pour les trois niveaux, puis dériver
un modèle de vue unique pour les réponses et abstentions dans React. Garder la
frontière de validation `parseTurn` et les états de session de v0.4.a. Conserver
`retrievalQuestion: null` (« aucune reformulation ») distinct de « inconnu »
(si une fixture UI ne fournit pas le champ) ; ne pas inventer d'identifiant ni
de mode. Tester le même tour dans les trois lectures, les citations, l'absence
de sources pour une abstention et le changement de session ; retirer ensuite
la logique parallèle de `HomeScreen` et du service de démonstration.

Ceci n'est qu'une stratégie : la convergence n'est **pas implémentée** dans
#170. Elle précède le raccordement réel, dont #169 reste le prérequis distinct.

## Réserves avant raccordement réel — non validées

Issue de suivi : #169. Une fermeture ou un tour à issue réseau incertaine doit rester dans un état incertain : ni rejouer automatiquement, ni inférer que le serveur a continué, ni déduire le rang suivant. Définir une réconciliation explicitement testée avec le vrai serveur, une identité de test et un mode compatible, sans fuite d'existence entre identités (`404` neutre). Vérifier sur réponses réelles les formes `web_sources: null`, les rangs, erreurs, abstentions, citations, fermeture confirmée seulement par `{closed:true}`, changement d'identité et masquage de réponse. Conserver même origine/CSP/CORS, jeton en mémoire uniquement ; ne pas annoncer une validation serveur tant qu'aucun résultat d'essai n'existe.

L'issue #165 reste le suivi distinct des essais clavier Android et de l'audit humain d'accessibilité. La PR #164 concerne la qualification du scanner de secrets, séparément de la présente tranche.
