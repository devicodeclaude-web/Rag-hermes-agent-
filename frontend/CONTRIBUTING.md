# CONTRIBUTING — frontend Hermes

Ces règles s'appliquent à `frontend/` et `docs/ui/`. Elles s'adressent autant à
un agent (Hermes, ChatGPT, Codex) qu'à un humain.

## Périmètre

- **Autorisé** : `frontend/`, `docs/ui/`.
- **Interdit sans accord explicite** : `rag_hermes/`, `tests/`, `scripts/`,
  `manifests/`, `data/`, `AUDIT/`, `.github/`, `qdrant/`, et tout fichier du
  moteur RAG ou de ses preuves.
- Travailler dans un worktree dédié (`git worktree add`) sur la branche
  `feat/ui-…`, jamais dans le checkout du moteur RAG.
- `git add -A` est **proscrit** : lister les chemins explicitement. Le dossier
  `data/review/` du dépôt n'est pas ignoré par git et contient des fichiers
  privés.

## Avant toute modification visuelle

1. Lire `docs/ui/DESIGN_SYSTEM.md`.
2. Modifier `src/design-system/tokens.ts`, jamais une valeur en dur dans un
   composant ou dans `base.css`.
3. Mettre à jour `DESIGN_SYSTEM.md` et `CHANGELOG.md` dans le même commit.

## Développement

```bash
cd frontend
npm install            # npm ≥ 10 recommandé ; sous npm 9 : --legacy-peer-deps
npm run dev            # http://127.0.0.1:5173
npm run typecheck      # tsc --noEmit, strict
npm test               # Vitest (unité + DOM)
npm run build          # typecheck puis build de production
```

Tests navigateur :

```bash
npx playwright install chromium          # si le téléchargement est possible
npm run test:e2e
# hôte sans téléchargement (ARM, hors ligne) :
HERMES_E2E_CHROMIUM=/chemin/vers/chrome npm run test:e2e
```

Captures de référence (serveur de dev démarré sur le port 4173) :

```bash
HERMES_E2E_CHROMIUM=/chemin/vers/chrome node scripts/capture-screens.mjs
```

## Règles de code

- TypeScript `strict`, pas de `any`, pas de `@ts-ignore`.
- `components/` ne contient aucune logique de transport ; les données passent
  par un adaptateur de `services/`.
- Chaque comportement visible est couvert par un test écrit **avant** le code
  (RED → GREEN) ; les tests portent sur le comportement, pas sur la structure.
- Commentaires et libellés en français ; messages de commit en français.
- Dépendances épinglées exactement, verrou committé, aucune dépendance de
  production ajoutée sans justification dans un ADR.

## Règles de contenu et de sécurité

- Toute donnée fictive est étiquetée comme telle à l'écran.
- Erreur ≠ abstention. Panne backend ≠ absence de preuve.
- Aucun secret, aucune clé, aucun jeton dans le code ou le bundle ; pas de
  stockage persistant du jeton ; aucun CDN au runtime ; aucune télémétrie.
- Aucun HTML non fiable rendu ; pas de `dangerouslySetInnerHTML`.
- Pas d'invention : ni score de fiabilité, ni raisonnement affiché, ni mesure de
  performance non mesurée, ni garantie de confidentialité non attestée.

## Avant d'ouvrir une PR

- [ ] `npm run typecheck`, `npm test`, `npm run build` passent ;
- [ ] `npm run test:e2e` passe (ou l'empêchement est documenté) ;
- [ ] captures regénérées si le rendu change ;
- [ ] `CHANGELOG.md` mis à jour ;
- [ ] `git diff --cached --name-only` ne contient que `frontend/` et `docs/ui/` ;
- [ ] aucun secret dans le diff ;
- [ ] PR en **brouillon**, double contre-revue demandée, aucune fusion sans
      autorisation explicite.
