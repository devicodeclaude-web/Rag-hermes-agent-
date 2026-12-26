# V04A_CONTRAT.md — rapport de conception v0.4.a

**Analyse en lecture seule du moteur réel. Aucune implémentation.** Aucun fichier
de `rag_hermes/` n'a été modifié ; aucune requête réseau n'a été émise ; aucun
endpoint n'est appelé par le frontend.

Référence analysée : `main` au commit `7578c49`, fichiers
`rag_hermes/http_api.py`, `conversation.py`, `answering.py`, `auth.py`,
`openai_shim.py`, `service.py`. Le contrat `docs/ui/API_CONTRACT.md` avait été
écrit à `a85f639` ; ce rapport le confronte à l'état actuel.

**Statut : contrat consolidé.** La première version présentait cinq points
ouverts ; ils ont été **arbitrés le 26 décembre 2026** et figurent en section 6
sous les références **ADR-01 à ADR-05**, suivies de six exigences de
durcissement en section 6 bis. Ces décisions sont contraignantes pour la tranche
d'implémentation sur fixtures.

---

## 1. Ce que le contrat affirmait et qui reste vrai

Vérifié ligne à ligne dans le code à `7578c49` :

- Routes exposées inchangées : `/`, `/app.js` en GET ; `/api/documents`,
  `/api/questions`, `/api/conversations`, `/api/conversations/close`,
  `/v1/chat/completions` en POST ; `/api/attachments{,/delete}` et
  `/api/writes{,/approve,/reject}` seulement si leurs dépendances sont injectées.
- `Authorization: Bearer` obligatoire, `401` sans détail, en-tête
  `WWW-Authenticate: Bearer`.
- Hôte restreint au loopback, `Content-Type: application/json` exigé, corps
  plafonné à 1 000 000 octets, CSP stricte, en-têtes de sécurité sur **toutes**
  les réponses.
- Forme de réponse conversationnelle : `conversation_id`, `mode`, `turn_index`,
  `response.{answer, abstained, citations}`, `retrieval_question`,
  `resolved_mode`, `web_sources`.
- Cinq modes : `documents`, `auto`, `general`, `attachment`, `websearch`.
  `auto` est documents-first ; le repli en chat général exige
  `allow_general_fallback` **et** un générateur configuré.
- Budgets de session : 128 au total, 8 par principal, 8 tours.
- Streaming refusé par le joint OpenAI.
- `tenant_id` et `owner_id` sont dérivés du jeton, jamais du corps.

## 2. Ce qui a changé depuis l'écriture du contrat

Un seul changement de surface, dans `http_api.py` :

- **`ImportEvidenceError` → `502 {"error": "backend_error"}`** sur
  `/api/documents`. Le découpeur configuré contredisant le document source est
  une panne de composant serveur, pas une requête client invalide. Sans cette
  clause, elle tombait dans la famille `ValueError` et était rendue `400`,
  c'est-à-dire imputée à tort au client.

`service.py` a évolué (137 lignes) sans changer la signature publique de
`answer()` ni de `import_document()` ni la forme de `ImportResult`
(`document_id`, `chunk_count`).

## 3. Écarts : ce que le moteur impose et que le contrat ne dit pas

Ce sont les constats qui changeraient la conception du frontend s'ils étaient
découverts après implémentation.

### 3.1 `mode` est obligatoire et sans valeur par défaut

`payload["mode"]` est lu sans `.get()` : un corps sans `mode` lève `KeyError` et
sort en `400 invalid_request`. Le frontend doit **toujours** envoyer un mode
explicite ; il n'existe pas de comportement implicite.

### 3.2 Le mode est immuable pour la durée d'une conversation

`if session.mode != mode: raise ValueError("conversation mode cannot change")`
→ `400`. Changer de mode **exige une nouvelle conversation**, donc la perte du
fil courant côté serveur. Une bascule de mode en cours de conversation ne peut
pas être offerte sans décider explicitement du sort de l'historique affiché.

### 3.3 Les modes disponibles ne sont pas découvrables

`general` exige un `general_generator`, `attachment` exige à la fois un store et
un lecteur, `websearch` exige à la fois une recherche et un rédacteur. Il
n'existe **aucun endpoint de capacité, de santé ou de catalogue de modèles** :
`git grep` sur `rag_hermes/` ne trouve ni `/health`, ni `/capabilities`, ni
`/v1/models`.

Pis : dans le serveur réellement livré, `scripts/serve_v1.py`, ces dépendances
sont construites **à partir de variables d'environnement au lancement**
(`RAG_CHAT_*`, `RAG_REFORMULATOR_*`, `RAG_ATTACHMENT_*`, `RAG_WEBSEARCH_*` +
`RAG_WEB_ANSWERER_*`) et valent `None` par défaut. Par conséquent, sur un
déploiement par défaut :

- seuls `documents` et `auto` répondent ; `general`, `attachment` et
  `websearch` sortent en `400 invalid_request` ;
- `auto` ne peut **pas** se replier en chat général, même avec
  `allow_general_fallback: true`, faute de générateur ;
- les routes de pièces jointes renvoient `404` ;
- `write_executor` n'est jamais passé : les routes d'écriture sont
  **toujours** absentes de ce serveur.

**Conséquence :** proposer à l'écran un mode indisponible est une promesse que
le serveur refusera, et cette disponibilité change d'un déploiement à l'autre
sans que le frontend puisse la lire. Point d'arbitrage 6.2.

### 3.4 Une fenêtre de candidats vide n'est **pas** une abstention

`answer_from_evidence` lève `GenerationError` → `502` quand l'évidence est vide,
avec ce commentaire explicite dans le code : « SERVER-side invariant breach, not
a bad client request ». L'abstention est au contraire un `200` portant
`abstained: true`.

La distinction demandée par la contre-revue est donc plus fine qu'un simple
« abstention ≠ erreur réseau » : il existe **trois** situations à ne jamais
confondre à l'écran.

| Situation | Transport | Nature | Affichage attendu |
|---|---|---|---|
| Le moteur n'a pas trouvé de quoi répondre | `200`, `abstained: true` | résultat métier | abstention, ton neutre, pas d'alerte |
| Le pipeline n'a produit aucune évidence | `502 generation_failed` | panne serveur | erreur, `role="alert"` |
| Le réseau ou le serveur est injoignable | échec `fetch`, `5xx` | panne technique | erreur, `role="alert"` |

### 3.5 Taxonomie d'erreurs complète, relevée dans le code

| Statut | Corps | Déclencheur | Nature |
|---|---|---|---|
| `400` | `invalid_host` | en-tête `Host` hors loopback | configuration |
| `400` | `invalid_request` | `KeyError`/`TypeError`/`ValueError`/JSON invalide | client |
| `400` | `invalid_attachment` / `invalid_write` | pièce jointe ou écriture invalide | client |
| `401` | `unauthorized` | jeton absent ou inconnu | autorisation |
| `403` | `forbidden` | `PermissionError` (ACL) | autorisation |
| `404` | `not_found` | route inconnue, **ou** conversation/pièce jointe/écriture inconnue **ou appartenant à un autre principal** | ambigu, délibérément |
| `405` | `method_not_allowed` | méthode ≠ POST, en-tête `Allow` fourni | client |
| `409` | `conversation_busy` | fermeture pendant un tour actif | concurrence |
| `409` | `write_already_resolved` | écriture déjà tranchée | concurrence |
| `413` | `payload_too_large` | corps > 1 Mo | client |
| `415` | `unsupported_media_type` | `Content-Type` ≠ JSON | client |
| `429` | `conversation_limit` / `attachment_limit` / `write_limit` | budget épuisé | capacité |
| `500` | `internal_error` | panne imprévue, muette | serveur |
| `502` | `generation_failed` | `GenerationError` | serveur |
| `502` | `backend_error` | budget de reranker dépassé, évidence d'import incohérente | serveur |
| `502` | `write_failed` | exécution d'écriture échouée | serveur |
| `503` | `canonical_index_unavailable` | index périmé ou preuve canonique incohérente | serveur |
| `503` | `document_write_busy` | verrou d'écriture, en-tête `Retry-After: 1` | concurrence |

Deux pièges déjà traités côté serveur, à ne pas défaire côté client :

- `CanonicalAclError` **hérite de `PermissionError`** et est interceptée avant :
  c'est un index indisponible (`503`), pas un principal refusé (`403`).
- `RerankerBudgetExceeded` **hérite de `ValueError`** et est interceptée avant :
  c'est une décision serveur (`502`), pas une requête client invalide.

### 3.6 `404` est volontairement ambigu

`ConversationNotFound` est documenté « Identifiant inconnu **OU** appartenant à
un autre principal ». Le frontend ne doit donc **jamais** écrire « cette
conversation n'existe pas » : il révélerait, par différence, l'existence d'un
identifiant appartenant à autrui. Formulation neutre exigée.

### 3.7 Aucune annulation côté serveur

Il n'existe aucune route d'annulation. Un `AbortSignal` abandonne la **réponse**
côté client ; le tour continue côté serveur, s'ajoute à `session.questions`
— donc **consomme un des 8 tours** — et maintient `session.active` jusqu'à sa
fin. Conséquences mesurables depuis le code :

- un `close` envoyé pendant un tour abandonné renvoie `409 conversation_busy` ;
- une réponse tardive arrive après l'abandon et doit être ignorée côté client
  par génération, comme le fait déjà `App.tsx` pour la simulation.

L'interface ne peut donc pas promettre « annulé » : au mieux « abandonné à
l'affichage ». Point d'arbitrage 6.4.

### 3.8 Aucune persistance, aucun historique

Les sessions vivent dans la mémoire du processus. Elles sont évincées quand le
budget presse, après **au moins 60 secondes d'inactivité**. Aucune route ne
relit une conversation passée. Un rechargement de page perd le fil : l'interface
ne doit pas afficher d'historique comme s'il était durable.

### 3.9 Forme exacte d'une citation

`{document_id, chunk_id, source_uri, quote}`. **Aucun score, aucun rang, aucune
page, aucune mesure de confiance.** Toute pastille de fiabilité serait une
invention. L'ordre est celui de première citation, dédupliqué.

Les réponses `general`, `attachment` et `websearch` portent **zéro citation par
construction**, et un marqueur `[Sn]` forgé dans leur texte est rejeté en
`GenerationError`. `web_sources` ne contient que `{title, url}` et **n'est pas**
une citation documentaire.

### 3.10 `retrieval_question` révèle une reformulation

Non nul uniquement quand la question réellement envoyée à la recherche diffère
du tour de l'utilisateur. Le code le qualifie de « keeps the reformulation
visible, never hidden » : l'interface doit donc l'afficher, pas l'avaler.

### 3.11 `/api/questions` ne dit pas ce qui a produit la réponse

Cette route renvoie l'`AnswerResponse` nue — `answer`, `abstained`, `citations`
— **sans** `resolved_mode` ni `retrieval_question`. Le contrat impose d'afficher
`resolved_mode` ; cette route ne le permet pas. Le frontend devra donc utiliser
`/api/conversations`, même pour un tour unique.

### 3.12 Le joint OpenAI est une voie différente, pas un repli

`/v1/chat/completions` est **sans session**, n'accepte que trois modes via le
nom de modèle (`rag-documents`, `rag-auto`, `rag-general`), ignore les messages
antérieurs et refuse `stream`. Ses citations voyagent dans un objet `rag`
séparé, jamais dans le texte. Un modèle inconnu retombe silencieusement sur
`rag-documents`.

## 4. Ce qui n'existe pas et ne doit pas être simulé comme réel

Confirmé par absence de route à `7578c49` : bibliothèque de documents,
historique persistant, catalogue de modèles, attestation de confidentialité
« locale », espaces de travail, streaming, annulation, rafraîchissement de
jeton, découverte de capacités, pagination, recherche dans l'historique.

## 5. Contrat proposé pour le frontend — **proposition, non implémentée**

Aucun de ces types n'est écrit dans `frontend/src/`. Ils sont soumis à
validation.

```ts
/** Résultat métier : le moteur a répondu, ou s'est abstenu. Jamais une panne. */
type EngineOutcome =
  | { kind: 'answer'; text: string; citations: Citation[]; webSources: WebSource[] }
  | { kind: 'abstention'; text: string };

/** Panne : disjointe d'EngineOutcome par le TYPE, pas par convention. */
type EngineFailure =
  | { kind: 'unauthorized' }                    // 401
  | { kind: 'forbidden' }                       // 403
  | { kind: 'unknown-or-foreign' }              // 404, formulation neutre imposée
  | { kind: 'busy' }                            // 409
  | { kind: 'capacity'; scope: 'conversation' | 'attachment' | 'write' } // 429
  | { kind: 'rejected'; reason: string }        // 400 / 413 / 415
  | { kind: 'backend' }                         // 500 / 502
  | { kind: 'unavailable'; retryAfterMs?: number } // 503
  | { kind: 'transport' }                       // fetch en échec, hors ligne
  | { kind: 'protocol'; field: string };        // 200 au corps non conforme (6bis.2)

/**
 * Frontière de validation : le typage disparaît à la compilation (6bis.1).
 * Un corps non conforme sort en { kind: 'protocol' }, jamais en valeur par
 * défaut silencieuse. `quote` et `sourceUri` restent des données NON FIABLES,
 * rendues comme texte (6bis.5).
 */
declare function parseTurn(body: unknown): TurnResult | EngineFailure;

type Citation = { documentId: string; chunkId: string; sourceUri: string; quote: string };
type WebSource = { title: string; url: string };

type TurnResult = {
  conversationId: string;
  turnIndex: number;
  requestedMode: EngineMode;
  resolvedMode: EngineMode;          // affiché ; jamais le mode demandé
  retrievalQuestion: string | null;  // non nul = reformulation, à montrer
  outcome: EngineOutcome;
};
```

Cinq invariants que le typage et la validation doivent rendre impossibles à
violer :

1. `EngineOutcome` et `EngineFailure` sont **disjoints** : une panne ne peut pas
   être rendue comme une abstention par simple oubli d'un `if`.
2. `citations` n'est jamais non vide pour une abstention.
3. `resolvedMode` est requis : il n'existe pas de chemin où l'interface affiche
   le mode demandé.
4. Aucun `TurnResult` ne sort de l'adaptateur sans être passé par `parseTurn` :
   un corps non conforme devient `{ kind: 'protocol' }` (6bis.1, 6bis.2).
5. `retrievalQuestion`, quand il est non nul, est consultable dans **les trois**
   niveaux de présentation — jamais réservé à Expert (ADR-05, 6bis).

Tests contractuels à couvrir, sur fixtures uniquement, **hors réseau** :

- une fixture par ligne du tableau §3.5 (18 statuts) ;
- les trois lignes du tableau §3.4 : abstention métier, panne de pipeline,
  panne de transport ;
- **réponses malformées** : champ manquant, mauvais type, `citations` non vide
  sur une abstention, `resolved_mode` absent → `{ kind: 'protocol' }` ;
- **changement d'identité** : purge de l'état et invalidation des opérations
  en cours (ADR-03) ;
- **réponses tardives** : une réponse qui revient après un masquage ou après un
  changement d'identité n'est jamais rendue, et n'est jamais rejouée (ADR-04) ;
- **transitions de conversation** : changement de mode moteur ouvrant une
  nouvelle conversation, anciens tours conservés et marqués, fermeture non
  déclarée sans confirmation (ADR-05) ;
- **`404` neutre** : le libellé affiché ne distingue pas inconnu d'autrui.

Aucune fixture ne contient de valeur secrète réelle (ADR-03).

## 6. Décisions d'architecture rendues — ADR-01 à ADR-05

Les cinq points ouverts par la première version de ce rapport ont été arbitrés
le 26 décembre 2026. Ils sont **rendus**, non proposés. Chaque décision est
suivie de ce qu'elle impose au frontend et de ce qu'elle continue d'interdire.

### ADR-01 — Origine : même origine pour la première intégration web

**Décision.** L'intégration web se fera en **même origine**. Les protections
actuelles du moteur sont préservées telles quelles. La solution de déploiement
et la frontière de sécurité seront validées en **v0.4.d**. **Aucun transport
HTTP réel dans cette tranche.**

**Pourquoi c'est contraignant** — trois barrières se cumulent dans le code :
`_TRUSTED_HOST_RE` n'accepte que `localhost`, `127.0.0.1` ou `[::1]` avec port
optionnel ; la CSP est `default-src 'none'; connect-src 'self'` ; **aucun
en-tête CORS n'est émis** et un pré-vol `OPTIONS` reçoit `405`. Un appel
navigateur cross-origin est donc impossible, pas seulement déconseillé.

**Conséquences.** Le serveur Vite ne peut pas appeler le moteur ; aucune
configuration de développement ne doit laisser croire le contraire. L'adaptateur
ne porte **aucune URL absolue** : la cible est relative à l'origine servie.

**Interdit.** Assouplir CORS ou la CSP, modifier `rag_hermes/http_api.py`,
contourner le filtre d'hôte par un proxy non revu.

### ADR-02 — Capacités : conservateur, puis découverte attestée

**Décision.** Seuls les modes moteur `documents` et `auto` sont représentés dans
les fixtures. **Aucune disponibilité réelle non attestée n'est présentée.** Une
tranche **moteur** distincte formalisera plus tard la découverte des capacités.
`auto` **n'est pas** un mode hybride universel.

**Conséquences.** `general`, `attachment`, `websearch`, les actions d'écriture et
le streaming sont déclarés « non exposés » à l'écran, jamais « indisponibles
pour le moment », formule qui promettrait une arrivée. L'interface ne déduit
jamais qu'une capacité existe du seul fait que son nom figure dans le code du
moteur.

**Interdit.** Sonder le serveur pour deviner une capacité ; afficher un mode que
le déploiement courant ne garantit pas ; présenter `auto` comme « hybride ».

### ADR-03 — Identité et jeton : en mémoire, écran dédié, purge au changement

**Décision.** Un **écran de connexion locale**, distinct du composer, est prévu
pour le futur prototype connecté, avec un état explicite quand l'identité n'est
pas configurée. Le jeton reste **strictement en mémoire** : jamais dans le
stockage navigateur, jamais dans une URL, jamais dans un journal, une capture ou
un rapport de diagnostic. Un changement d'identité **purge l'état**, invalide
les opérations précédentes et **rejette les réponses tardives** de l'ancienne
identité. **Aucune saisie de véritable secret dans les fixtures.**

**Conséquences.** Le rejet des réponses tardives se fait par **génération**,
comme le fait déjà `App.tsx` pour la simulation : une réponse qui revient après
un changement d'identité est abandonnée sans être rendue. Les fixtures emploient
des valeurs manifestement factices et étiquetées.

**Interdit.** `localStorage`, `sessionStorage`, cookie écrit par le frontend,
jeton en paramètre d'URL, jeton recopié dans un message d'erreur ou une capture.
Ce palier est **provisoire** : une vraie gestion du cycle de vie des sessions et
des identifiants reste requise avant commercialisation.

### ADR-04 — Annulation : « Masquer la réponse », sans mensonge

**Décision.** Le libellé retenu est **« Masquer la réponse »**. L'interface ne
prétend **jamais** que le calcul serveur est annulé. Trois états restent
distincts : abandon de l'affichage, traitement serveur potentiellement actif,
fermeture confirmée. **Aucun rejeu automatique** d'une opération dont l'issue
serveur est incertaine.

**Conséquences.** Masquer une réponse ne libère pas la conversation : le tour
consomme quand même un des huit tours, et une fermeture pendant ce temps renvoie
`409`. La commande de fermeture reste donc indisponible tant qu'un tour est
actif, et son indisponibilité est expliquée. Une vraie annulation serveur sera
un chantier **moteur** ultérieur.

**Interdit.** Écrire « annulé » ; relancer automatiquement un tour masqué ;
déclarer la conversation libre avant confirmation.

### ADR-05 — Changement de mode : présentation ≠ conversation moteur

**Décision.** Essentiel, Professionnel et Expert modifient **uniquement la
présentation** : aucun changement de requête, de session, de budget ni de
modèle. Un changement de **mode moteur** exige une **nouvelle conversation**.
Les anciens tours sont conservés **temporairement en mémoire**, avec séparation
explicite des contextes. L'ancien contexte n'est **pas** transféré
automatiquement. Une session n'est **pas** déclarée fermée sans confirmation.

| Changement | Conséquence |
|---|---|
| Essentiel → Professionnel | même conversation, même requête |
| Professionnel → Expert | même conversation, même requête |
| `documents` → `auto` | **nouvelle** conversation moteur |
| `auto` → `documents` | **nouvelle** conversation moteur |
| changement d'identité | effacement du fil (ADR-03) |
| rechargement de page | historique **non garanti** (§3.8) |

**Conséquences.** L'utilisateur ne perd pas brutalement ses réponses en changeant
de mode moteur : les tours précédents restent visibles, marqués comme
appartenant à un contexte antérieur, et l'interface indique que le nouveau
contexte ne les reprend pas.

**Interdit.** Faire correspondre les trois niveaux à `documents`/`auto`/`general`
ou à un budget de calcul ; recopier silencieusement l'historique dans la nouvelle
conversation ; afficher « session fermée » sans réponse `200` de
`/api/conversations/close`.

## 6 bis. Durcissement du contrat

Six exigences complémentaires, rendues le même jour.

### 6bis.1 Validation à l'exécution, pas seulement au typage

Le typage TypeScript ne garantit **rien** sur une réponse HTTP réelle : il
disparaît à la compilation. L'adaptateur doit **valider la forme reçue à
l'exécution**, à sa frontière, avant de produire un `TurnResult`. Tout champ
manquant, de mauvais type ou hors domaine est un échec, jamais une valeur
« par défaut » silencieuse.

### 6bis.2 Erreur de protocole distincte

Une réponse `200` dont le corps ne respecte pas le contrat n'est ni une
abstention, ni une panne de transport, ni une erreur serveur déclarée : c'est une
**erreur de protocole**, portée par son propre variant `{ kind: 'protocol' }`.
Elle doit être visible comme telle, pas maquillée en panne générique.

### 6bis.3 Trois natures de défaillance, strictement séparées

Reprise du tableau §3.4, désormais contractuelle : abstention métier
(`200` + `abstained: true`), panne de pipeline (`502`), panne de transport
(`fetch` en échec). Aucun chemin de code ne doit pouvoir les confondre, et le
typage les rend disjointes.

### 6bis.4 Neutralité des messages `404`

`404` signifie « inconnu **ou** appartenant à autrui » (§3.6). Le libellé affiché
reste neutre — « cette conversation n'est pas accessible » — jamais « n'existe
pas », qui révélerait par différence l'existence d'un identifiant d'autrui.

### 6bis.5 Citations, extraits et URI sont des données non fiables

`quote` est du contenu documentaire, `source_uri` une chaîne fournie par le
serveur : tous deux sont rendus comme **texte**, jamais comme HTML, jamais
comme lien cliquable sans validation de schéma. Le moteur rejette déjà un `[Sn]`
forgé dans une source (§3.9) ; le frontend ne doit pas réintroduire la faille en
interprétant ces champs.

### 6bis.6 Confidentialité : ne jamais déduire « traitement local »

Une adresse de serveur en `127.0.0.1` ne prouve **rien** sur le lieu du
traitement : le moteur peut appeler un fournisseur distant
(`RAG_CHAT_BASE_URL`, `RAG_WEBSEARCH_*`…). L'interface ne doit donc jamais
afficher « traitement local » ni aucune garantie de confidentialité qui ne soit
attestée par le serveur. Aucune route ne l'atteste aujourd'hui.

## 7. Modes adaptatifs — cadrage, pas d'implémentation

Conformément à la contre-revue : **Essentiel, Professionnel et Expert sont trois
niveaux de présentation d'une même réponse.** Ils ne sont ni des profils de
recherche, ni des niveaux de puissance du modèle, ni des modes moteur.

Règle à tenir : la requête envoyée au moteur est **identique** dans les trois
modes. Seule change la quantité d'information affichée à partir de la **même**
réponse. En particulier, les trois modes ne doivent jamais être mis en
correspondance avec `documents` / `auto` / `general`, ni avec un quelconque
budget de calcul, sans attestation backend — laquelle n'existe pas aujourd'hui.

| Niveau | Montre | Ne montre pas |
|---|---|---|
| Essentiel | réponse, citations numérotées, **reformulation consultable** | mode résolu en permanence |
| Professionnel | + mode résolu, sources ouvrables | traces internes |
| Expert | + `chunk_id`, `document_id`, limites connues | toujours aucun score inventé |

Deux règles tenues dans les trois niveaux :

- **La reformulation reste consultable partout.** `retrieval_question`, quand il
  est non nul, signale que la question réellement recherchée diffère de celle
  posée. Le masquer en Essentiel reviendrait à cacher à l'utilisateur le moins
  averti ce que le moteur a réellement cherché. Il peut être replié, jamais
  supprimé.
- **Aucun score de confiance**, à aucun niveau : le moteur n'en expose aucun
  (§3.9), et Expert n'a pas le droit d'en inventer un pour « faire expert ».

Conformément à ADR-05, passer d'un niveau à l'autre ne change **ni la requête,
ni la session, ni le budget, ni le modèle** : c'est un changement d'affichage
sur une réponse déjà reçue.

## 8. Suite : tranche d'implémentation sur fixtures

Après validation de ce contrat consolidé, la tranche suivante implémente
**exclusivement sur fixtures** : types, `parseTurn` et sa validation à
l'exécution, les trois natures de défaillance, et les tests contractuels
énumérés en §5. **Aucun adaptateur HTTP réel**, aucune requête réseau,
aucune modification du moteur. L'écran de connexion locale (ADR-03) et la
commande « Masquer la réponse » (ADR-04) relèvent de cette tranche ou de la
suivante, sur simulation.

## 9. Limites de cette analyse

- Analyse **statique**. Aucun serveur n'a été démarré, aucune requête émise :
  les comportements décrits sont lus dans le code, pas observés en exécution.
- Les budgets (128 / 8 / 8) et le délai d'éviction (60 s) sont les **valeurs par
  défaut** de `ConversationService` ; un déploiement peut les changer à la
  construction.
- Les routes de pièces jointes et d'écriture dépendent d'injections non
  observables depuis le frontend ; les constats de §3.3 valent pour
  `scripts/serve_v1.py`, le seul appelant de `make_app` dans le dépôt. Un autre
  hôte WSGI pourrait injecter d'autres dépendances.
- Les en-têtes CORS, les routes de capacité et les routes `/health` ont été
  cherchés par `git grep` sur tout `rag_hermes/` : absents. C'est une preuve
  d'absence dans le code source, pas dans un éventuel reverse-proxy déployé
  devant le moteur.
- Aucune mesure de latence, de qualité de réponse ou de fiabilité n'est
  rapportée ici : ce rapport ne traite que la forme du contrat.
