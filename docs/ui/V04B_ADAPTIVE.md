# v0.4.b — Présentation adaptative sur fixtures

Cette tranche change la lecture d'une réponse simulée déjà reçue. Le sélecteur Essentiel / Professionnel / Expert vit dans l'état React ; ni le service de démonstration ni l'adaptateur moteur isolé v0.4.a ne sont rappelés au changement de niveau. Le fil, les citations et le composer restent identiques. Aucun HTTP, jeton, budget moteur ou changement de session n'est introduit.

- Essentiel : texte et citations actionnables, question recherchée consultable dans un élément `details` natif, informations secondaires repliées.
- Professionnel : même réponse, question recherchée, mode résolu et accès explicite aux sources de démonstration.
- Expert : mêmes éléments plus modes demandé/résolu, identifiants fictifs de documents/fragments et limites de la démonstration. Un champ absent est affiché comme inconnu ; aucun score, rang ou garantie de sécurité n'est inventé.

Les métadonnées des fixtures sont fictives et ne constituent pas une observation du moteur réel. Les réponses affichées par l'UI sont encore celles du `mockConversationService`, et non celles de `frontend/src/engine/session.ts`. Le raccordement entre ces couches est un travail ultérieur, distinct et non autorisé dans cette PR.

## Réserves avant raccordement réel — non validées

Issue de suivi : #169. Une fermeture ou un tour à issue réseau incertaine doit rester dans un état incertain : ni rejouer automatiquement, ni inférer que le serveur a continué, ni déduire le rang suivant. Définir une réconciliation explicitement testée avec le vrai serveur, une identité de test et un mode compatible, sans fuite d'existence entre identités (`404` neutre). Vérifier sur réponses réelles les formes `web_sources: null`, les rangs, erreurs, abstentions, citations, fermeture confirmée seulement par `{closed:true}`, changement d'identité et masquage de réponse. Conserver même origine/CSP/CORS, jeton en mémoire uniquement ; ne pas annoncer une validation serveur tant qu'aucun résultat d'essai n'existe.

L'issue #165 reste le suivi distinct des essais clavier Android et de l'audit humain d'accessibilité. La PR #164 concerne la qualification du scanner de secrets, séparément de la présente tranche.
