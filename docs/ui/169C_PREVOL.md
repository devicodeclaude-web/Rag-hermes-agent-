# #169-C — Prévol du banc de validation isolé (proposition)

**Statut : NO-GO exécution jusqu'à une autorisation distincte du propriétaire.** Référence statique : `main` au SHA `23c042d8eb696fd5af37dc537400f4a7e8b9f417` (#173 fusionnée). Ce document prépare la preuve du contrat #169-A/B : il ne lance aucun serveur, aucune requête RAG, aucun transport HTTP navigateur, aucun GPU/G1 et ne modifie ni moteur, ni ACL, ni CSP/CORS, ni dataset verrouillé.[1]

## 1. Objet et frontière de preuve

La première tranche 169-C doit observer la vraie pile de service et le contrat de l'API avec corpus synthétique, sur CPU, puis éprouver les états « reçu valide », « abstention », « réponse perdue », « 200 invalide » et « fermeture incertaine » sans confondre observation serveur et supposition client. Le rapport #169-A/B approuve l'abandon conservateur côté client ; il ne garantit pas la fermeture ni une récupération d'un premier tour dont l'ID a été perdu.[1][4][5]

Trois preuves **différentes** devront porter des étiquettes différentes : (a) test unitaire/WSGI en processus sans socket ; (b) essai HTTP sur serveur loopback réellement démarré dans un banc isolé, **après autorisation** ; (c) essai navigateur 169-D, hors de ce périmètre et toujours interdit. Un `make_app` invoqué en processus n'est pas (b), et la CI de fixtures n'est ni (b) ni (c).[2][4][7]

Le serveur de référence crée ses sessions en mémoire, n'expose ni route de lecture d'état ni reçu d'opération ; son ID est émis dans le premier `200`. Ne fabriquer ni idempotence, ni endpoint de reprise dans cette tranche sans un nouveau GO moteur. **Reçu de preuve du banc ≠ reçu d'opération serveur** : le premier atteste un essai, le second n'existe pas dans ce protocole.[4][5]

## 2. Configuration isolée à attester avant exécution

| Précondition | Preuve exigée, sans secret | Refus si absent |
|---|---|---|
| Code et CPU | SHA exact du code et du banc, arbre de fusion, OS/versions Python et dépendances, CPU seulement, empreinte du corpus synthétique | Branche sale non inventoriée ; GPU ou G1 requis |
| Environnement | Processus non privilégié, répertoire éphémère à accès restreint hors dépôt, loopback seul, aucun accès sortant non inventorié ; arrêt et effacement vérifiables | Isolation réseau non démontrable ou stockage partagé avec données privées |
| Service | `RAG_QDRANT_URL` non défini : backend lexical en mémoire ; aucune configuration de générateur, reformulateur, chat, websearch, pièces jointes ni modèle distant ; conserver l'inventaire des noms/états activés, **jamais** les valeurs sensibles | Dépendance ou flux sortant imprévu ; service opaque ou modèle réel nécessaire |
| Identités | Registre `RAG_V1_PRINCIPALS_FILE` synthétique externe au dépôt : deux tenants et deux utilisateurs d'un même tenant avec groupes/clearances distincts ; jetons éphémères non exposés ; droits attendus documentés | Jeton de développement, compte réel, droit inconnu, secrets dans les reçus |
| Documents | Contenu inventé et non privé, identité/ACL explicitement variées ; injection uniquement dans l'instance temporaire de test ; aucune écriture dans `data/` ni Qdrant réel | Réemploi d'un dataset verrouillé ou besoin de réingestion réelle |
| Journalisation | Logs serveur/WSGI/proxy/shell expurgés ; artefacts privés chiffrés ou restreints hors dépôt, période de rétention et suppression définies ; contrôles négatifs de fuite | Token, ID de conversation brut, question ou citation sensible dans un artefact |

Ces choix ne sont pas des propriétés déjà constatées du banc. `build_service` prend le backend lexical en mémoire en l'absence de `RAG_QDRANT_URL` et n'instancie un générateur que si son URL est renseignée.[3]

Sans générateur, une réponse avec preuves peut être **extractive**, pas une preuve de qualité d'un LLM.[10]

Les générateurs auxiliaires sont opt-in via l'environnement ; le registre de jetons est chargé au démarrage et non révoqué dynamiquement par changement de fichier.[2][6]

Avant tout démarrage autorisé, figer une *allowlist* de variables d'environnement pertinentes et attester l'absence de `RAG_GENERATOR_*`, `RAG_CHAT_*`, `RAG_REFORMULATOR_*`, `RAG_WEBSEARCH_*`, `RAG_WEB_ANSWERER_*`, `RAG_ATTACHMENT_*`, `RAG_QDRANT_*` ; ne jamais publier leurs valeurs. Relever les ports et processus préexistants, l'impossibilité du trafic sortant et la capacité effective du sandbox ; si l'isolation annoncée n'est pas prouvée, **arrêt avant requête**.[2][3]

## 3. Périmètre exact des essais futurs (aucun exécuté ici)

Chaque ligne ci-dessous exige un témoin positif préalable, un scénario de faute déterministe et deux vues séparées, *serveur observé* et *client observé*. L'injection « réponse perdue après commit » doit intercepter la livraison **après** le traitement du service ; une requête qui n'est jamais partie ne fournit pas de preuve de commit. Un corps `200` invalidé par le banc démontre le comportement du client devant une faute injectée, **pas** que le serveur produit naturellement ce corps.[1][4][5]

| Cas | Observation requise | Attendu / limite |
|---|---|---|
| C01 valide | Premier puis second tour `documents`, ID, mode, rangs et provenance, sans corpus externe | `1`, puis `2`, même ID autorisé et réponse validée ; pas de score inventé |
| C02 abstention | `200` métier sans citation, puis `502` synthétique et panne de transport séparés | Abstention ≠ panne ; ne pas assimiler une fenêtre vide à une abstention |
| C03 premier accusé perdu | Traitement/commit attesté côté serveur, premier `200` supprimé côté client, ID absent | Abandon local ; session possiblement retenue ; récupération/fermeture impossibles avec ce contrat |
| C04 suivi perdu / 200 altéré | Rang serveur attesté, réponse non livrée ou malformée après traitement | Aucun rang, rejeu, envoi ou fermeture déduit ; nouvel espace sans historique transféré |
| C05 non-200 ambigus | `404` inconnu/étranger, `5xx`, `429`, `409` de fermeture ; statut et commit mesurés | Aucun rejeu déduit du statut seul ; `404` neutre, `409` non fermé ; budget/éviction observés, non promis |
| C06 fermeture | `200 {"closed": true}`, accusé perdu, faux 200, tentative sur tour actif | Fermé uniquement sur 200 valide reçu ; sinon incertain/refusé ; concurrence réelle seulement avec banc concurrent dédié |
| C07 identité | A/B de tenants distincts et utilisateurs du même tenant de droits distincts, réponse tardive/changement de jeton | Ni corps, citation, ID ni état d'un autre principal ; `404` neutre ; purge locale ≠ révocation serveur |
| C08 protections | En-têtes et Host sur succès/échec, journaux et artefacts, réponse non fiable en texte | Aucun affaiblissement CORS/CSP/ACL, aucune fuite de secrets ou de provenance inter-principal |

La suite existante `tests/test_conversation_api.py` couvre déjà des invariants en appelant `make_app` en processus, dont un refus de fermeture concurrente obtenu avec threads ; elle ne prouve pas une concurrence HTTP sur `wsgiref.make_server`, qui n'atteste pas ici une exécution parallèle. Les fautes autour de la livraison réelle, l'isolation du banc et les reçus ci-dessous restent à construire **après décision**.[2][7]

## 4. Instrumentation envisagée, à autoriser séparément

1. Un module de banc/test **hors `rag_hermes/`** instancie les dépendances mémoire et les identités synthétiques ; une sonde côté service note uniquement « requête acceptée / commit observé / rang / fermeture observée », avec ID opaque local non réversible. L'observation ne doit pas inférer un commit depuis le statut HTTP seulement.[4][5]
2. Un intercepteur côté livraison peut perdre, retarder ou corrompre *une* réponse ciblée après l'appel serveur ; son journal sépare « non envoyé », « envoyé sans commit », « commité non livré », « livré et rejeté ». Aucun rejeu automatique ou fermeture par hypothèse.[1][4]
3. Un banc HTTP loopback distinct, seulement si autorisé et réellement isolé, vérifierait les en-têtes et l'authentification avec client non navigateur. Pour un `409` authentiquement simultané, choisir un serveur de test concurrent dédié, limité au loopback et **sans remplacer silencieusement le serveur de référence** ; reporter deux résultats si les topologies diffèrent.[2][4][5]
4. Ne pas ajouter de transport navigateur, de route de statut/idempotence ou de patch moteur à la PR de prévol. Tout instrument nécessitant une modification du moteur ou de la sécurité est décrit puis soumis à autorisation séparée avant code.[1]

Ces quatre points décrivent des modifications **possibles du banc**, non un engagement de faisabilité sans essai. Les cas C04/C05 qui exigent un garde client à la frontière réutilisable ne sont pas prouvables par la seule démo : `EngineSession` marque `200` invalide et non-`200` en `settled`, tandis que `App.tsx` bloque certains cas seulement. Le raccordement 169-D reste NO-GO tant que cette garantie n'est pas conçue, implémentée et testée séparément.[1][8][9]

## 5. Format proposé du reçu de preuve et procédure d'arrêt

Un reçu **par cas** (JSON local hors dépôt), schéma versionné et vérifié avant consolidation : `schema_version`, `case_id`, `code_sha`, `bench_sha`, `utc_started_at`, `utc_ended_at`, `environment_fingerprint`, `fixture_sha256`, `principal_class` (classe opaque, pas de jeton/identifiant réel), `injection_phase`, `request_sent`, `server_commit_observed`, `server_turn_index_observed`, `response_delivered`, `client_state_observed`, `expected`, `actual`, `verdict`, `evidence_files_sha256`, `cleanup_verified`. `server_commit_observed` accepte `true`, `false` ou `unknown` ; **`unknown` n'est jamais converti en false**. Les hachages protègent l'intégrité de la collecte mais ne prouvent ni l'origine ni la justesse de l'instrumentation.[1][4][5]

Aucun champ ne conserve jeton, en-tête Authorization, ID brut de session, question, citation ou trace d'exception privée. Le reçu mentionne le mécanisme de preuve (hook service, WSGI, socket), la révision exacte de celui-ci et son niveau de preuve ; les témoins négatifs sans témoin positif sont invalides. Garder les artefacts uniquement dans l'espace isolé restreint, jamais dans `data/`, `docs/ui/` ou la PR.[1]

À l'arrêt : bloquer les nouvelles requêtes, terminer le processus autorisé et vérifier sa disparition/port fermé ; contrôler l'absence de trafic et fichiers résiduels, détruire jetons et corpus temporaires, vérifier les permissions et la suppression du répertoire d'essai, enregistrer `cleanup_verified` **seulement après contrôle**. Une panne de nettoyage, une fuite ou un processus survivant invalide le GO et impose une investigation avant tout autre essai.[1]

## 6. Portes décisionnelles

**GO pour exécuter 169-C uniquement après un nouvel accord explicite du propriétaire** sur le SHA du banc, le corpus fictif, les classes d'identité, la topologie réseau, les dépendances non activées, les hooks de fautes, le schéma de reçus, la protection des artefacts, le coût CPU/durée et le plan d'arrêt. Ce rapport n'est pas cet accord ; aujourd'hui aucun serveur réel, aucune requête RAG ni test 169-C n'a été exécuté.[1]

**Arrêt immédiat / NO-GO** si une dépendance sortante est active ou inconnue, un secret ou document privé entre dans le banc, une identité traverse la frontière ACL, un `404` divulgue la propriété, un `200` invalide/non-`200` est rejoué sans preuve, l'état inconnu est affiché comme fermé, l'instrumentation n'atteste pas son moment d'injection, la concurrence revendiquée ne l'est pas, le reçu est incomplet, ou le nettoyage n'est pas vérifié. Déclarer `non démontré` plutôt que `pass` si l'observation serveur n'est pas accessible.[1][4][5]

**169-D reste NO-GO** même si 169-C est ensuite autorisée : ses reçus doivent être examinés, le gel doit être garanti à la frontière d'intégration, la livraison même origine compatible Host/CSP/CSS/polices doit être approuvée séparément, #164 demeure une décision indépendante, et aucun transport HTTP navigateur n'est inclus ici.[1][8][9]

**Décision demandée :** approuver/amender ce prévol *documentaire* ; l'autorisation de créer le banc, de démarrer le serveur isolé, de modifier le moteur ou de raccorder le navigateur demandera une décision ultérieure, explicite et bornée.

## Sources

[1] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/23c042d8eb696fd5af37dc537400f4a7e8b9f417/docs/ui/169_ARCHITECTURE_SECURITE.md
[2] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/23c042d8eb696fd5af37dc537400f4a7e8b9f417/scripts/serve_v1.py
[3] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/23c042d8eb696fd5af37dc537400f4a7e8b9f417/rag_hermes/app_factory.py
[4] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/23c042d8eb696fd5af37dc537400f4a7e8b9f417/rag_hermes/http_api.py
[5] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/23c042d8eb696fd5af37dc537400f4a7e8b9f417/rag_hermes/conversation.py
[6] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/23c042d8eb696fd5af37dc537400f4a7e8b9f417/rag_hermes/auth.py
[7] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/23c042d8eb696fd5af37dc537400f4a7e8b9f417/tests/test_conversation_api.py
[8] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/23c042d8eb696fd5af37dc537400f4a7e8b9f417/frontend/src/engine/session.ts
[9] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/23c042d8eb696fd5af37dc537400f4a7e8b9f417/frontend/src/App.tsx
[10] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/23c042d8eb696fd5af37dc537400f4a7e8b9f417/rag_hermes/answering.py
