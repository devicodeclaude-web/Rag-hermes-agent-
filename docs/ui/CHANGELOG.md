# CHANGELOG — interface Hermes

Historique des décisions et modifications de l'interface, indépendamment du
modèle ou de la personne qui programme (Claude, ChatGPT, Codex, humain).

## 0.1.0 — 2026-12-20 — UI-001 « Foundation & Design System »

### Décisions

- Direction artistique « Quiet Intelligence v0.1 » adoptée comme référence
  évolutive ; palette Obsidian/Porcelain conservée à l'identique.
- Architecture React 19 + TypeScript strict + Vite, isolée dans `frontend/`,
  avec son propre environnement npm (ADR-001).
- `frontend/src/design-system/tokens.ts` devient la **source unique** des
  valeurs graphiques ; `docs/ui/DESIGN_SYSTEM.md` devient la référence à
  consulter avant toute modification visuelle.
- Radix UI, Motion et Storybook **différés** avec critères de réévaluation
  explicites (ADR-001). Aucune dépendance de production hors React.

### Ajouté

- Coque : bannière, navigation principale (colonne desktop, tiroir mobile
  fermable par Échap et par le voile), zone principale.
- Accueil : accroche, quatre suggestions, composer, bascule de scénario de
  démonstration (réponse / abstention / erreur).
- Conversation simulée : question, squelette de chargement, réponse, panneau de
  sources (colonne à droite / tiroir bas), abstention sans source, erreur
  `role="alert"` distincte.
- Thèmes clair, sombre et système, sans persistance de préférence.
- Écrans Bibliothèque, Espaces de travail, Modèles, Confidentialité,
  Paramètres : déclarés « démo », sans donnée simulée trompeuse.
- Tests : 18 tests unitaires/DOM (Vitest) et 16 tests navigateur (Playwright),
  dont le contrôle axe sur les deux thèmes, les cibles tactiles 44 px, le
  clavier et l'absence de débordement horizontal aux 8 largeurs de référence.
- `frontend/scripts/capture-screens.mjs` et captures dans `docs/ui/captures/`.

### Écarts assumés par rapport au prototype du kit

- Ajout de deux jetons de couleur absents du kit : `surfaceRaised` et
  `accentContrast`, nécessaires aux élévations et au texte sur accent.
- Le sélecteur de mode du prototype (« Mes documents / Général / Hybride ») est
  **remplacé** par un sélecteur de *scénario de démonstration*. Motif : afficher
  des modes moteur non branchés laisserait croire à une capacité inexistante, et
  « Hybride » n'a pas d'équivalent attesté côté backend.
- Le prototype ouvrait une « trace documentaire » repliable : supprimée, car
  elle suggère un raisonnement ou un pipeline non exécuté.
- La bascule de thème à deux états du prototype devient un choix à trois états
  (système inclus), conformément aux exigences de la tranche.

### Corrigé après revue visuelle (même tranche)

- **768–1099 px : conversation écrasée.** La grille à trois colonnes
  (navigation + conversation + sources) réduisait le fil à environ 200 px, texte
  haché et commandes tronquées. Le panneau de sources ne prend désormais sa
  propre colonne qu'à partir de 1100 px ; en dessous il se superpose, avec un
  voile de fermeture. Verrouillé par un test navigateur : largeur utile du fil
  ≥ 360 px à 768, 1024, 1280 et 1920 px.
- **Bascule de navigation visible sur desktop** alors que la colonne l'était
  déjà, et en-tête mobile sur trois lignes. La bascule est maintenant réservée
  aux écrans < 680 px (test dédié) et l'en-tête mobile tient en deux lignes
  compactes.
- Titre d'accueil : `text-wrap: balance` pour éviter le « ? » seul sur sa ligne
  à 320 px.

Ces trois défauts étaient invisibles pour les tests existants : ils ont été
trouvés en regardant les captures. Un test vert ne vaut pas une revue visuelle.

### Non livré, volontairement

Aucun appel réseau, aucun adaptateur HTTP, aucune persistance, aucune police
embarquée (licences non encore vérifiées), aucune télémétrie, aucune
modification du moteur RAG, des ACL, de Qdrant, des tests RAG ou des workflows.

### Mesures effectivement relevées

Build de production : `dist/assets/index-*.js` 230,48 ko (72,34 ko gzip),
`dist/assets/index-*.css` 8,94 ko (1,97 ko gzip), build en 379 ms.
Aucune mesure de latence d'interaction ni d'images par seconde n'a été prise :
ces objectifs restent **non mesurés**.
