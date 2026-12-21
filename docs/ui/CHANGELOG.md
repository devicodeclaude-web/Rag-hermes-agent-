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

## 0.1.1 — 2026-12-20 — UI-001b « Suites de la double contre-revue »

Révision déclenchée par une **revue d'ingénierie indépendante** du commit
`4144762` (sous-agent isolé, lecture du code sans exécution des tests
navigateur) et par une **seconde revue visuelle** des captures. Verdict reçu :
« rejeté en l'état — 3 bloquants, 11 points importants, mais aucun défaut de
correction métier ». Les trois bloquants sont traités ci-dessous.

### Corrigé — bloquants

- **La règle « source unique » était enfreinte par la feuille de base
  elle-même.** `base.css` portait des valeurs graphiques en dur. Toutes les
  couleurs, tailles, graisses, rayons, opacités et durées passent désormais par
  des variables. Un test (`tests/unit/cssTokens.test.ts`) refuse toute couleur
  ou longueur littérale dans `base.css`, hors dérogation déclarée nommément.
- **Le pipeline de jetons ne produisait rien avant le premier rendu.** Les
  variables étaient injectées par `useEffect` : l'interface restait nue tant que
  React n'avait pas monté, et définitivement nue si le JavaScript échouait.
  Elles sont maintenant générées par `scripts/generate-tokens-css.mjs` depuis
  `tokens.json` vers `tokens.generated.css`, **committé** et importé
  statiquement. Un test vérifie que le fichier généré correspond au JSON, donc
  il ne peut pas dériver en silence.
- **Le tiroir de navigation fermé restait focalisable hors écran.** Il était
  seulement déplacé par `transform`, en contradiction avec son
  `aria-expanded="false"` : un utilisateur clavier tombait dans des commandes
  invisibles. Il est désormais retiré par `visibility: hidden`, et un test
  navigateur presse 14 fois Tab pour vérifier qu'aucun focus n'y entre.

### Corrigé — tests qui ne testaient pas ce qu'ils annonçaient

- Le test « focus visible » collectait le style de contour **sans jamais
  l'asserter**. Il vérifie maintenant qu'un contour d'au moins 2 px, non
  transparent, est réellement peint sur chaque élément atteint au clavier.
  Il a immédiatement trouvé un défaut réel : la zone de saisie n'avait aucun
  indicateur propre, seul le cadre changeait de teinte. Le contour a été reporté
  sur le cadre du composer.
- Le test des cibles tactiles mesurait `width < 24` alors que l'exigence
  produit est 44 px. Seuil corrigé sur les deux dimensions.
- Le contrôle de contraste ne couvrait que trois paires ; il couvre désormais
  les neuf paires réellement composées à l'écran, sur les deux thèmes.
- Onze tests de cas limites ajoutés via un **adaptateur injectable** : témoin
  positif avant chaque assertion négative, annulation d'une requête par la
  suivante, question vide, démontage en cours de requête, changement de thème
  pendant la requête, fermeture du panneau de sources au changement d'écran,
  retour du focus au déclencheur.

### Corrigé — cohérence

- `aria-controls` de la bascule pointait vers un élément qui n'était pas le
  tiroir ; la classe `sidenav--open` n'avait aucune règle CSS correspondante.
- Le bouton « Envoyer » utilisait `disabled` : désactivé alors qu'il portait le
  focus, il renvoyait le focus sur `<body>` et l'utilisateur perdait sa place.
  Remplacé par `aria-disabled`.
- La latence simulée (480 ms) et le délai d'affichage du chargement (140 ms)
  étaient des nombres en dur ; ce sont désormais des jetons.
- Les points de bascule ne sont plus émis en variables CSS : une media query ne
  peut pas lire `var()`, les exposer laissait croire le contraire. Ils restent
  dans `tokens.json`, lu par les tests.

### Corrigé après seconde revue visuelle

- L'élément de navigation courant portait un cadre complet qui le faisait lire
  comme un champ de saisie : remplacé par un fond et une barre d'accent.
- Le bouton de fermeture des sources, plein et large, concurrençait le titre de
  la colonne : réduit à une croix discrète (44 × 44 px conservés).
- L'état « démonstration » et le sélecteur d'apparence se touchaient dans
  l'en-tête : un séparateur les détache.
- Sous le composer, le slogan de marque et l'avertissement technique étaient
  fondus dans une même ligne grise ; seul l'avertissement subsiste.
- L'en-tête mobile repassait sur trois lignes à 320–430 px. Sous 380 px, le
  sigle textuel cède la place à la seule marque graphique (le nom reste lu par
  les lecteurs d'écran). Verrouillé par un test navigateur aux quatre largeurs.

### Vérifications de cette révision

`tsc --noEmit` : succès. Vitest : **37 tests**, tous verts. Playwright :
**19 tests**, tous verts, dont axe sur les deux thèmes. Build : succès.
Captures régénérées aux 8 largeurs × 2 thèmes.

### Périmètre inchangé

Toujours aucun appel réseau, aucun adaptateur HTTP, aucune persistance, aucune
police embarquée, aucune télémétrie, et aucune modification du moteur RAG, des
ACL, de Qdrant, des tests RAG ou des workflows.

## 0.1.2 — 2026-12-21 — Revue indépendante de la PR #159

- Revue des captures réelles Obsidian/Porcelain, mobile (320–430 px), tablette
  (768 px) et desktop (1280–1920 px), ainsi que des états réponse avec source,
  abstention et erreur. Aucun changement de palette ou de jetons nécessaire.
- Corrigé : Échap et la fermeture du tiroir mobile rendent le focus à la bascule
  de navigation ; « Nouvelle discussion » ferme aussi le tiroir pour révéler
  l'écran remis à zéro. Deux tests navigateur ont d'abord échoué sur ces défauts,
  puis sont passés après correction.
- Aucun changement de backend, d'API ou de données ; les captures de revue
  restent dans le répertoire temporaire indiqué par le rapport de revue.

