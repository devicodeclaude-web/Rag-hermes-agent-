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

## 0.2.0 — 2026-12-21 — UI-002 « Quiet Intelligence v0.2 »

Révision déclenchée par une **contre-revue artistique et UX** de la PR #159
(points UX-01 à UX-12). Travail en TDD vertical : un test rouge observé, puis
le code, puis le vert, tranche par tranche. Le frontend existant n'a pas été
réécrit : les composants ont été repris un par un.

### Ajouté — identité

- **Symbole Hermes en SVG local** (`src/components/HermesMark.tsx`) : huit
  rayons issus d'un disque central clair, deux anneaux fins. Variante statique
  (en-tête, attribution des réponses) et variante **animée** (accueil au repos
  seulement) : respiration des anneaux et huitième de tour des rayons sur 7 s,
  neutralisée par `prefers-reduced-motion`. Le caractère `✳` disparaît.
  **Ce n'est pas l'actif d'origine** : c'est une reconstruction géométrique
  faite d'après une capture, documentée comme telle dans `DESIGN_SYSTEM.md`.
- **Jeu d'icônes SVG local** (`src/components/icons.tsx`) : navigation,
  suggestions, envoi, apparence, réglages, récupération. Aucun paquet d'icônes,
  aucun CDN. Toutes décoratives (`aria-hidden`), le sens restant porté par le
  texte.

### Ajouté — interaction

- **Contrôle d'apparence à trois options** (système / clair / sombre) en
  commande segmentée de boutons radio natifs, à la place du `<select>` qui
  tronquait ses propres libellés en en-tête mobile.
- **Menu de scénarios de démonstration** replié derrière un bouton, à la place
  du menu déroulant qui occupait la moitié de la barre du composer. Replier le
  réglage ne replie pas l'avertissement : « Réponses simulées · aucune requête
  réseau » et « Démonstration · aucun moteur connecté » restent affichés.
- **Composer compact** : une ligne au repos, agrandissement automatique jusqu'à
  180 px puis défilement, bouton d'envoi **flèche** de 44 × 44 px nommé
  « Envoyer la question », Entrée envoie / Maj+Entrée insère une ligne.
- **Conversation à plusieurs tours**, simulée en mémoire : les tours s'empilent
  au lieu de se remplacer, chacun étant un `article` numéroté pour les lecteurs
  d'écran.
- **Présentation éditoriale des réponses** : plus de carte autour du texte. Les
  citations `[n]` deviennent des boutons **dans la phrase**, qui ouvrent le
  panneau de sources sur la source visée et lui rendent le focus.
- **États de récupération réellement fonctionnels** : « Réessayer » relance la
  question sur le même tour, « Reformuler » la remet dans le champ et lui rend
  le focus. Aucune action décorative.
- **« Nouvelle discussion » en tête** de la navigation, avec son icône.
- **Fixtures** longue (3 paragraphes, 3 sources, citations multiples),
  multilingue (français, anglais, allemand, japonais, arabe) et à source unique,
  choisies de façon déterministe selon le rang du tour.

### Changé — règle assumée

Un seul tour est en vol à la fois. Avant, une nouvelle question **annulait**
silencieusement la précédente ; avec un fil visible, cela ferait disparaître une
question sous les yeux de l'utilisateur. L'envoi est désormais **refusé avec un
message** (« une réponse simulée est en cours : patientez »), jamais en silence.

### Corrigé après revue visuelle des captures

Trois défauts qu'aucun des 30 tests navigateur ne voyait, trouvés en regardant :

- **Ponctuation détachée des citations** : « …passage précis  1  . » au lieu de
  « …passage précis 1. ». La marge droite du bouton de citation est supprimée.
  Verrouillé par un test qui **mesure** l'écart entre la citation et le nœud de
  texte suivant.
- **« Confidentialité » tronqué en « Confidential… »** dans la navigation :
  110 px de libellé pour 106 px disponibles à côté du badge « démo ». Marge
  horizontale de l'entrée ramenée à 8 px ; test qui compare `scrollWidth` et
  `clientWidth` de chaque libellé.
- **Trois glyphes radiaux presque identiques** dans la même fenêtre (Modèles,
  Paramètres, thème clair). « Modèles » devient une puce, « Paramètres » une
  roue dentée fermée.

### Vérifications de cette révision

`npm run verify` (jetons, `tsc --noEmit`, Vitest, build) : succès.
Vitest : **70 tests** (contre 37). Playwright : **32 tests** (contre 21), dont
axe sur les deux thèmes. Captures régénérées hors dépôt en 7 largeurs × 2 thèmes
× 5 états (accueil, réponse, abstention, panne, fil long), avec revue visuelle
du fil mobile/desktop et des états abstention/erreur. La capture du fil attend
la réponse du tour courant et cadre la troisième réponse : le test de
régression a d'abord observé 2 réponses pour 3 tours, puis 3 après correction.

### Différé — intégration continue

Le workflow frontend envisagé n'est **pas livré** dans cette tranche :
`.github/` est hors périmètre UI. Le fichier local non suivi
`.github/workflows/frontend-ui.yml` reste non suivi, sans staging ni suppression.
Une décision distincte sera nécessaire avant toute modification de CI.

### Risque visuel restant

Sur le Chromium local utilisé pour les captures, les glyphes japonais de la
fixture multilingue s'affichent en carrés à 320 et 1280 px. La fourniture de
polices locales et la validation de leurs licences sont différées ; aucune
police ou décision graphique n'a été ajoutée pour masquer ce constat.

### Périmètre inchangé

Toujours aucun appel réseau externe, aucun adaptateur HTTP, aucune persistance,
aucune police embarquée, aucune télémétrie, et aucune modification du moteur RAG,
des ACL, de Qdrant, des tests RAG ou des workflows existants.

## 0.2.1 — 2026-12-22 — Contre-revue d'ingénierie de v0.2

- Deux `submit` synchrones pouvaient créer deux tours, le premier restant en
  attente après annulation. Le ref de requête bloque désormais la réentrance
  avant la prochaine publication de l'état React ; le test navigateur reproduit
  l'orphelin avant correction et vérifie aussi qu'un tour suivant fonctionne.
- Sur mobile court (390 × 568), la troisième source ciblée était surlignée sous
  le bord du panneau, donc invisible. Elle est amenée dans la zone défilable à
  l'ouverture ; le test mesure sa position, et une capture a été examinée.
- Le tiroir superposé laissait Tab sortir du panneau sur `<body>` ; le clavier
  reste dans le tiroir jusqu'à fermeture et Échap rend le focus à la citation.
  Le panneau desktop non superposé ne prend pas ce verrou.
- La fixture japonaise reste illisible sur ce Chromium local sans police de
  repli adaptée ; elle n'est pas revendiquée comme prise en charge complète.

## 0.2.2 — 2026-12-23 — Tiroir de sources court et CI frontend

- Une contre-revue du 390 × 568 a montré que `scrollIntoView` rendait la source
  3 visible en faisant disparaître l'en-tête et la fermeture. Test de régression
  d'abord rouge ; seule la liste de sources défile désormais, avec l'en-tête
  hors de la zone défilante. Le même test vérifie la carte, le titre et la
  fermeture simultanément à 320, 360, 390, 430, 768, 1024, 1440 et 1920 px,
  puis actionne la fermeture au clavier et vérifie le retour du focus.
- Captures hors dépôt : huit largeurs × deux thèmes × cinq états, plus le
  tiroir source 3 en 568 px sur les quatre largeurs mobiles × deux thèmes.
  Les vues courtes Obsidian/Porcelain et la colonne desktop ont été regardées.
- Autorisation explicite obtenue pour `.github/workflows/frontend-ui.yml` : CI
  dédiée aux changements `frontend/` et `docs/ui/`, permissions lecture seule,
  installation depuis le lockfile, jetons/typage/Vitest/build, puis Playwright
  et axe. Aucun workflow RAG n'est modifié.
- Le script personnel `frontend/avant-capture.local.mjs` reste non suivi ; il
  n'est pas livré. Aucun moteur, donnée, ACL ou appel backend ajouté.

## 0.2.3 — 2026-12-24 — UI-002, première primitive

- `Button` centralise les variantes visuelles existantes (défaut, primaire,
  discrète) tout en conservant le bouton HTML natif, les attributs ARIA et les
  refs. Le type par défaut est `button`, et l'envoi du composer demande
  explicitement `submit`. L'indisponibilité reste `aria-disabled`, sans perte
  de focus ; la logique métier reste chez l'appelant.
- Actions migrées : envoi, menu de scénario, nouvelle discussion, fermeture
  des sources, réessai et reformulation. Les boutons spécialisés (citations,
  navigation, suggestions) restent inchangés.
- Tests écrits avant le composant : import absent (rouge), puis trois tests
  unitaires verts. `npm run verify` : 73 tests Vitest, typage et build OK ;
  Playwright : 43/43 OK (premier lancement interrompu par limite de temps
  après 34 succès ; second lancement complet). Aucun changement de jetons ou
  de CSS. Captures régénérées hors dépôt : 59 images mobile/tablette avant
  interruption par temps limite ; trois vues (panne mobile, panneau mobile,
  accueil tablette) examinées sans régression visuelle majeure.
- Pas d'API réelle, de réseau applicatif, ni de changement du moteur RAG.
- Double contre-revue en lecture seule : aucun bloquant ingénierie ou UX.
  Limites : `aria-disabled` n'empêche pas l'activation dans la primitive (le
  refus est la responsabilité explicite de l'appelant, couvert pour l'envoi
  actuel) ; la revue visuelle n'est pas une comparaison pixel à pixel et les
  réviseurs n'ont pas relancé les tests.

## 0.3.0 — 2026-12-24 — UI-003 « États interactifs des boutons »

Priorité 1 de la directive UI-002 : standardiser les variantes de boutons, les
icônes et les **états interactifs**.

### Le défaut mesuré avant d'écrire une ligne de code

Aucun bouton n'avait d'état de survol ni d'appui. Mesure du fond réellement
peint, au repos puis au survol, sur les deux thèmes : identique pour l'envoi,
« Nouvelle discussion », « Réessayer » et « Reformuler » — cinq commandes sans
le moindre retour au pointeur. Ce n'était pas un parti pris de sobriété
documenté, c'était un manque.

### Ajouté

- Deux jetons de couleur par thème : `surfaceHover` (`#212430` / `#EFEEE9`) et
  `accentHover` (`#B6AEFF` / `#5744B0`). Variation de luminosité du **même**
  violet minéral ; un test vérifie que la composante bleue reste dominante.
- Survol sur les trois variantes, appui marqué par la bordure d'accent. La
  variante discrète prend un fond **opaque** au survol, sans quoi le texte situé
  dessous transparaîtrait.
- `Button` gagne `iconOnly` : forme carrée 44 × 44 via `.button--icon`, et un
  **type** qui exige `aria-label` ou `aria-labelledby`. `composer__send` et
  `sources__close` n'ont plus de règle de forme propre.

### Décisions de retenue

- `@media (hover: hover)` : pas de survol sur pointeur grossier, où un `:hover`
  reste collé après le tap.
- `:not([aria-disabled='true'])` : une commande indisponible ne s'éclaire pas ;
  l'éclairer promettrait une action qui sera refusée.
- Aucun `transform` à l'appui : déplacer un bouton décalerait sa cible tactile
  sous le doigt au moment de l'appui.
- Transition limitée à `background-color` et `border-color`, neutralisée par
  `prefers-reduced-motion`.

### Trois défauts trouvés par les tests, pas par relecture

1. **Le générateur de jetons a une liste blanche de couleurs** : ajouter une clé
   de thème dans `tokens.json` ne suffisait pas, les variables n'étaient pas
   émises. Le test « expose chaque valeur dans les variables générées » l'a
   attrapé immédiatement.
2. **`iconOnly` n'avait pas été appliqué au panneau de sources** alors que
   l'outil de patch déclarait le fichier modifié. Le test navigateur sur la
   classe `button--icon` l'a révélé. Leçon : vérifier chaque section d'un patch
   multi-fichiers, pas seulement la liste des fichiers touchés.
3. Deux de mes propres tests mesuraient faux : le pointeur restait sur le bouton
   après le clic précédent (l'état « repos » était déjà l'état survolé), et une
   couleur était lue **pendant** la transition. Corrigés en retirant le pointeur
   explicitement, en figeant les transitions pour les mesures de couleur, et en
   lisant indisponibilité, survol et fond dans une **évaluation atomique** —
   sans quoi la latence simulée pouvait se terminer entre deux mesures.

### Vérifications

`npm run verify` : jetons, `tsc --noEmit`, **78 tests Vitest**, build — succès.
Playwright : **49 tests**, tous verts, dont axe sur les deux thèmes. Captures
avant/après des états de survol générées hors dépôt et **regardées** (sombre et
clair, envoi, nouvelle discussion, réessayer, reformuler).

Un test unitaire de cas limite de conversation a échoué deux fois pendant que la
machine était chargée, puis est repassé isolément et dans deux suites complètes
consécutives : flottement de charge sur un test temporisé, sans rapport avec
cette tranche. Signalé plutôt que tu.

### Périmètre inchangé

Aucun appel réseau, aucun adaptateur HTTP, aucune persistance, aucune police
embarquée, aucune télémétrie, aucune modification du moteur RAG, des ACL, de
Qdrant, des tests RAG ou des workflows. Thèmes, violet minéral, symbole à huit
rayons, corrections responsive et accessibilité clavier/tactile préservés.

## 0.3.1 — 2026-12-25 — Le survol n'est plus mesuré au milieu d'une transition

La CI a rejeté 0.3.0 : trois tests de survol verts en local, rouges sur le
runner. Trois explications ont été avancées, deux ont été **réfutées par la
mesure**, et seule la troisième tient.

### Cause réelle

`prefers-reduced-motion` ne supprime pas la transition : le bloc global de
`base.css` (ligne 1111) la ramène à `transition-duration: 1ms !important`. Une
transition de 1 ms reste une transition, et `getComputedStyle` en rend pendant
ce temps la valeur **interpolée**. Lue dans le même frame que le survol, la
couleur est donc encore celle du repos.

D'où la dépendance à la machine, et elle seule : sur l'ARM local, lent, un frame
s'intercale entre le survol et la lecture, la couleur est arrivée ; sur le
runner x86, rapide, elle ne l'est pas. Le même défaut existait en miroir au
*retrait* du pointeur, et c'est lui qui a fait échouer la variante primaire en
porcelain après le premier correctif : « repos » valait la couleur de survol.

Relevé en CI, qui tranche :

```
fond avant survol               : rgb(101, 82, 200)   (repos)
fond immédiatement après survol : rgb(101, 82, 200)   (inchangé)
fond après un frame rendu       : rgb(87,  68, 176)   (survol)
```

### Ce qui a été réfuté, et comment

- **« `@media (hover: hover)` ne s'applique pas sur le runner. »** Faux. Une
  sonde temporaire a relevé l'état réel côté CI : `hover: hover`, `pointer:
  fine`, `forced-colors: false`, la règle `.button--primary:hover:not(…)`
  présente dans le CSSOM sous un bloc média dont `matches` vaut `true`,
  `node.matches(…)` vrai pour la règle complète, et `--hermes-color-accent-hover`
  résolu. **Tous les relevés sont identiques en local et en CI** ; seule la
  lecture du fond diffère.
- **« La CI exécute le binaire allégé `chromium-headless-shell`. »** Vrai pour
  le binaire (vérifié dans `getExecutableName` de Playwright 1.66.1 : sans
  canal, un lancement headless le choisit), mais **sans effet sur le défaut** :
  la suite est verte en local avec le binaire exact de la CI.
- **Corollaire méthodologique** : l'affirmation « aucun binaire téléchargeable
  sur cet ARM », reprise sans vérification, était fausse.
  `npx playwright install chromium` fournit Chrome for Testing 161.0.8219.4 en
  `linux-arm64`. Le runner est désormais reproductible en local, ce qui a mis
  fin aux hypothèses.
- **`hover` et `pointer` ne sont pas émulables.** Ni `page.emulateMedia`, ni
  `Emulation.setEmulatedMedia` par CDP ne les modifient. `hasTouch` est la seule
  commande côté test, et elle se fixe à la création du contexte.

### Corrigé

- Toute mesure de survol attend **deux `requestAnimationFrame`** avant de lire
  le fond (`hoverAndPaint`), et tout retrait du pointeur fait de même
  (`retirerPointeur`). Un frame rendu se constate ; un délai se suppose.
- Le bouton momentanément indisponible attend lui aussi un frame : sans cela,
  son absence d'éclairage était constatée par paresse du moteur de rendu plutôt
  que par la règle CSS — un succès vacant.
- `hoverAndPaint` **vérifie `:hover`** dans la même évaluation que le fond :
  un fond inchangé ne peut plus confondre « règle morte » et « pointeur jamais
  arrivé sur le bouton ».
- `assertPointer` vérifie la capacité réellement annoncée, avec la version du
  navigateur dans le message. Sans lui, le test « pas de survol sur pointeur
  grossier » passait sur un navigateur où le survol n'existe nulle part, donc
  aussi avec une interface dépourvue de tout état.
- Ce test compare désormais deux contextes de **même largeur**, l'un tactile et
  l'autre non, le contexte à pointeur fin servant de témoin positif obligatoire.
- `playwright.config.ts` demande `channel: 'chromium'` hors `HERMES_E2E_CHROMIUM`
  pour exécuter le navigateur complet. Conservé pour la cohérence avec le
  navigateur local, mais ce n'est **pas** ce qui a corrigé le défaut.

### Vérifications

Playwright en local avec le binaire de la CI : 49 tests — succès. Le mécanisme
est en outre confirmé par la CI elle-même (relevé ci-dessus). `npm run verify` :
78 tests Vitest, typage et build — succès. Aucun changement de jeton, de CSS ou
de composant : ce correctif ne touche que les tests et leur configuration.

### Leçon

Deux explications plausibles ont tenu un commit chacune sans jamais être
mesurées. Ce qui a tranché, c'est une sonde qui relève l'état réel du runner et
un binaire de CI rendu reproductible en local — pas un raisonnement de plus.

## 0.3.2 — 2026-12-25 — Les sept bloquants de la contre-revue

Trois contre-revues en lecture seule (ingénierie, UX/direction artistique,
accessibilité/sécurité frontend) ont été conduites sur 20c20fe. Leurs constats
ont été **revérifiés en navigateur** avant correction : les valeurs citées
ci-dessous sont celles qui ont été mesurées, pas celles qui ont été supposées.

### Corrigé

1. **La garde `@media (hover: hover)` ne couvrait qu'un sélecteur sur six.**
   `.sidenav__item`, `.tile`, `.citation`, `.scenario__trigger` et
   `.scenario__option` vivaient hors du bloc : après un tap, la tuile de
   suggestion restait cerclée d'accent et désignait une commande déjà
   consommée. Les cinq règles rejoignent la garde. Le test ne regardait que
   `.composer__send` ; il couvre maintenant quatre familles, dans les deux
   thèmes, avec un témoin positif à pointeur fin.

2. **En Porcelain, `surface` et `surfaceRaised` valent tous deux `#FFFFFF`.**
   Le survol et l'entrée courante de la navigation étaient donc peints blanc
   sur blanc (1,00:1) ; en Obsidian l'écart valait 1,09:1, sous le seuil de
   1,1:1 que le design system se fixe. Ces états passent sur `surfaceHover`,
   le jeton créé pour ce piège et jusqu'ici utilisé une seule fois.

3. **L'en-tête mobile mesure 86,2 px, pas 64.** `layout.headerHeight` sert de
   décalage haut à quatre éléments en position fixe : les voiles et tiroirs
   démarraient 22 px trop haut, et le voile recouvrait « Démonstration · aucun
   moteur connecté » — la seule mention à l'écran disant que rien n'est réel.
   Nouveau jeton `layout.headerHeightMobile`, appliqué sous 680 px, et un test
   qui compare la hauteur MESURÉE au jeton à cinq largeurs.

4. **Le tiroir de navigation mobile n'était pas confiné.** Ni `role="dialog"`,
   ni `aria-modal`, ni piège à focus, alors que le tiroir de sources, lui, les
   avait. Relevé : après la dernière entrée, Tab atteignait le voile puis les
   quatre tuiles et le composer, masqués derrière lui. L'écoute du confinement
   est posée sur le **document** et non sur le tiroir : un gestionnaire porté
   par le tiroir ne voit rien tant que le focus est ailleurs, et ne peut donc
   pas rapatrier un focus resté dans l'en-tête — c'est exactement ce qui s'est
   produit au premier correctif, et le test l'a attrapé.

   Effet de bord révélé par là : `visibility` figurait dans le raccourci
   `transition` du tiroir. Propriété discrète, elle bascule à **mi-durée** —
   le tiroir restait donc invisible ~100 ms après l'ouverture et le focus posé
   dessus échouait en silence. Durée nulle nommée (`motion.instantMs`) au lieu
   d'un `0s` littéral, que le garde-fou des jetons a refusé, à raison.

5. **Les radios natives du menu de scénario mesuraient 13 × 13 px**, contre
   44 × 44 exigés sur les deux dimensions. Même traitement que le contrôle
   d'apparence : input conservé, effacé, étiré sur toute l'option, contour de
   focus reporté sur le libellé. Le test existant s'exécutait **panneau fermé**
   et ne mesurait donc rien ; le nouveau ouvre le panneau et vérifie d'abord
   qu'il compte bien trois radios.

6. **`busy` était dérivé deux fois, sur deux ensembles différents** : tous les
   tours dans `App`, le dernier seulement dans `HomeScreen`. Le second pilotait
   `aria-disabled` du bouton d'envoi, le premier refusait l'envoi : en relançant
   un tour antérieur, le bouton s'éclairait au survol puis refusait l'action.
   Une seule dérivation, descendue en propriété.

7. **Deux tests qui ne testaient rien.** `.turn__answer--abstention` n'existe
   dans aucun `src/` : l'assertion était vraie quoi qu'il arrive. Elle vise la
   classe réelle `.abstention`, avec un témoin positif sur `.failure`. Et le
   seul délai fixe du dépôt (`setTimeout(…, 600)`) laisse place à une latence
   injectée à zéro, précédée d'un témoin positif.

### Corrigé au passage, même famille que le point 3

Le voile était peint avec `--hermes-color-background` : sur Porcelain, dont les
surfaces sont déjà quasi blanches, il ne séparait rien. Mesuré sur capture, le
pixel de navigation entre panneau fermé et ouvert passait de (255,255,255) à
(251,250,248), soit un écart de 7 sur 255. Nouveau jeton `scrim` par thème :
l'écart mesuré passe à **117** en Porcelain et de 8 à 12 en Obsidian.

### Non corrigé, et pourquoi

- **L'élévation statique en Porcelain** (`surfaceRaised` sur `surface`) reste
  portée par la bordure. Obtenir 1,1:1 entre deux surfaces quasi blanches
  demanderait de griser Porcelain : ce serait un changement de direction
  artistique, pas un correctif.
- **Le contrôle d'apparence** distingue encore ses segments par la seule
  couleur. Y ajouter un indice de forme relève du dessin, pas de cette tranche.
- **Le durcissement des tests de survol** proposé en revue (`getAnimations()` +
  `Animation.finished` au lieu de deux `requestAnimationFrame`) n'est pas
  appliqué : l'argument est juste, mais c'est une refonte de l'outillage de test
  qui mérite sa propre tranche et sa propre vérification.
- **L'espace résiduelle entre la pastille de citation et la ponctuation** reste
  visible ; aucun test ne mesure ce rendu.

### Vérifications

78 tests Vitest, 57 tests Playwright (49 + 5 nouveaux dédiés aux corrections
+ 3 élargis), typage et build — succès en local avec le binaire de la CI.
Captures régénérées aux 8 largeurs, dans les deux thèmes, et comparées pixel à
pixel aux captures 0.3.1 conservées comme référence.

## 0.3.3 — 2026-12-26 — Finition Quiet Intelligence

Directive artistique validée après examen de 88 paires v0.3.1/v0.3.2 :
85/100 pour v0.3.2, 90/100 étant un OBJECTIF, non un résultat attribué.

- Polices Noto japonaises et arabes distribuées localement, notices SIL OFL 1.1
  incluses dans le build. Sous-ensemble japonais courant, non couverture CJK
  totale ; arabe complet. Passages `lang`/`dir=rtl`, citation arabe ouvrant sa
  source. Empreintes, provenance, poids et limites : `FONTS.md`.
- Accueil mobile densifié sans retirer ni la marque ni les mentions de
  simulation : 320 px affiche trois suggestions entières, 360 px en affiche
  quatre, toutes de 64 px de haut (cible ≥44 px). Tests à 390/430 px et sous
  viewport court de 568 px ; IME natif Android non exercé.
- Navigation compacte expérimentée puis retenue entre 681 et 848 px : rail
  72 px avec libellés courts visibles, noms accessibles complets, badges démo
  et commande d'expansion. À 768 px, largeur principale mesurée 520 → 696 px
  (+176 px / +33,8 %) ; lecture utile ≈472 → 648 px. Seuil 848 issu de la
  lecture principale minimale de 600 px avec colonne de 248 px ; retour au
  mode complet à 849 px. Interaction tactile et clavier, sources, redimensionnement
  et conversation conservée couverts par tests.
- Rythme éditorial : paragraphes 12 → 16 px, interligne 1,6 → 1,72 ; réponses
  toujours sans carte. Source secondaire agrandie. Focus du composer toujours
  mesuré à 2 px, mais contour superposé à la bordure. Erreur dotée d'un intitulé
  visible ; abstention renforcée, sans ajouter de teinte ni changer la palette.
- 88 nouvelles captures appariées à la référence v0.3.2 et examinées sur une
  sélection mobile/tablette/desktop et sur les deux thèmes. Détail des mesures,
  limites et protocole : `REVIEW_033.md`. Le build JS+CSS+polices augmente de
  1 453 814 octets ; les polices sont chargées seulement dans le fil multilingue.
- Revue d'ingénierie indépendante : aucun bloquant ; trois réserves levées par
  des tests des bornes 681/848/849 px, l'assertion de présence des breakpoints,
  et la vérification des requêtes WOFF2 absentes avant le troisième tour puis
  servies localement en HTTP 200. Les blobs TTF/OFL amont concordent avec les
  quatre SHA officiels du commit épinglé (cf. `FONTS.md`).
- Test rouge puis vert sur le réessai d'un tour ancien : une seconde dérivation
  de `busy` subsistait dans `HomeScreen`, rendant le bouton d'envoi actif pendant
  le réessai. Elle a été supprimée ; 78 tests Vitest et 71 tests Playwright verts.
- Revue finale : un statut de tour ancien restait périmé pendant le réessai ; test
  rouge puis vert avec adaptateur différé et annonce du tour actif. La preuve
  transitoire est portée par ce test contrôlé, non par une attente temporelle E2E.

Aucun mode UI-005, backend, moteur RAG, GPU ou fusion automatique. La PR #159
reste ouverte pour la contre-revue artistique finale.

## Pré-fusion v0.3.3 — 2026-12-26 — Stabilisation après verdict artistique

Contre-revue artistique de **ChatGPT** après examen de 184 captures comparatives :
**90/100**, objectif atteint. C'est une appréciation de ChatGPT sur les captures,
pas une évaluation humaine ni une mesure de la CI. La fusion reste soumise à une
autorisation distincte du propriétaire du dépôt.

- Contraste de « Nouvelle discussion » vérifié à 1024 et 1920 px Obsidian :
  15,69:1 au repos (`rgb(241, 242, 245)` sur `rgb(23, 25, 31)`). Le blanc des
  captures initiales était une transition Porcelain → Obsidian saisie trop tôt ;
  l'interface elle-même tombait à 1,12:1 pendant 5 à 6 frames. Test rouge puis
  vert aux deux largeurs et dans les deux sens : transition instantanée ciblée
  sur ce bouton, palette inchangée. Le script de capture attend les transitions
  CSS ; 88 captures régénérées en scratch, anciennes archives conservées.
- Rail tablette : `aria-expanded` annonçait un panneau replié alors que la
  navigation restait visible ; `aria-controls` pointait sur le conteneur
  ancêtre du bouton. Suppression de ces attributs trompeurs ; noms d'action
  dynamiques conservés, clavier, focus, axe à 768 px replié/développé vérifiés.
- Mesures, limites et réserves consignées dans `PREFUSION_033.md`. Le premier
  lancement Vitest parallèle a subi huit dépassements de délai sur cet hôte ;
  exécution sérialisée : 78 tests verts, typage et build verts. 75 tests
  Playwright verts. CI `frontend-ui` (deux jobs) et `lock-install` vertes,
  lues séparément sur le SHA final `f5ecfab`.

Aucune nouvelle refonte, aucun backend/RAG/GPU et aucune fusion automatique.

## 0.3.x — 2026-12-26 — Clôture du cycle de finition artistique

La PR #159 est fusionnée dans `main` par le commit de fusion `3d0114a`, à partir
du SHA candidat `586958f`. `frontend-ui` (deux jobs) et `lock-install` ont été
lus **séparément** sur `3d0114a` : succès des trois. Vérification d'intégrité
par comparaison d'arbres Git : `rag_hermes/`, `tests/`, `scripts/`,
`manifests/`, `data/`, `qdrant/`, `AUDIT/` et `docs/security/` sont **inchangés
octet pour octet** ; la fusion ajoute 97 fichiers, tous dans `frontend/`,
`docs/ui/` ou le workflow `frontend-ui`, et ne modifie ni ne supprime aucun
fichier préexistant. Aucun appel réseau, aucune persistance et aucune URL
externe dans `frontend/src/` sur `main` fusionné.

Progression artistique du cycle, telle qu'appréciée par ChatGPT sur captures :
v0.3.1 **79/100**, v0.3.2 **85/100**, v0.3.3 **90/100**. Ces notes sont des
appréciations de ChatGPT après examen des captures comparatives, non des
mesures automatisées ni un audit humain d'accessibilité.

Le cycle de finition artistique v0.3.x est **clos**. Les réserves techniques
restantes sont suivies dans l'issue #165 et doivent être traitées avant
commercialisation, hors cycle graphique. Les travaux suivants relèvent de la
v0.4 et de sa feuille de route (`UI_ROADMAP.md`), sur branche distincte.

## v0.4.a — 2026-12-26 — Contrat d'adaptateur, analyse puis arbitrages

Analyse **statique** du moteur réel à `7578c49`, en lecture seule : aucun
fichier de `rag_hermes/` touché, aucune requête émise, aucun endpoint appelé.
Rapport : `V04A_CONTRAT.md`.

- Onze écarts relevés entre `API_CONTRACT.md` (écrit à `a85f639`) et le moteur
  d'aujourd'hui. Les plus structurants : `mode` obligatoire et immuable par
  conversation ; aucune capacité découvrable et modes dépendants de variables
  d'environnement ; **aucun en-tête CORS**, pré-vol `OPTIONS` en `405` ; aucune
  annulation serveur ; `404` volontairement ambigu ; citations sans score ni
  rang ; une fenêtre de candidats vide est une **panne 502**, pas une
  abstention. Taxonomie complète des 18 statuts dans le rapport.
- Un changement de surface depuis l'écriture du contrat : `ImportEvidenceError`
  rend désormais `502 backend_error` au lieu d'un `400` imputé au client.
- **Cinq arbitrages rendus** : ADR-01 même origine ; ADR-02 capacités
  conservatrices, `documents` et `auto` seulement ; ADR-03 jeton strictement en
  mémoire et écran de connexion locale ; ADR-04 « Masquer la réponse » sans
  prétendre annuler le calcul ; ADR-05 les trois niveaux ne changent que la
  présentation, un changement de mode moteur ouvre une nouvelle conversation.
- **Six exigences de durcissement** : validation à l'exécution et non au seul
  typage, erreur de protocole distincte pour un `200` non conforme, séparation
  stricte des trois natures de défaillance, neutralité des messages `404`,
  citations/extraits/URI traités comme données non fiables, aucune déduction de
  « traitement local » depuis l'adresse du serveur.

Aucune implémentation, aucun adaptateur HTTP, aucun assouplissement CORS ou CSP,
aucune modification du moteur RAG, aucun GPU, aucune fusion automatique.

## v0.4.a — 2026-12-27 — Adaptateur isolé sur fixtures

Première tranche de code après les ADR, limitée à `frontend/src/engine/` et à ses
tests unitaires. Aucun composant React, transport HTTP réel ou moteur RAG n'est
raccordé : l'interface visible reste la démonstration v0.3.3.

- Validation à l'exécution des réponses brutes (`parseTurn`) : modes, identité de
  conversation, citations, reformulation et contradictions. Un corps `200` non
  conforme est une erreur de protocole ; aucun score ni rang n'est fabriqué.
- Les URI de sources non HTTP(S) restent du texte non activable ; extraits et URI
  ne sont jamais interprétés comme du balisage par cette couche. Les fixtures
  portent explicitement une étiquette fictive.
- Abstention, panne backend et panne de transport ont des résultats disjoints ;
  le `404` reste neutre sur l'existence d'une conversation tierce.
- Machine de session en mémoire seule : jeton hors état sérialisable, purge et
  invalidation à la bascule d'identité, masquage sans annulation ni rejeu,
  conversation neuve à la bascule de mode, niveaux de présentation sans requête.
  Les tests rouges puis verts ont aussi couvert les réponses tardives après
  changement de mode/identité, les appels concurrents, les fermetures doublées
  ou sans identifiant et le masquage après réception.
- Typage et build verts ; 97 tests ciblés verts. Suite Vitest complète : 175
  tests verts. Playwright : 75 scénarios couverts ; un test axe Obsidian a échoué
  au premier passage sur cet hôte ARM puis passé isolément. Les 14 scénarios
  restants après interruption du lot ont été rejoués par fichiers avec succès.
  Aucun essai navigateur de la nouvelle couche isolée : elle ne change pas le DOM.

Pas de mise en production ni de connexion serveur dans cette tranche. L'essai
sur clavier Android natif et la revue humaine d'accessibilité restent ouverts
(issue #165).

### Contre-revue du premier candidat (`f5d2926`)

Revue d'ingénierie indépendante, statique, sans exécution : un bloquant de
compatibilité réelle et quatre écarts de robustesse. Correctifs testés en
rouge puis vert : `web_sources: null` est accepté et les fixtures documentaires
le reflètent ; `turn_index` commence à 1 ; une réponse générale ne peut porter
une citation documentaire ; seul `{closed: true}` confirme la fermeture ; un
code d'erreur imprévu ne traverse plus l'état exposé (liste de codes bornée).
Le contrat typé, les échecs et les frontières d'identité restent isolés du DOM.
Après ces corrections : 103 tests ciblés, 181 tests Vitest complets, typage et
build verts en local. La CI du SHA correctif doit être relue séparément avant
fusion ; la PR reste en brouillon.

### Seconde contre-revue — 2026-12-27 (`afd4ade`)

ChatGPT a signalé cinq risques résiduels par lecture statique. Chacun a été
reproduit par un test rouge, puis corrigé sans raccordement HTTP ou React :

- Fermeture : une panne de transport, ou un `200` au corps contradictoire,
  laisse désormais `closure: uncertain`. Aucun tour ni rejeu de fermeture dans
  ce contexte ; le changement de mode ouvre un nouveau contexte sans prétendre
  fermer l'ancien. Un refus serveur explicite reste distinct.
- Sources web : des sources non vides hors mode `websearch` sont une erreur de
  protocole. Les modes actuellement exposés (`documents`, `auto`) ne produisent
  pas de sources web ; l'ancienne fixture qui en ajoutait sous `documents` a
  été remplacée.
- Rang : vérifier `1` au premier tour, puis `n+1` seulement après un rang
  effectivement confirmé dans la même conversation. Un tour masqué mais reçu
  compte ; après un résultat inexploitable ou une issue inconnue, ne pas déduire
  le rang du nombre de tours locaux. Ce suivi reste privé à chaque contexte.
- État : `state()` copie les résultats imbriqués (citations comprises), et
  `ask()` ne renvoie plus une référence interne mutable.
- `Retry-After` : accepter seulement un nombre de secondes entier, sûr, entre
  0 et 86 400 ; toute valeur hors domaine est ignorée sans inventer de délai.

Vérifications locales sur cette tranche : 121 tests ciblés, 199 Vitest au total,
typage/build et 75 tests Playwright (32 + 43 par lots) verts. Ces tests
n'établissent ni une compatibilité HTTP réelle ni un audit humain d'accessibilité.
PR #168 maintenue en brouillon ; CI du nouveau SHA à vérifier séparément.

## v0.4.b — 2026-12-27 — Trois lectures adaptatives sur fixtures

Après fusion de #168 (commit de fusion `2c330750aa41f001781c4ba6c5cf4687148cd2b2`,
SHA candidat `efbb42887c3d9512d3ef6ee171858a29a443ae63`), les deux workflows
`frontend-ui` et `Lock install x86_64 Python 3.12` sont verts séparément sur le
commit fusionné. Les réserves pré-raccordement restent ouvertes dans #169.

L'UI v0.4.b ajoute un groupe radio Essentiel / Professionnel / Expert après
le premier tour. La réponse simulée et ses citations ne changent pas : seul le
niveau de détails visible varie. Les identifiants, modes et reformulations des
fixtures sont fictifs ; les informations manquantes sont explicitement
inconnues. Aucun transport HTTP ni raccordement au moteur isolé v0.4.a.
La palette Obsidian/Porcelain, le symbole et la présentation éditoriale sont
inchangés ; seules des règles de placement utilisant les jetons existants sont
ajoutées. Contrat et réserves : `docs/ui/V04B_ADAPTIVE.md`.

Tests : un test unitaire et un test navigateur ont d'abord échoué sur l'absence
de radio puis sur la cible tactile de 13 px ; correction puis 201/201 tests
Vitest, typage et build verts. Playwright : 81/81 tests en trois lots
(18 + 28 + 35), dont les nouveaux scénarios de changement de niveau,
conservation du fil, citations, reformulation, clavier, responsive et axe.
Les captures comparatives sont dans `docs/ui/captures/v04b/` (deux largeurs,
deux thèmes et trois niveaux, soit 12 images issues du vrai navigateur) ;
les variantes mobile/desktop et sombre/clair ont été ouvertes et relues.
Les essais Android natifs et l'audit humain demeurent dans #165 ; la PR #164
reste en qualification séparée, sans fusion implicite.

### Contre-revue ciblée de #170 — 2026-12-27

- La duplication `HomeScreen` / `projectTurn` est réelle, mais les deux
  contrats ne sont pas interchangeables : raccorder directement la fixture
  UI fabriquerait une session serveur. Une stratégie de convergence **sur
  fixtures et sans HTTP** est documentée dans `V04B_ADAPTIVE.md` et suivie
  dans #171. Elle n'est pas implémentée dans cette PR ; #169 reste le prérequis
  distinct du raccordement réel.
- L'abstention conserve sa présentation propre et l'action de reformulation ;
  les métadonnées des trois niveaux sont désormais rendues aussi pour elle.
  Connues dans une fixture injectée, elles sont affichées ; absentes, elles
  sont dites inconnues. Aucune source ni citation n'est créée. Tests RED puis
  verts en unitaires, plus contrôle navigateur à 360 px.
- Le service de démonstration partageait l'objet et les sources de la fixture
  entre appels. Un test de mutation du premier résultat a échoué ; chaque
  réponse et ses sources sont désormais copiées avant exposition, y compris
  entre instances du service.
- Les scénarios adaptatifs incluent 320 et 360 px : niveaux, texte et citation
  stables, cibles tactiles de 44 px, aucun débordement horizontal et contrôle
  axe. Aucun changement de palette ou de direction artistique.
- Contrôles sur ce correctif : 204/204 tests Vitest, typage et build verts ;
  84/84 tests Playwright en trois lots (21 + 28 + 35), dont les nouveaux
  contrôles d'abstention et des largeurs 320/360 px. La CI du SHA correctif
  reste à vérifier séparément après publication.
- Les douze PNG comparatifs existants (390/1280 px) sont archivés et vérifiés
  dans `/sdcard/Download/Quiet-Intelligence-v0.4.b.zip`. Les captures à 320 et
  360 px n'ont pas été ajoutées à cette archive ; ces deux largeurs sont
  vérifiées par les tests navigateur. La note artistique reste une appréciation
  à renouveler par revue humaine des images.

## Convergence frontend #171 — 2026-12-28 — Unification sur fixtures

Depuis le main contenant #170, une unique chaîne fictive produit le rendu :
corps brut → transport simulé → `createEngineSession` / `parseTurn` →
`projectTurn` → `toViewReply` → React. L'ancien `mockConversationService`
et son chemin parallèle ont été retirés après migration des tests de parité.
Le niveau de lecture reprojette le même tour validé ; il ne demande pas de
nouvelle réponse. Citations, URI affichée comme texte, abstention sans source,
reformulation confirmée (y compris `null`), modes et rangs restent distincts.
Au démontage, l'identité est purgée et le transport en vol invalidé ; aucune
réponse tardive ne revient dans le fil. Une panne de transport, y compris un
`AbortError` imprévu, ou un 200 invalide rend la session incertaine et bloque
l'envoi et le rejeu dans cette conversation. La contre-revue du candidat initial
a relevé ces deux défauts P2 et des clés de carte en collision pour des
citations répétant document et fragment : reproduits par tests RED puis corrigés
sans changement du contrat ni raccordement réel.

Les cas RED ont couvert la projection React, les contenus multisources, le
nettoyage au démontage, l'URI perdue dans le panneau, l'unicité des identifiants
de source et l'issue de transport incertaine. Le candidat initial a passé 215
tests Vitest, génération des jetons, typage et build. Après correction des trois
réserves de contre-revue, les 19 fichiers de tests unitaires ont passé 218/218
cas en deux lots (69 + 149), et jetons, typage, build restent verts localement.
Les nouveaux tests navigateur couvrent un fil de trois tours (dont réponse
longue multisource), les trois niveaux et les deux thèmes à 320, 360, 390,
768 et 1280 px : 10/10 verts en local ; la suite navigateur complète a passé
94/94 scénarios en local. Seize captures locales de la convergence (12 variantes
du fil et quatre panneaux de sources) ont été produites ; quatre vues du fil et
les quatre panneaux ont été effectivement ouverts, sans débordement visible sur
ces images. Le reste n'est pas une revue artistique exhaustive. La CI du SHA
final doit être vérifiée séparément ; la note artistique 90/100 reste
circonscrite aux douze captures v0.4.b examinées avant son dernier correctif.

Détails et limites : `docs/ui/CONVERGENCE_171.md`. Aucun HTTP réel, aucune
modification du moteur RAG, de CORS/CSP/ACL ni des datasets verrouillés. #169
reste obligatoire avant tout raccordement ; #165 suit les essais Android et
l'audit humain d'accessibilité. #164 reste une PR de sécurité distincte et
non fusionnée. Aucune fusion automatique de la présente tranche.

## #169-A/B — 2026-12-28 — Conception et revue statique avant raccordement

Après fusion de #172 en squash sur `main` au SHA
`4d18537038cb87608c87d09906c739dedfa96dee`, les jobs frontend-ui et
lock-install post-fusion ont été vérifiés verts et #171 clôturée.
`docs/ui/169_ARCHITECTURE_SECURITE.md` propose l'abandon conservateur d'un
contexte client à issue inconnue, sans prétendre le fermer côté serveur, puis
compare une consultation d'état et un reçu d'opération dans des tranches moteur
séparées. Le document traite les transitions, la première réponse perdue sans ID,
les risques d'identité/ACL/journaux/Host/CSP/assets, le protocole d'essais isolés
169-C et ses critères d'arrêt. Le serveur n'a pas été démarré ; aucun essai réel,
transport navigateur, modification du moteur ou assouplissement de protection.
L'incompatibilité possible entre l'actuelle CSP et les assets React est un
verrou de sécurité à résoudre en v0.4.d, non un contournement autorisé.
#164 et #165 restent distincts ; 90/100 concerne les anciennes captures.
Rapport documentaire à valider avant toute implémentation ou fusion.

## #169-D (étude) — 2026-12-28 — Livraison React sous CSP, sans changement de politique

`docs/ui/169D_LIVRAISON_CSP.md` énonce deux verrous distincts au SHA
`23c042d8eb696fd5af37dc537400f4a7e8b9f417` : aucune route ne sert les actifs du
build, et la politique partagée est taillée pour l'ancienne page à style en
ligne (`style-src 'unsafe-inline'` sans source de feuille externe, pas de
`font-src`, donc repli sur `default-src 'none'` selon MDN). Le bundle émis n'est
pas suivi par git : son incompatibilité reste **attendue, non observée**.
Quatre options sont comparées — service statique borné en même origine,
build sans feuille ni police externes, frontal loopback, assouplissement
refusé — avec recommandation bornée, protocole de validation à autoriser et
critères de refus. Aucun build, serveur, transport navigateur, ni modification
de CSP/CORS/hôte/moteur/datasets. Les polices locales relèvent aussi de #165 ;
169-D demeure NO-GO, le gel à la frontière du transport restant à garantir.

## #169-D (spécification) — 2026-12-28 — Option A retenue, rédaction seule

Le propriétaire a retenu l'option A après examen de l'étude : service statique
borné en même origine, polices Noto locales, thèmes et identité conservés,
protections d'hôte/CORS/ACL intactes, séparation des actifs et des opérations
authentifiées. `docs/ui/169D_SPEC_LIVRAISON_A.md` définit les deux familles de
réponses, la politique **visée** par famille (ancienne page inchangée, réponses
React avec `style-src 'self'` et `font-src 'self'` mais **sans** `'unsafe-inline'`),
la résolution des actifs par liste issue du build, les cinq contraintes de build
à vérifier et les tests de verrouillage à écrire en RED.

Aucune valeur de politique n'est modifiée, aucun code de livraison n'est écrit,
aucun build n'est servi, aucun serveur n'est démarré. L'option B reste un repli
non retenu, C est reportée, D refusée. L'implémentation exige une autorisation
distincte, la revue v0.4.d et les reçus du banc 169-C ; le raccordement 169-D
demeure NO-GO tant que le gel n'est pas garanti à la frontière du transport.
