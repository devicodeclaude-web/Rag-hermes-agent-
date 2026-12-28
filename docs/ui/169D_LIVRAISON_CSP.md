# #169-D — Livraison du build React sous les protections actuelles (étude)

**Statut : étude documentaire à valider, aucun feu vert de raccordement.** Référence statique : `main` au SHA `23c042d8eb696fd5af37dc537400f4a7e8b9f417`. Aucun build, aucun serveur, aucune requête navigateur, aucune modification de `rag_hermes/`, de la CSP, du filtrage d'hôte, des ACL ou des datasets n'a été produite pour ce document. Il prépare la décision demandée par les portes de refus de #169 ; il ne la prend pas.[1]

## 1. Ce qui est établi par lecture du code

| Constat | Preuve | Portée |
|---|---|---|
| L'API n'expose que l'ancienne interface (`/` et `/app.js`) ; tout autre chemin hors API renvoie `404`, et les routes API refusent les méthodes non-POST par `405`. **Aucune route ne sert un actif statique du build React.** | `rag_hermes/http_api.py` (routage et ensemble des chemins API)[2] | Servir le build exigerait du **code serveur nouveau**, donc une autorisation distincte |
| L'hôte doit être loopback, sinon `400 invalid_host` ; aucun en-tête CORS n'est émis | `rag_hermes/http_api.py` (`_TRUSTED_HOST_RE`, contrôle d'hôte)[2] | Une origine distincte ne peut pas appeler l'API, même en local |
| En-têtes appliqués à **toutes** les réponses, dont `default-src 'none'`, `script-src 'self'`, `style-src 'unsafe-inline'`, `connect-src 'self'`, sans `font-src` ni `style-src 'self'` | `rag_hermes/http_api.py` (`_CSP`, `_SECURITY_HEADERS`)[2] | Politique **unique et partagée** par la page HTML, le script et le JSON |
| L'ancienne page porte un bloc `<style>` **en ligne** ; c'est ce que `style-src 'unsafe-inline'` autorise aujourd'hui | `rag_hermes/web_ui.py` (bloc `<style>` de `INDEX_HTML`)[3] | La politique actuelle est **taillée pour l'ancienne page**, pas pour un build React |
| Des tests verrouillent déjà la CSP et l'externalisation du script de l'ancienne page | `tests/test_http_api.py` (en-têtes stricts, `src="/app.js"`)[9] | Toute évolution de politique devra traverser ces tests, explicitement |
| L'entrée React ne contient aucun script en ligne : un seul module externe | `frontend/index.html`[4] | Compatible avec `script-src 'self'` **si** l'actif est servi en même origine |
| `App.tsx` importe la feuille `base.css`, qui importe les jetons générés et déclare deux `@font-face` vers des WOFF2 locaux | `frontend/src/App.tsx`, `frontend/src/design-system/base.css`[5][6] | Le rendu dépend d'une **feuille** et de **polices** chargées comme ressources |
| Le build émis n'est pas suivi par git | `frontend/.gitignore`[8] | **Le bundle réel n'a pas été inspecté** : sa forme finale reste non vérifiée |
| Le serveur de développement et la prévisualisation écoutent en loopback, sur leur propre port | `frontend/vite.config.ts`[7] | Un port distinct est une **origine distincte** : ce n'est pas une preuve de même origine |

## 2. Le verrou, énoncé précisément

Deux directives décident du sort du build React **si les en-têtes actuels lui sont appliqués**. MDN indique que `style-src` « specifies valid sources for stylesheets » : une valeur réduite à `'unsafe-inline'` autorise les styles en ligne, mais ne déclare aucune source pour une feuille externe.[12] Pour les polices, MDN indique que l'absence de la directive fait retomber l'agent utilisateur sur `default-src`, ici `'none'`.[11][2]

Conséquence attendue, **non encore observée en navigateur** : une feuille externe issue du build et les deux WOFF2 locaux seraient refusés, alors même que le module JavaScript, lui, satisferait `script-src 'self'`.[4][6]

Cette lecture doit être confirmée par observation réelle avant d'en tirer une décision de livraison ; elle ne constitue pas un incident constaté, puisque aucun build n'est servi aujourd'hui.[2][8]

Un second verrou est indépendant du premier : **aucune route ne sert ces actifs**. Le problème n'est donc pas seulement « quelle politique », mais « quel composant livre le HTML, le JS, la CSS et les polices sur l'origine de l'API », avec quels types MIME et quels en-têtes.[2][3]

## 3. Options étudiées, sans affaiblir les protections

| Option | Principe | Ce qu'elle coûte | Décision proposée |
|---|---|---|---|
| **A — Service statique borné, même origine** | Une route de livraison, liste d'actifs autorisée et types MIME explicites, sur l'origine loopback de l'API, en conservant contrôle d'hôte et en-têtes | Code serveur nouveau ; exige `style-src 'self'` et `font-src 'self'` pour la page React, donc une **politique par route** puisque l'ancienne page dépend de l'inline[2][3] | **Candidate recommandée**, sous autorisation moteur + revue v0.4.d distinctes |
| **B — Actifs sans feuille ni police externes** | Build réglé pour que le style parte en ligne et polices système seulement | Tient sous la CSP **actuelle** sans y toucher, mais s'appuie sur `'unsafe-inline'`, que le projet traite comme une dette, et abandonne les polices Noto locales, donc la réserve multilingue[6][12] | Repli acceptable **seulement** si le propriétaire renonce aux polices locales |
| **C — Frontal loopback unique** | Un frontal relie build et API sur une seule origine | Déplace la frontière de sécurité : il faut prouver qui émet les en-têtes et que le contrôle d'hôte n'est pas contourné par une réécriture[2] | À n'étudier qu'après A, avec revue de sécurité propre |
| **D — Assouplir CSP, CORS ou hôte pour que le port Vite fonctionne** | Autoriser une origine distincte | Contredit explicitement les restrictions en vigueur et les portes de refus de #169[1][7] | **Refusée** |

**Nuance à ne pas escamoter :** l'évolution exigée par A n'est pas nécessairement un relâchement. Déclarer `style-src 'self'` et `font-src 'self'` **en retirant** `'unsafe-inline'` sur la route React serait plus strict que la politique actuelle sur la dimension inline.[2][12]

Mais cela reste une modification d'une constante partagée, dont dépend l'ancienne page : c'est une décision d'architecture, pas un ajustement de confort.[3][9]

## 4. Recommandation argumentée, bornée

Instruire l'option **A**, en commençant par une spécification écrite : quel composant sert quoi, quelle liste d'actifs, quels types MIME, quelle politique par route, et quels tests verrouillent chaque promesse. Ne pas écrire ce code tant que #169-C n'a pas produit ses reçus : livrer une interface qui parle à un serveur dont la sémantique d'état n'est pas encore éprouvée ajouterait deux inconnues à la fois.[1]

Conserver **B** comme repli documenté, et uniquement si le propriétaire accepte la perte des polices locales ; ce choix touche la réserve multilingue suivie dans #165 et doit donc lui être rattaché, pas tranché ici.[1] L'option **C** reste hors périmètre tant que A n'est pas spécifiée ; **D** est refusée.

## 5. Protocole de validation à autoriser ultérieurement

Aucun de ces contrôles n'a été exécuté. Ils supposent une autorisation distincte, un environnement isolé et le prévol 169-C approuvé.[1]

1. Inspecter le **bundle réellement émis** : présence ou absence de feuille externe, URL des polices, scripts injectés, empreintes des fichiers. Un raisonnement sur les sources ne remplace pas cet examen.[4][5][8]
2. Servir le build sur l'origine de l'API et relever, **sur chaque réponse**, la CSP, les en-têtes de base, le type MIME et `nosniff`, succès comme erreurs.[2][9]
3. Observer en navigateur l'absence de violation CSP et l'absence de requête hors origine, puis vérifier que le rendu obtenu correspond aux captures de référence avant toute conclusion visuelle.[1]
4. Vérifier `Host` accepté puis refusé, `OPTIONS`, `404` et `405`, et qu'aucun actif n'échappe à la liste autorisée ni ne traverse les chemins API.[2]
5. Confirmer que les protections ne sont relâchées nulle part : aucun CORS, aucune origine supplémentaire, aucune réécriture d'hôte non revue.[1][2]

## 6. Critères d'acceptation et de refus

**Étude acceptée pour conception si :** le verrou est énoncé sans être présenté comme un incident, les options A à D sont comparées avec leur coût, le caractère non vérifié du bundle est maintenu, et aucune politique n'est modifiée dans cette tranche.[1][8]

**NO-GO pour implémenter A ou B** tant que manquent : l'accord explicite du propriétaire, la spécification de la route et de la politique par route, les tests de verrouillage associés, la revue de sécurité v0.4.d, et les reçus de 169-C. **NO-GO maintenu pour 169-D**, dont le préalable fonctionnel reste le gel garanti à la frontière du transport après issue inconnue, aujourd'hui non assuré par la session moteur elle-même.[1][10]

**Refus immédiat** si : une origine distincte est autorisée, un en-tête de sécurité disparaît sur une réponse, un actif hors liste est servi, le contrôle d'hôte est contourné par un frontal non revu, ou une conclusion de compatibilité est tirée sans examen du bundle émis.[1][2]

**Décision demandée au propriétaire :** retenir A (ou B avec renoncement aux polices locales), et autoriser — ou non — la rédaction d'une spécification de livraison. Aucune écriture de code, aucun build servi, aucun raccordement navigateur n'est autorisé par ce document.

## Sources

[1] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/23c042d8eb696fd5af37dc537400f4a7e8b9f417/docs/ui/169_ARCHITECTURE_SECURITE.md
[2] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/23c042d8eb696fd5af37dc537400f4a7e8b9f417/rag_hermes/http_api.py
[3] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/23c042d8eb696fd5af37dc537400f4a7e8b9f417/rag_hermes/web_ui.py
[4] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/23c042d8eb696fd5af37dc537400f4a7e8b9f417/frontend/index.html
[5] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/23c042d8eb696fd5af37dc537400f4a7e8b9f417/frontend/src/App.tsx
[6] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/23c042d8eb696fd5af37dc537400f4a7e8b9f417/frontend/src/design-system/base.css
[7] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/23c042d8eb696fd5af37dc537400f4a7e8b9f417/frontend/vite.config.ts
[8] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/23c042d8eb696fd5af37dc537400f4a7e8b9f417/frontend/.gitignore
[9] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/23c042d8eb696fd5af37dc537400f4a7e8b9f417/tests/test_http_api.py
[10] https://github.com/devicodeclaude-web/Rag-hermes-agent-/blob/23c042d8eb696fd5af37dc537400f4a7e8b9f417/frontend/src/engine/session.ts
[11] https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/Content-Security-Policy/font-src
[12] https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/Content-Security-Policy/style-src
