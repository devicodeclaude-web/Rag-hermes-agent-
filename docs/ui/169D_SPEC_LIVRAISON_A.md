# #169-D — Spécification de livraison, option A (service statique borné, même origine)

**Statut : spécification à valider. Aucune implémentation, aucun build servi, aucune modification de la politique de sécurité n'est autorisée par ce document.** Elle donne suite à la décision du propriétaire retenant l'option A de l'étude #175, et doit rester compatible avec les portes de #169.[10][9]

Référence statique : `main` au SHA `23c042d8eb696fd5af37dc537400f4a7e8b9f417`. Le bundle émis n'étant pas suivi par git, toute affirmation sur sa forme reste **à vérifier** au moment de l'implémentation.[13]

## 1. Invariants imposés par le propriétaire

Polices Noto locales conservées ; thèmes Obsidian et Porcelain conservés ; identité Quiet Intelligence conservée ; protections d'hôte, absence de CORS et ACL conservées ; séparation stricte entre actifs statiques et opérations authentifiées. Aucune de ces propriétés ne doit être affaiblie pour simplifier la livraison.[9]

Les thèmes reposent sur un attribut `data-theme` posé sur l'élément racine et sur des variables CSS, non sur des attributs `style` en ligne ; aucun attribut `style={…}` n'existe aujourd'hui dans les composants.[8][4] Cette propriété est **structurante** pour la politique visée : elle rend `style-src 'self'` envisageable sans autorisation d'inline.[11]

## 2. Deux familles de réponses, une seule origine

| Famille | Méthodes | Authentification | État de session | Corps |
|---|---|---|---|---|
| Actifs statiques (HTML d'entrée, JS, CSS, polices, images du build) | `GET` seulement, sinon `405` avec `Allow` | **Aucune** : l'en-tête `Authorization` n'est ni lu ni exigé | **Aucun** : aucune création, lecture ni fermeture de conversation | Fichier du build |
| Opérations authentifiées (routes API existantes) | `POST` seulement | Jeton porteur obligatoire, identité dérivée du jeton | Sémantique inchangée | JSON |

Le contrôle d'hôte loopback et l'absence d'en-tête CORS s'appliquent **aux deux familles**, y compris sur les réponses d'erreur ; aucune origine supplémentaire n'est introduite.[1]

**Règles de séparation, à verrouiller par test :** l'espace de noms des actifs est disjoint de l'ensemble des chemins API ; la route statique ne touche ni le service RAG, ni le service de conversations, ni l'authentificateur ; un `GET` d'actif portant un jeton valide ne doit produire aucun effet de session ; un chemin inconnu rend un `404` neutre, identique à celui des autres chemins non-API.[1]

**Résolution des noms :** servir uniquement des entrées d'une **liste d'actifs produite par le build** et comparées par nom exact, jamais par parcours du système de fichiers ni par concaténation de chemin. Toute tentative de remontée (`..`, séparateur encodé, lien symbolique) doit retomber sur le même `404` neutre, sans message distinctif.[1]

## 3. Politique de sécurité visée, par famille — **proposée, non appliquée**

La politique actuelle est une constante unique appliquée à toutes les réponses : `default-src 'none'`, `script-src 'self'`, `style-src 'unsafe-inline'`, `connect-src 'self'`, `img-src 'self'`, `base-uri 'none'`, `form-action 'none'`, `frame-ancestors 'none'`.[1] L'ancienne page en dépend, puisque son style est en ligne.[2]

| Famille | Directives visées | Écart avec l'existant |
|---|---|---|
| Ancienne page et ses actifs (`/`, `/app.js`) | **inchangées, à l'octet près** | aucun |
| Réponses React (HTML d'entrée et actifs du build) | `default-src 'none'`, `script-src 'self'`, `style-src 'self'`, `font-src 'self'`, `img-src 'self'`, `connect-src 'self'`, `base-uri 'none'`, `form-action 'none'`, `frame-ancestors 'none'` | ajoute une source de feuille et de police ; **retire** `'unsafe-inline'` |
| Réponses JSON de l'API | inchangées | aucun |

Cette politique React est **plus stricte** que l'actuelle sur la dimension inline, tout en levant les deux verrous identifiés : une feuille externe exige une source déclarée pour `style-src`, et une police exige `font-src`, faute de quoi elle retombe sur `default-src`.[11][12]

**Interdits permanents :** `'unsafe-eval'`, joker de source, origine externe, en-tête CORS, affaiblissement du contrôle d'hôte, `frame-ancestors` autre que `'none'`, et toute politique globale remplaçant celle de l'ancienne page.[9][1]

**Aucune de ces valeurs n'est écrite dans cette tranche.** Leur application exige une autorisation distincte et la revue v0.4.d, car elle modifie une constante partagée et les tests qui la verrouillent.[6][9]

## 4. Contraintes à vérifier sur le build avant implémentation

1. Le HTML d'entrée ne contient aucun script en ligne et ne référence que des actifs de la liste produite par le build.[3]
2. La feuille de style est émise comme fichier externe, avec les jetons générés et les deux `@font-face` résolus vers des fichiers de polices servis en même origine.[5]
3. Aucun style en ligne n'est injecté à l'exécution ; si un outil en produit, l'option A n'est pas tenable en l'état et la question remonte au propriétaire plutôt que d'ajouter `'unsafe-inline'`.[11]
4. La commande de build reste `tsc --noEmit && vite build` ; le serveur de développement n'est **pas** un chemin de livraison et ne sert pas de preuve.[7]
5. Les noms de fichiers émis sont stables et vérifiables, afin que la liste d'actifs ne soit pas reconstruite à la main.[13]

Aucun de ces cinq points n'est établi aujourd'hui : ils constituent la première étape de l'implémentation, une fois celle-ci autorisée.[13][10]

## 5. Tests de verrouillage à écrire, en RED d'abord

Côté serveur : nom hors liste et tentatives de remontée rendant un `404` neutre ; méthode non-`GET` rendant `405` avec `Allow` ; en-têtes complets et type MIME correct sur **chaque** réponse d'actif, succès comme erreurs ; `nosniff` présent ; hôte non loopback rendant `400` sur la route statique aussi ; absence totale d'en-tête CORS ; témoin positif qu'un actif listé est bien servi avec son contenu attendu.[1][6]

Côté isolation : un `GET` d'actif accompagné d'un jeton valide ne crée ni conversation ni consommation de tour, et n'altère pas la capacité disponible ; les tests existants de l'ancienne page et de sa politique restent verts sans modification, ce qui prouve que la politique par route n'a pas débordé.[6][2]

Côté politique : la politique React ne contient ni `'unsafe-inline'`, ni `'unsafe-eval'`, ni joker ; la politique de l'ancienne page est inchangée ; un test de falsification doit échouer si l'une des deux est remplacée par l'autre.[1][6]

Côté interface : captures des deux thèmes et des passages japonais et arabes servis **par la route statique**, comparées aux références, à 320, 360, 390, 768 et 1280 px, plus relevé des violations de politique dans la console du navigateur. Ces contrôles supposent un serveur démarré : ils relèvent de l'autorisation d'exécution, pas de cette spécification.[9][10]

## 6. Portes de décision

**Spécification acceptée si :** les deux familles de réponses et leur séparation sont définies sans ambiguïté, la politique visée est présentée comme proposition et non comme état courant, les invariants du propriétaire sont repris, et aucune valeur de politique n'est modifiée dans le dépôt.[9]

**NO-GO pour implémenter la livraison** tant que manquent : l'autorisation explicite du propriétaire pour toucher `rag_hermes/`, la revue de sécurité v0.4.d sur la politique par route, et les reçus du banc 169-C. **NO-GO maintenu pour le raccordement 169-D**, dont le préalable fonctionnel reste le gel garanti à la frontière du transport après issue inconnue, que la session moteur n'assure pas aujourd'hui.[14][9]

**Refus immédiat** si : un actif hors liste est servi, un chemin d'actif atteint le moteur ou l'authentificateur, un en-tête de sécurité disparaît d'une réponse, la politique de l'ancienne page est modifiée par effet de bord, une origine ou un CORS apparaît, ou `'unsafe-inline'` est réintroduit pour contourner un défaut de build.[1][11]

**Décisions réservées au propriétaire :** autoriser la rédaction du code de livraison et la politique par route, après contre-revue de cette spécification ; aucune de ces deux autorisations n'est implicite ici.

## Sources

[1] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/23c042d8eb696fd5af37dc537400f4a7e8b9f417/rag_hermes/http_api.py
[2] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/23c042d8eb696fd5af37dc537400f4a7e8b9f417/rag_hermes/web_ui.py
[3] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/23c042d8eb696fd5af37dc537400f4a7e8b9f417/frontend/index.html
[4] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/23c042d8eb696fd5af37dc537400f4a7e8b9f417/frontend/src/App.tsx
[5] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/23c042d8eb696fd5af37dc537400f4a7e8b9f417/frontend/src/design-system/base.css
[6] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/23c042d8eb696fd5af37dc537400f4a7e8b9f417/tests/test_http_api.py
[7] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/23c042d8eb696fd5af37dc537400f4a7e8b9f417/frontend/package.json
[8] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/23c042d8eb696fd5af37dc537400f4a7e8b9f417/frontend/src/hooks/useTheme.ts
[9] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/23c042d8eb696fd5af37dc537400f4a7e8b9f417/docs/ui/169_ARCHITECTURE_SECURITE.md
[10] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/6ea5be9cb5ebff8974f64d77d411d0027ddb1441/docs/ui/169D_LIVRAISON_CSP.md
[11] https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/Content-Security-Policy/style-src
[12] https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/Content-Security-Policy/font-src
[13] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/23c042d8eb696fd5af37dc537400f4a7e8b9f417/frontend/.gitignore
[14] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/23c042d8eb696fd5af37dc537400f4a7e8b9f417/frontend/src/engine/session.ts
