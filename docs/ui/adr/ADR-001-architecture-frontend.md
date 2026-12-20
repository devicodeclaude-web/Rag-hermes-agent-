# ADR-001 — Architecture frontend de l'interface Hermes

- **Statut** : accepté pour la tranche UI-001 (2026-12-20), révisable.
- **Portée** : `frontend/` et `docs/ui/` uniquement. Aucun impact sur
  `rag_hermes/`, les ACL, Qdrant, les tests RAG ou les workflows CI existants.

## Contexte

Le dépôt `Rag-hermes-agent-` porte un moteur RAG Python avec une interface
V1 minimale servie par `rag_hermes/web_ui.py` (HTML + JS statiques sous CSP
stricte, `script-src 'self'`). Cette V1 est un harnais de preuve, pas un produit.
Le kit « Quiet Intelligence v0.1 » fournit une direction artistique et un
prototype HTML autonome, sans backend.

## Décision

1. **Application séparée** : un frontend React 19 + TypeScript strict construit
   par Vite, dans `frontend/`, avec son propre `package.json`, son propre
   `tsconfig.json` et son propre verrou de dépendances. Il **ne réutilise aucun
   fichier de configuration du dépôt RAG** et n'est pas servi par le serveur
   Python dans cette tranche.
2. **Tokens = source unique** : `src/design-system/tokens.ts` produit les
   variables CSS consommées par `base.css`. Aucune valeur graphique n'est écrite
   deux fois.
3. **Séparation stricte** :
   - `design-system/` : tokens et feuille de base ;
   - `components/` : présentation réutilisable, sans logique métier ;
   - `screens/` : composition d'écran ;
   - `services/` : adaptateurs de données (ici, le mock) ;
   - `hooks/`, `accessibility/` : comportements transverses.
   Les composants ne connaissent ni `fetch`, ni transport, ni jeton.
4. **Adaptateur typé** : `ConversationAdapter` est l'unique frontière de
   données. UI-001 n'en fournit qu'une implémentation simulée et déterministe.
   Aucun adaptateur réseau n'existe encore (cf. `API_CONTRACT.md`).
5. **Tests** : Vitest + Testing Library pour l'unité et le DOM, Playwright pour
   les parcours navigateur, `@axe-core/playwright` pour le contrôle
   d'accessibilité automatisé.

## Dépendances : adoptées, différées, refusées

| Dépendance | Décision | Motif |
|---|---|---|
| react, react-dom 19.3.1 | adoptée | socle |
| vite 8.4.4, @vitejs/plugin-react 6.3.1 | adoptée | build et serveur de dev |
| typescript 5.9.3 | adoptée | `strict` + `noUncheckedIndexedAccess` |
| vitest 4.1.12, jsdom, @testing-library/react+dom | adoptée | tests unitaires et DOM |
| @playwright/test 1.66.1 | adoptée | parcours navigateur, captures |
| @axe-core/playwright 4.13.0 | adoptée | contrôle a11y automatisé (4.14.1 exige Node ≥ 22.12, l'hôte est en 20.19) |
| **Radix UI** | **différée** | UI-001 n'a qu'un panneau et un menu, couverts par du HTML natif accessible et testé. Radix deviendra utile avec les menus, combobox, popovers et dialogues modaux de UI-002+. Éviter d'introduire 10 paquets pour 2 composants. |
| **Motion (framer-motion)** | **différée** | les animations actuelles (150–250 ms, pulse, translation du tiroir) sont faites en CSS, respectent `prefers-reduced-motion` et pèsent 0 ko. Motion s'imposera pour des transitions orchestrées (listes, partagées), pas avant. |
| **Storybook** | **différée** | recommandation retenue sur le principe, mais ~40 Mo de dépendances et une seconde chaîne de build pour 6 composants. À introduire quand la bibliothèque dépassera ~15 composants, ou plus tôt sur demande explicite ; les captures Playwright jouent ce rôle dans l'intervalle. |
| ESLint | différée | `tsc --strict` et la revue couvrent la tranche ; un linter sera ajouté avec le premier contributeur externe. |

Aucune dépendance de production hors React/React-DOM. Toutes les versions sont
épinglées exactement (`save-exact=true`) et verrouillées par
`frontend/package-lock.json`.

## Conséquences

- Le frontend se développe et se teste sans le backend Python.
- Le branchement réel exigera une tranche dédiée : même origine ou proxy,
  politique CSP revue, gestion du jeton hors stockage persistant, revue de
  sécurité. Rien de tout cela n'est anticipé dans le code aujourd'hui.
- Différer Radix, Motion et Storybook est réversible : aucune API maison ne les
  empêche.

## Limites connues

- `@vitejs/plugin-react` 6.3.1 déclare `vite ^8` et des pairs optionnels non
  installés (babel/oxc) : l'installation a dû être faite avec
  `--legacy-peer-deps` sous npm 9. À revérifier sous npm ≥ 10.
- Playwright n'a pas de binaire Chromium téléchargeable sur cet hôte ARM : les
  tests utilisent `HERMES_E2E_CHROMIUM` vers un Chromium local. En CI, utiliser
  l'installation Playwright standard.
