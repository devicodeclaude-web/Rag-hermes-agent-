# #169 — Contrat de réconciliation et revue de sécurité v0.4.d

**Statut : proposition de conception à valider, pas une implémentation ni un feu vert pour un serveur réel.** Référence analysée : `main` au SHA `4d18537038cb87608c87d09906c739dedfa96dee`, le 28 décembre 2026. Travail 169-A (contrat) et 169-B (revue statique) uniquement. Aucune requête au moteur, aucun démarrage de serveur, aucun transport HTTP navigateur, aucune modification du moteur, de CORS/CSP/ACL, des datasets, aucun GPU ni campagne G1. L'issue #169 demande explicitement une réconciliation prouvée avant raccordement.[1]

## 1. Décision et frontière de preuve

**Décision proposée pour le premier palier :** abandon conservateur *du contexte client* lorsque l'issue serveur est inconnue ; la discussion ne peut plus envoyer, rejouer ni fermer comme si elle était saine. Une nouvelle discussion est distincte, sans transfert du contexte, et peut échouer sur la capacité. L'ancienne session est « abandonnée côté client », **jamais** « fermée côté serveur ». Ne pas confondre masquage d'affichage, abandon et annulation serveur. Une deuxième tranche étudiera un mécanisme serveur de réconciliation, sous autorisation séparée.[3][4][7]

**Établi par lecture du code, non observé sur serveur réel :** `/api/conversations` attribue l'identifiant au premier tour ; `/api/conversations/close` renvoie `200 {"closed": true}` après fermeture ; il n'existe dans le routeur examiné ni consultation d'état ni reçu d'opération ni clé d'idempotence. `404` regroupe l'inconnu et l'identifiant d'un autre principal ; `409` signale notamment une conversation active. La réponse `200` contient un rang. Les sessions sont en mémoire et l'éviction après 60 secondes d'inactivité est une *possibilité sous pression*, non un délai garanti de fermeture.[2][3]

**Non prouvé :** comportement de bout en bout avec le véritable moteur, topologie de déploiement, absence de fuite en journaux/proxy, efficacité d'un quelconque mécanisme de reprise. Les tests sur fixtures et la CI de #172 n'établissent aucune de ces propriétés.[1][4]

## 2. Contrat des états et transitions autorisées — 169-A

Deux axes indépendants : état *affiché* du tour (`en attente`, `réponse`, `abstention`, `erreur`, `masqué`) et connaissance *serveur* (`en cours`, `confirmé`, `incertain`, `fermé confirmé`). Le jeton, l'identité et la génération ne sont pas sérialisés dans le fil.[4][5] La machine existante distingue déjà `running` / `settled` / `possibly-active` et ne déduit la fermeture que d'un `200` conforme ; ce tableau précise la conduite exigée pour un futur transport, **sans affirmer qu'il l'applique déjà**. En particulier, `EngineSession.ask()` remet un `200` invalide ou un non-`200` en `settled` et n'interdit pas à lui seul un `ask()` ultérieur. Le blocage après `protocol` ou `transport` existe dans la démo `App.tsx`, non comme invariant de `EngineSession` : la future frontière d'intégration devra garantir ce gel et le tester avant toute requête réelle.[4][15]

| Événement observé | Connaissance serveur autorisée | Action client permise | Interdit |
|---|---|---|---|
| `200` réponse valide, identité/génération et conversation concordantes | Tour et rang confirmés ; identifiant confirmé | Afficher ; envoyer le tour suivant selon le rang confirmé | Inventer un rang ou transférer le fil |
| `200` abstention valide | Tour métier confirmé, sans citation | Afficher l'abstention, conserver le rang confirmé | Assimiler à `502` |
| `200` malformé, rang ou ID contradictoire | Tour potentiellement consommé, rang et état exploitables inconnus | Erreur de protocole ; geler cette discussion ; nouvelle discussion explicite | Rejouer ou « réparer » le rang localement |
| Perte de réponse, délai dépassé ou `AbortError` imprévu | Tour potentiellement actif/consommé | Geler envoi, rejeu et fermeture présumée ; proposer une discussion distincte | Dire « annulé » ou « aucun tour consommé » |
| Premier tour perdu avant réception de l'ID | ID absent côté client ; session serveur possiblement créée | Abandon conservateur, informer de la limite et du coût possible en capacité | Prétendre récupérer ou fermer cette session |
| Réponse masquée volontairement | Affichage masqué ; traitement serveur non annulé | Ignorer l'affichage tardif ; conserver le rang seulement si un 200 valide est effectivement reçu | Rejouer le tour masqué |
| `200 {"closed": true}` sur fermeture, même identité/contexte | Fermeture confirmée | Marquer fermée ; aucun nouveau tour dans ce contexte | Rouvrir le même contexte |
| Confirmation de fermeture perdue ou 200 contradictoire | Fermeture incertaine | Geler ; permettre nouvelle discussion séparée | Réessayer automatiquement ; déduire « ouverte » ou « fermée » |
| `409` lors de la fermeture | Refus observé, tour actif possible | Ne pas déclarer fermée ; tester ultérieurement un protocole de reprise approuvé | Boucle de fermeture automatique |
| `404` après opération ou consultation | Inconnu **ou** autre principal | Message neutre « non accessible » ; geler selon le contexte | Révéler existence ou propriété |
| Identité changée/purgée côté client | Résultat tardif interdit d'affichage ; état ancien non prouvé clos ; révocation serveur dynamique non établie | Invalider les opérations, purger fil et jeton en mémoire ; nouvel espace | Réutiliser ID, historique ou citation de l'ancienne identité |
| Changement Essentiel/Professionnel/Expert | Aucun changement serveur | Reprojeter le même tour validé | Nouvelle requête, budget ou session |

Une erreur HTTP *explicite* (`401/403/404/409/429/500/502/503`) ne donne pas à elle seule un `turn_index` confirmé ni la preuve d'une absence de commit. **Par défaut, geler la discussion et interdire tout rejeu de l'opération** après un statut dont le non-commit n'est pas établi, y compris `404` ambigu, `5xx` et `409` de fermeture ; le `409` ne confirme jamais une fermeture. Une politique de rejeu manuel ne pourra être autorisée que **par famille, scénario et preuve de non-commit**, après 169-C et une revue distincte ; aucune relance automatique ni extrapolation depuis le seul code de statut. Le chemin actuel sur fixtures peut proposer « Réessayer » après un `502` et `EngineSession` remet tout non-`200` en `settled` : ni cette UX ni cet état ne sont sûrs par défaut sur serveur réel. `ConversationService.ask` n'ajoute la question qu'après réponse calculée et retire une session nouvellement créée sur exception, mais une panne après ce commit ou une réponse perdue échappe à cette garantie côté client.[3][4][15]

**Invariant de progression :** premier rang confirmé = 1 ; incrément seulement depuis un 200 valide du même contexte ; un résultat masqué mais reçu et validé peut consommer un rang ; une perte de réponse ne fournit aucun rang. `mode` est obligatoire et immuable. Le choix du niveau de présentation ne le change pas.[3][4][7]

## 3. Limites observées et options de réconciliation

**Limites du protocole actuel :** pas d'API de lecture d'une session ou d'un tour, pas de reçu stable pour retrouver une opération, pas d'idempotence documentée ; ID de conversation attribué par le serveur au premier 200 ; `404` volontairement neutre ; annulation locale sans annulation du calcul ; sessions non persistées et capacité de huit sessions par principal, huit tours par session par défaut. Une session abandonnée peut continuer à occuper une place ; l'éviction n'est pas une promesse de délai.[2][3][7]

| Option | Ce qu'elle prouve | Coût / risque | Décision proposée |
|---|---|---|---|
| A — abandon conservateur local, nouvelle discussion sans reprise | Aucune récupération ; évite d'inventer une confirmation | Place serveur éventuellement retenue, perte du contexte, `429` possible | **Retenue au premier palier**, avec messages honnêtes et tests de blocage |
| B — statut authentifié par ID de conversation | État d'un ID déjà reçu, sous contrat serveur à définir | Ne résout **pas** le premier tour sans ID ; risques de fuite d'existence et de réponse inter-principal ; état/rang à spécifier | Étude serveur distincte, insuffisante seule |
| C — reçu d'opération/idempotence lié au principal, mode et corps | Pourrait distinguer « jamais reçu », « en cours » et « résultat conservé », y compris premier tour si l'ID de demande était connu | Nouveau contrat moteur, stockage/expiration, isolation ACL, concurrence, redaction et redémarrage à concevoir | Étude serveur distincte ; meilleur candidat si une vraie récupération est exigée |
| D — rejouer aveuglément la question ou la fermeture | Ne prouve rien | Doublons, budget consommé, `404` trompeur après fermeture | **Refusée** |

Aucune route B/C n'existe aujourd'hui. Avant de spécifier C, trancher la durée et le lieu des reçus, leur liaison au principal/tenant et à la version de la requête, les réponses concurrentes, la révocation d'identité, les erreurs, le redémarrage et la purge. Ne jamais exposer le contenu de la réponse à un autre principal. Toute modification du moteur exige une autorisation, une PR et une revue de sécurité distinctes ; ce document n'en implémente aucune.[2][3][5]

## 4. Revue de sécurité v0.4.d — 169-B (statique, pas un pentest)

| Sujet | Constat daté et preuve | Risque / porte avant essais ou navigateur |
|---|---|---|
| Identité et ACL | Le serveur dérive tenant/utilisateur/groupes/clearance du jeton, jamais du corps ; `close` et `ask` vérifient le propriétaire. `404` est identique pour inconnu et étranger.[2][3][5] | Prouver par tests isolés que A ne lit/ferme jamais B, y compris après changement de droits et réponses tardives ; ne pas journaliser d'ID tiers. |
| Jetons | `TokenAuthenticator` vérifie le bearer ; le frontend futur est contractuellement en mémoire seule. Le registre de principaux comporte néanmoins les jetons en clair dans un fichier chargé au démarrage ; `serve_v1.py` masque actuellement la ligne de jeton de développement (`***`), contrairement à une ancienne description qui dit qu'il l'imprime.[5][6][7] | Aucun vrai secret dans dépôt, URL, stockage, capture, issue, console, logs d'application/proxy. Pour 169-C : identités de test distinctes, registre externe à accès limité et nettoyage prouvé ; ne pas compter sur le jeton dev généré et masqué pour un parcours opérateur. |
| Origine, Host et CSP | L'API n'accepte que `Host` loopback ; pas de CORS ; `OPTIONS` retourne 405. CSP actuelle : `default-src 'none'`, `script-src 'self'`, `connect-src 'self'`, `style-src 'unsafe-inline'` et aucune directive `font-src`. Le serveur expose son ancien `/` et `/app.js`, pas le build React ; celui-ci importe CSS et polices locales.[2][7][9] | **Blocage de déploiement à résoudre avant 169-D** : si ces en-têtes s'appliquent au build React, `style-src 'unsafe-inline'` n'autorise pas sa feuille externe, et les polices retombent sur `default-src 'none'` ; compatibilité non établie. Démontrer une même origine et une livraison d'assets conforme sans assouplissement ni réécriture Host/proxy non revue. Ne pas traiter Vite sur un port distinct comme preuve. |
| Isolation et échec fermé | Une réponse tardive de l'ancienne génération est ignorée ; une panne de transport ou un 200 invalide gèle la conversation dans la démo. Le serveur n'annule pas un tour abandonné.[3][4][15] | Tests avec plusieurs identités et fautes déterministes ; aucune fuite de texte/citation ni rejeu silencieux. L'état local ne prouve pas l'état serveur. |
| Données non fiables | `parseTurn` valide les champs, citation/URI ; l'UI rend l'URI comme texte. `404` et erreurs inconnues doivent rester neutres.[7][14] | Tester corps hostiles **fictifs** et sortie DOM textuelle, pas de lien actif ni HTML interprété ; pas de détails d'exception dans les alertes. |
| Secrets et supply chain | #164 demeure en brouillon. Son P2 ciblé sur clés inconnues a reçu une contre-revue favorable, mais `reason`/`comment` restent libres, clés JSON dupliquées et relecture humaine nécessaires ; le scanner ne prouve pas l'absence générale de secrets. Sur le `main` étudié, le scanner interne n'est pas une porte CI ; la PR #164 ajoute un test d'intégration à sa propre branche, sans effet sur `main` avant fusion autorisée.[10] | Qualification humaine de #164 et décision de fusion séparée. Vérifier dépendances, build, artefacts et journaux de 169-C/169-D ; ne pas donner une garantie générale de sécurité sur la seule CI. |
| Confidentialité du traitement | L'adresse loopback ne prouve pas que le générateur et les autres dépendances restent locaux ; `serve_v1.py` peut les configurer par environnement.[6][7] | Attester pour chaque banc d'essai les dépendances réellement activées et les flux sortants ; n'afficher aucune promesse « traitement local » sans preuve. |

OWASP rappelle que le stockage web (`localStorage`/`sessionStorage`) n'est pas adapté aux jetons et qu'une CSP est une défense en profondeur plutôt qu'une réparation d'une faille applicative. Ces recommandations soutiennent la décision mémoire seule et le contrôle de CSP, sans démontrer que l'application actuelle est déjà sécurisée.[12][13]

**Réserve explicite :** la CSP existante contient `style-src 'unsafe-inline'` ; ce rapport ne la qualifie pas de parfaite et ne la modifie pas. **Sous cette CSP**, la feuille CSS externe et les polices du build React ne sont pas autorisées ; reste à établir quelle topologie et quels en-têtes s'appliqueraient réellement au build. Changer les autorisations CSS/polices serait une évolution de politique : **interdite dans cette tranche**, à soumettre séparément à la revue v0.4.d et au propriétaire. Aucun proxy ni assouplissement implicite n'est présumé.[2][8][9]

## 5. Protocole proposé d'essais serveur isolés — 169-C, NON autorisé ici

Prévol à faire approuver *avant* tout démarrage : SHA et arbre des composants figés, environnement de test séparé, corpus synthétique non verrouillé, deux identités de tenants distincts **et deux utilisateurs d'un même tenant avec groupes/clearances distincts**, réseau et flux sortants inventoriés, stockage/registre des jetons hors dépôt, journalisation expurgée, collecte de preuves sans secret, état initial et nettoyage documentés. Vérifier où se termine l'origine web et comment les en-têtes de sécurité traversent l'éventuel hébergement ; aucune écriture dans le vrai corpus et aucune campagne G1.[2][3][5]

Banc d'essai déterministe, avec injection de panne *autour* de l'appel (avant réception, après traitement avant livraison du 200, pendant fermeture), **sans faux témoin qui prétend observer une requête qui n'est jamais partie**. Mesurer séparément requête envoyée, traitement serveur, réponse livrée, rang serveur et état client.[2][3] Cas minimaux fondés sur les frontières actuelles :

1. Premier tour valide, tour suivant et réponse multisource ; modes `documents`/`auto` seulement, identité et `turn_index` concordants ; variation des trois niveaux sans requête.[3][7]
2. Abstention métier `200`, panne `502` et erreur de transport : trois sorties différentes ; `retrieval_question: null` contre champ manquant ; citation/URI en texte.[4][14]
3. Perte du premier 200 avant ID, perte d'un suivi après commit, 200 invalide, `AbortError` inattendu, masquage et réponse tardive ; aucun rejeu, rang ni fermeture inventés.[3][4]
4. Fermeture `200 {"closed": true}`, perte de l'accusé, 200 de fermeture invalide et `409` pendant tour actif ; afficher les états confirmés/incertains sans confondre 404 avec « fermé ». Pour prouver une **vraie concurrence** ask/close, prévoir un banc concurrent dédié après autorisation : `serve_v1.py` utilise `wsgiref.make_server`, ce qui ne démontre pas à lui seul une simultanéité HTTP.[3][6]
5. Principal A puis B entre tenants **et dans un même tenant avec groupes/clearances différents**, ID inconnu/étranger, changement d'identité et droits ; mêmes messages 404 neutres, aucun état ni extrait de A à B. Distinguer la purge client lors du changement de jeton d'une **révocation dynamique du registre serveur** : le registre est chargé au démarrage ; si cette révocation est exigée, la concevoir et la tester dans une tranche distincte, pas en déduire une garantie des essais actuels.[3][5]
6. Limites de sessions/tours et `429`, redémarrage/éviction, erreurs et délais ; observer le coût de l'abandon sans promettre une récupération.[2][3]
7. Vérification des headers, CSP, Host et absence de CORS relâché sur tous les statuts, ainsi que l'absence de secrets dans journaux, captures, corps d'erreur et URL.[2][5]

Chaque cas doit produire un reçu horodaté liant code/fixture/identités **opaques** et observation client + serveur sans jeton ni contenu privé. Les fautes ne sont pas des preuves de qualité RAG : elles établissent seulement la sémantique du protocole. Les essais seront exécutés **uniquement** après validation du plan, de la sécurité et de la configuration du banc ; ce document n'est pas cette validation.[1][2][3]

## 6. Portes d'acceptation et de refus

**169-A accepté pour conception si :** table d'états et messages approuvés ; aucun chemin d'issue inconnue n'est présenté comme fermé/récupéré ; options A/B/C comparées ; perte du premier ID explicitement non réconciliable sans nouveau contrat ; politique par défaut de gel **après tout résultat dont le non-commit est inconnu**, y compris `200` invalide, `404` ambigu, `5xx` et fermeture refusée/incertaine ; le rejeu manuel reste interdit tant qu'une preuve et une décision explicite après 169-C ne l'autorisent pas. Le garde exigé doit être démontré à la frontière du futur transport, et non inféré du seul comportement de la démo ; aucune implémentation autorisée ici.[3][4][15]

**169-B accepté pour conception si :** frontières d'identité et de données cartographiées, menaces et limites ci-dessus approuvées, décision de topologie same-origin et traitement de l'incompatibilité CSP/assets planifiés sans assouplissement dans cette tranche. Revue statique ≠ homologation de sécurité.

**NO-GO pour 169-C** tant qu'il manque : accord distinct du propriétaire, environnement isolé attesté, identités/corpus de test couvrant aussi plusieurs droits d'un même tenant, gestion des secrets et logs, injection de panne mesurable, banc concurrent dédié si `409` simultané testé, révision de sécurité des dépendances et plan d'arrêt/nettoyage. **NO-GO pour 169-D** tant que 169-C n'a pas produit ses reçus, que le gel après issue inconnue est effectivement garanti à la frontière du transport (et non seulement dans `App.tsx`), que tout rejeu sans preuve de non-commit est interdit, que la réconciliation (ou l'abandon conservateur) n'est pas validée sur serveur, que les actifs et en-têtes mêmes-origine ne sont pas vérifiés, et que la revue v0.4.d n'autorise pas explicitement un transport navigateur. Pas de branchement HTTP « désactivé par défaut » dans 169-A/B.[1][4][7]

**Refus immédiat** si : fuite entre identités, existence d'un ID tiers déduite d'un 404, jeton dans un artefact, session abandonnée annoncée fermée, rejeu automatique, rang inventé, historique transféré, assets servis par contournement de Host/CSP/CORS, absence de reçu vérifiable, modification moteur/ACL/CSP/dataset non approuvée.

## 7. Chantiers parallèles et décisions réservées

#164 : continuer la qualification de la liste d'exemption et ses réserves résiduelles dans son worktree/PR ; ne pas fusionner sans accord explicite. #165 : revoir les 16 nouvelles captures, abstentions, erreurs, fils longs et petits écrans ; conserver 90/100 seulement comme note des douze anciennes captures examinées. Ces deux chantiers ne valent ni validation de 169-C ni feu vert HTTP.[10][11]

**Décisions demandées au propriétaire avant implémentation :** valider ou amender le contrat A (abandon conservateur), la carte de risques B et le protocole proposé C ; choisir ensuite explicitement si une vraie récupération serveur doit être spécifiée, et sur quel mécanisme. Aucune autorisation d'exécuter C ou D, de modifier le moteur, ou de fusionner la future PR documentaire n'est implicite dans ce rapport.

## Sources

[1] https://github.com/devicodeclaude-web/Rag-hermes-agent-/issues/169
[2] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/4d18537038cb87608c87d09906c739dedfa96dee/rag_hermes/http_api.py
[3] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/4d18537038cb87608c87d09906c739dedfa96dee/rag_hermes/conversation.py
[4] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/4d18537038cb87608c87d09906c739dedfa96dee/frontend/src/engine/session.ts
[5] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/4d18537038cb87608c87d09906c739dedfa96dee/rag_hermes/auth.py
[6] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/4d18537038cb87608c87d09906c739dedfa96dee/scripts/serve_v1.py
[7] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/4d18537038cb87608c87d09906c739dedfa96dee/docs/ui/V04A_CONTRAT.md
[8] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/4d18537038cb87608c87d09906c739dedfa96dee/frontend/index.html
[9] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/4d18537038cb87608c87d09906c739dedfa96dee/frontend/src/design-system/base.css
[10] https://github.com/devicodeclaude-web/Rag-hermes-agent-/pull/164
[11] https://github.com/devicodeclaude-web/Rag-hermes-agent-/issues/165
[12] https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html
[13] https://cheatsheetseries.owasp.org/cheatsheets/Content_Security_Policy_Cheat_Sheet.html
[14] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/4d18537038cb87608c87d09906c739dedfa96dee/frontend/src/engine/parseTurn.ts
[15] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/4d18537038cb87608c87d09906c739dedfa96dee/frontend/src/App.tsx
