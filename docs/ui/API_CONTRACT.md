# API_CONTRACT.md — frontière frontend ↔ backend

**État : proposition. Aucun endpoint n'est appelé par le frontend.** Ce document
confronte le contrat proposé par le kit aux interfaces *réellement observées*
dans le dépôt, à `main` (`a85f639`).

> **Relu à `7578c49` dans la tranche v0.4.a.** Les affirmations ci-dessous
> restent vraies, à une exception près : `/api/documents` rend désormais
> `502 backend_error` sur `ImportEvidenceError`. Ce document reste cependant
> **incomplet** — il ne dit ni que `mode` est obligatoire, ni qu'il est immuable
> par conversation, ni qu'aucune capacité n'est découvrable, ni qu'il n'existe
> aucune annulation serveur ni aucun en-tête CORS. La taxonomie d'erreurs
> complète, les écarts et les points à arbitrer sont dans
> **`V04A_CONTRAT.md`**, qui fait foi pour la tranche v0.4.

## 1. Interfaces réellement attestées

Source : `rag_hermes/http_api.py`, `rag_hermes/conversation.py`,
`rag_hermes/openai_shim.py`, `docs/conversation-prototype-cpu.md`.

| Route | Méthode | Notes |
|---|---|---|
| `/` | GET | UI V1 locale (HTML Python) |
| `/app.js` | GET | JS de la V1 |
| `/api/documents` | POST | import ; `tenant_id`/`owner_id` **dérivés du jeton**, jamais du corps |
| `/api/questions` | POST | question hors session |
| `/api/conversations` | POST | tour de conversation |
| `/api/conversations/close` | POST | fermeture de session |
| `/v1/chat/completions` | POST | joint OpenAI-compatible, sans session, `stream` refusé |
| `/api/attachments`, `/api/attachments/delete` | POST | **seulement** si un lecteur est configuré |
| `/api/writes`, `/api/writes/approve`, `/api/writes/reject` | POST | **seulement** si un exécuteur est injecté en code |

Invariants observés :

- Authentification `Authorization: Bearer …` obligatoire ; `401` sans détail.
- Hôte limité au loopback ; `Content-Type: application/json` exigé ; corps
  plafonné à 1 Mo ; CSP stricte `default-src 'none'; script-src 'self'`.
- Réponse de conversation : `conversation_id`, `mode`, `turn_index`,
  `resolved_mode`, `retrieval_question`, `response.{answer, abstained,
  citations}`, `web_sources` en mode `websearch`.
- Modes : `documents`, `auto`, `general`, `attachment`, `websearch`. `auto` est
  documents-first ; le repli en chat général exige `allow_general_fallback` ET
  un backend configuré.

## 2. Ce que le frontend DEVRA respecter (tranches futures)

- Afficher **`resolved_mode`**, jamais le mode demandé.
- Distinguer trois natures de réponse : citation documentaire, source web non
  vérifiée, réponse sans source. Ne jamais les confondre visuellement.
- `abstained: true` ≠ erreur HTTP. Une `5xx` est une panne, affichée comme
  telle.
- Ne jamais persister le jeton (pas de `localStorage`, pas de cookie écrit par
  le frontend) ; le changement d'identité annule les requêtes en vol et efface
  l'écran.
- Aucun accès direct à Qdrant, aucun secret fournisseur dans le bundle.
- Le frontend n'est **jamais** une autorité de sécurité : identité, ACL,
  visibilité des sources et modes autorisés sont décidés par le serveur.

## 3. Ce qui n'existe pas et ne doit pas être simulé comme réel

Bibliothèque de documents, historique persistant, catalogue de modèles,
attestation de confidentialité « locale », projets/espaces de travail,
streaming. Aucune route ne les expose aujourd'hui.

## 4. Contrat interne de UI-001

```ts
type DemoReply =
  | { kind: 'answer'; text: string; sources: DemoSource[] }
  | { kind: 'abstention'; text: string; sources: [] };

interface ConversationAdapter {
  ask(input: { question: string; scenario: DemoScenario; signal?: AbortSignal }): Promise<DemoReply>;
}
```

Seule implémentation livrée : `createMockConversationService()`, déterministe,
hors réseau, dont les contenus portent la mention « démonstration » / « fictive ».
Un futur `HttpConversationAdapter` implémentera la même interface ; sa création
fera l'objet d'une tranche et d'une revue de sécurité distinctes.

## 5. Points à arbitrer avant branchement

1. Origine et CSP : le frontend buildé devra être servi en même origine ou via
   un proxy explicite ; la CSP actuelle interdit les scripts externes. Toute
   modification de `rag_hermes/http_api.py` sort du périmètre UI et exige une
   revue de sécurité.
2. Transport du jeton : saisie en mémoire seulement, jamais écrit sur disque.
3. Streaming : non supporté par le joint OpenAI ; ne rien promettre à l'écran.
4. Sessions : budget serveur limité (128 au total, 8 par principal, 8 tours) ;
   l'UI devra fermer proprement et gérer `429`.
