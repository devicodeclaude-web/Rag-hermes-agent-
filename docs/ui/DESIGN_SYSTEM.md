# DESIGN_SYSTEM.md — Hermes « Quiet Intelligence »

**Référence commune. À lire et à mettre à jour AVANT toute modification visuelle**
(Hermes, ChatGPT, Codex ou humain). Toute valeur graphique vit dans
`frontend/src/design-system/tokens.json` ; ce document explique les règles, le
fichier porte les valeurs. Les deux changent ensemble, avec une entrée dans
`docs/ui/CHANGELOG.md`.

Version du système : **0.3.3** (finition après validation artistique v0.3.2 ;
palette, marque et règles de démonstration conservées). La v0.4.b ajoute une
projection de lecture sans changer ces valeurs graphiques.

## 1. Intention

Positionnement : « Intelligence without compromise. Votre intelligence. Vos
connaissances. Votre liberté. »

Qualités visées : sobriété, densité maîtrisée, typographie soignée, mouvements
discrets, aucune promesse non prouvée affichée à l'écran.

## 2. Source unique des valeurs

La chaîne est à sens unique, et aucun maillon n'invente de valeur :

```
tokens.json  ──(scripts/generate-tokens-css.mjs)──>  tokens.generated.css
     │                                                      │
     └──(import typé)──> tokens.ts (tests, latences)         └──> base.css : var(--hermes-…)
```

- `tokens.json` : **la** source. Couleurs des deux thèmes, typographie,
  espacement, rayons, bordures, mouvement, opacités, tailles, mise en page.
- `tokens.generated.css` : fichier **généré et committé**, importé statiquement
  par `base.css`. Il porte un thème par défaut dans `:root` aligné sur
  `prefers-color-scheme`, afin que l'interface soit stylée dès la première frame
  peinte — y compris si le JavaScript échoue. Ne jamais l'éditer à la main :
  `npm run tokens` le régénère, et un test échoue s'il diverge de `tokens.json`.
- `tokens.ts` : accès typé aux mêmes données pour les tests et les durées de
  simulation, plus `contrastRatio()`.

Règles vérifiées automatiquement par `tests/unit/cssTokens.test.ts` :

1. aucune couleur ni longueur littérale dans `base.css`, hors dérogation
   déclarée nommément dans le test ;
2. aucune variable utilisée sans être déclarée, aucun jeton déclaré sans être
   utilisé — sauf l'échelle publiée, listée explicitement dans le générateur ;
3. les points de bascule des media queries sont égaux aux jetons de mise en
   page correspondants.

Les points de bascule ne sont **pas** émis en variables CSS : une media query ne
peut pas lire `var()`, et les exposer laisserait croire le contraire.

Points de bascule déclarés : `compactBreakpointPx` 380, `mobileBreakpointPx`
680, `sourcesColumnBreakpointPx` 1100.

Depuis la v0.2, `tokens.json` porte aussi un bloc `strokeWidth`. Ses valeurs
sont émises **sans unité** (`--hermes-stroke-icon: 1.6`) : une épaisseur de
tracé SVG s'exprime en unités de `viewBox`, pas en pixels CSS. Les suffixer en
`px` les ferait dépendre de la taille de rendu au lieu de la grille du dessin.


## 3. Palette validée (identité, ne pas changer sans accord)

| Rôle | Obsidian (sombre) | Porcelain (clair) |
|---|---|---|
| `background` | `#0C0D10` | `#F7F6F2` |
| `surface` | `#17191F` | `#FFFFFF` |
| `border` | `#292C35` | `#E3E2DE` |
| `accent` | `#A49AFF` | `#6552C8` |
| `text` | `#F1F2F5` | `#212229` |
| `muted` | `#A5A8B5` | `#646571` |

Ajouts techniques de la tranche UI-001, hors identité d'origine : `surfaceRaised`
(`#1E2129` / `#FFFFFF`) pour les élévations, `accentContrast` (`#0C0D10` /
`#FFFFFF`) pour le texte posé sur l'accent. Signalés comme écarts dans le
CHANGELOG.

Ajouts de la tranche UI-003, pour les états interactifs : `surfaceHover`
(`#212430` / `#EFEEE9`) et `accentHover` (`#B6AEFF` / `#5744B0`). Le survol est
une variation de LUMINOSITÉ du même violet minéral, jamais un changement de
teinte ; un test vérifie que la composante bleue y reste dominante. Deux
contrôles automatisés encadrent ces valeurs : contraste AA sur les paires
réellement composées au survol, et **écart perceptible mesuré** entre l'état de
repos et l'état survolé (≥ 1,1:1). Ce second contrôle existe parce que le piège
est réel : sur Porcelain, `surfaceRaised` vaut exactement `surface`, donc
réutiliser « raised » pour le survol n'aurait rien changé à l'écran.

Contrastes mesurés par test automatisé (`tests/unit/tokens.test.ts`) : texte sur
fond, `muted` sur surface et `accent` sur fond sont tous ≥ 4,5:1 dans les deux
thèmes. Ce contrôle ne couvre pas toutes les combinaisons de l'écran ; il ne vaut
pas conformité WCAG complète.

## 3 bis. Symbole de marque (v0.2)

Le symbole est un **SVG local, reconstruit** — `frontend/src/components/HermesMark.tsx` :
huit rayons partant d'un disque central clair, deux anneaux fins concentriques.

- Ce n'est **pas** l'actif d'origine. C'est une reconstruction géométrique faite
  à partir d'une capture ; elle est documentée comme telle et ne doit jamais
  être présentée comme le fichier de marque officiel.
- La géométrie vit dans le composant, en unités de `viewBox` ; les couleurs et
  les épaisseurs viennent des jetons via les classes `.mark__*` de `base.css`.
- Deux variantes : **statique** (en-tête, ligne d'attribution des réponses) et
  **animée** (accueil au repos uniquement). L'animation est une respiration des
  anneaux et un huitième de tour des rayons sur `motion.markBreathMs` (7 s) —
  volontairement à peine perceptible. `prefers-reduced-motion: reduce` la
  ramène à 1 ms par la règle globale.
- Aucun caractère typographique de substitution (le `✳` de la v0.1 est retiré),
  aucune ressource distante, aucun `<img>`, aucun `<use href>`.

## 4. Typographie

- La pile latine reste `Inter` (repli `system-ui`), sans distribution locale de
  cette police dans cette tranche ; le code garde `JetBrains Mono` en repli.
- Les seuls paragraphes japonais et arabes de la fixture utilisent des fontes
  Noto locales : sous-ensemble japonais courant et fonte arabe complète. Les
  deux notices SIL OFL 1.1 accompagnent le build ; sources exactes, couverture,
  empreintes et poids mesuré : `docs/ui/FONTS.md`. Aucun CDN ni fetch runtime.
  Le sous-ensemble japonais n'est pas une garantie de couverture CJK exhaustive.
- Les réponses longues utilisent une interligne éditoriale de 1,72 et un espace
  interparagraphe de 16 px. Elles restent sans carte ; les citations demeurent
  intégrées au texte. Les passages arabes portent `dir=rtl` et gardent leurs
  boutons de source actionnables.

## 5. Espacement, rayons, mouvement

- Espacement : échelle 4 / 8 / 12 / 16 / 24 / 32 / 48 px (`--hermes-space-0..6`).
- Rayons : 8 / 12 / 16 / 18 px, plus `pill`.
- Mouvement : 150 / 200 / 250 ms. `prefers-reduced-motion: reduce` réduit toute
  animation et transition à 1 ms.
- Cibles tactiles : **44 × 44 px CSS** (`--hermes-touch-target`), vérifié par un
  test navigateur sur toutes les commandes visibles en 390 px. WCAG 2.2 AA exige
  24 × 24 px minimum ; 44 px est notre exigence produit, plus stricte.

### Primitive de bouton (UI-002, première extraction)

`frontend/src/components/Button.tsx` compose les classes existantes `.button`,
`.button--primary` et `.button--quiet`, puis la classe locale de l'appelant.
Le composant garde le bouton HTML natif, son ref et ses attributs accessibles ;
son type est `button` par défaut, `submit` uniquement sur demande. Il ne porte
aucune logique de requête ou d'état métier. Une commande momentanément
indisponible reste focalisable via `aria-disabled` : l'appelant garde le refus
d'action et l'annonce explicative. Les boutons de citation, de navigation et
de suggestion ont une sémantique ou un dessin spécifique et ne sont pas migrés.

### États interactifs des boutons (UI-003)

Avant cette tranche, **aucun** bouton n'avait d'état de survol ni d'appui :
mesuré sur les deux thèmes, le fond peint au repos et au survol était identique
pour l'envoi, « Nouvelle discussion », « Réessayer » et « Reformuler ».

- **Survol** : fond `surfaceHover` (variantes défaut et discrète), `accentHover`
  (variante primaire). La variante discrète, transparente au repos, prend un
  fond OPAQUE au survol — un fond semi-transparent laisserait passer le texte
  situé dessous.
- **Appui** : la bordure passe à l'accent. **Pas de `transform`** : déplacer un
  bouton décalerait sa cible tactile sous le doigt au moment précis de l'appui.
- **`@media (hover: hover)`** : le survol n'existe que pour un pointeur fin. Sur
  écran tactile, un style `:hover` reste « collé » après le tap et ferait croire
  qu'une commande est encore active.
- **`:not([aria-disabled='true'])`** : une commande momentanément indisponible
  ne s'éclaire pas. L'éclairer promettrait une action qui sera refusée.
- La transition ne porte que sur `background-color` et `border-color`, sur
  `motion.fastMs`, et la règle globale `prefers-reduced-motion` la ramène à 1 ms.
  Exception ciblée : « Nouvelle discussion » utilise `motion.instantMs` pour
  ses deux transitions. Lors du changement de thème, son texte change de
  couleur immédiatement tandis que son fond interpolé restait provisoirement
  blanc avec texte clair (1,12:1, mesuré). Le fond et le texte basculent
  désormais ensemble ; les couleurs de repos et de survol sont inchangées.

### Bouton à icône seule (UI-003)

`iconOnly` est un **contrat d'accessibilité**, pas seulement un style : une
commande sans texte visible est muette pour un lecteur d'écran. Le TYPE de
`Button` exige donc un `aria-label` (ou `aria-labelledby`) dès que `iconOnly`
est vrai — l'oubli est une erreur de compilation, vérifiée par un test
`@ts-expect-error`, pas un défaut à découvrir à l'usage. La classe
`.button--icon` porte la forme carrée (44 × 44, sans rembourrage horizontal) ;
`composer__send` et `sources__close` n'ont plus de règle de forme propre.

## 6. Structure

- `header` (bannière) : bascule de navigation (petit écran uniquement), marque
  (symbole + sigle, **jamais masqués**, y compris à 320 px), état de
  démonstration, commande d'apparence segmentée à trois options.
- `nav` « Navigation principale » : colonne fixe au-dessus de 680 px, tiroir
  hors-champ en dessous, fermable par Échap et par le voile. « Nouvelle
  discussion » est **en tête** de colonne, avant les entrées d'écran.
- `main` : écran actif. Accueil = conversation simulée à **plusieurs tours**,
  empilés dans l'ordre ; les autres écrans sont des `PlaceholderScreen`
  déclarés « démo ».
- Composer : zone de saisie d'**une ligne au repos**, qui grandit avec le
  contenu jusqu'à `size.composerInputMaxHeight` puis défile ; bouton d'envoi
  **flèche** de 44 × 44 px avec nom accessible « Envoyer la question » ; réglage
  de scénario replié derrière un bouton. Entrée envoie, Maj+Entrée insère une
  ligne.
- Panneau de sources : colonne de droite sur grand écran, tiroir bas sur mobile,
  fermable par Échap. Chaque source y porte son numéro de citation.

### Présentation d'une réponse (v0.2)

- **Éditoriale, sans carte** : la réponse n'a ni bordure ni fond propre. Elle se
  lit comme un texte, précédé d'une seule ligne d'attribution. Un test navigateur
  mesure l'absence de bordure et de fond distinct.
- Les citations sont **dans** le texte : un marqueur `[n]` de la fixture devient
  un bouton numéroté, à l'endroit exact de l'affirmation, qui ouvre le panneau
  de sources sur la source correspondante (défilée dans la zone visible), et
  lui rend le focus à la fermeture.
  Un marqueur sans source est rendu en clair, jamais en faux lien.
- v0.4.b : après le premier tour, un groupe de radios natifs choisit Essentiel,
  Professionnel ou Expert. La réponse, ses citations et le fil restent les
  mêmes ; seules les métadonnées visibles changent. Essentiel replie la question
  recherchée dans un disclosure natif ; Pro affiche question, mode résolu et
  accès direct aux sources ; Expert ajoute les identifiants fictifs de document
  et fragment, le mode demandé et les limites. Les valeurs absentes sont
  marquées « inconnue(s) » ; aucune fiabilité ou provenance réelle n'est
  inférée de la fixture. La cible de chaque radio reste 44 × 44 px, le contour
  clavier est porté par son libellé et les options reviennent à la ligne sur
  les petits écrans. Palette et symbole inchangés.
- Un seul tour est en vol à la fois. Une seconde question pendant une requête
  est **refusée avec un message**, jamais en silence, et n'annule pas la
  précédente : annuler ferait disparaître une question du fil. Le verrou de
  réentrance est synchrone, car l'état React n'est pas publié entre deux
  événements `submit` dans la même tâche JavaScript.

### États de récupération (v0.2)

- **Panne** (`.failure`) : bordure pleine à l'accent, barre latérale marquée,
  `role="alert"`. Deux actions, toutes deux **réellement effectives** en
  simulation : « Réessayer » relance la même question sur le même tour,
  « Reformuler » la remet dans le champ et lui rend le focus.
- **Abstention** (`.abstention`) : bordure **pointillée**, ton neutre, pas
  d'alerte. Une seule action, « Reformuler », elle aussi effective.
- **Aucune action décorative.** Un bouton qui ne fait rien ment ; s'il ne peut
  rien faire, il n'est pas affiché.

### Mise en page responsive (v0.3.3)

- `tabletCompactBreakpointPx` : 848 ; entre 681 et 848 px, rail de 72 px
  (jeton `navCompactWidth`) avec libellés courts visibles, noms accessibles
  complets et commande pour développer la colonne à 248 px. Le seuil découle
  des mesures : `tabletReadingWidthPx` = 600, et 248 + 600 = 848 px ; sous
  849 px, la colonne complète laisse moins de 600 px à l'espace principal.
  À 768 px, 520 → 696 px en mode compact. Les écrans fictifs gardent leur
  badge « démo » sans survol. La navigation reste présente en modes compact et
  développé : le bouton annonce l'action « Développer » ou « Réduire », sans
  `aria-expanded`/`aria-controls` de panneau masqué. Focus clavier conservé ;
  axe vérifié dans les deux états à 768 px et dans les deux thèmes.
- Sous 680 px, l'accueil réduit la marque de 76 à 56 px et les tuiles de 76 à
  64 px de hauteur, sans toucher aux cibles minimales de 44 px ; les
  avertissements de simulation restent visibles. Le clavier virtuel est
  approximé en navigateur par un viewport réduit à 568 px, sans prétendre
  reproduire le clavier natif Android.

## 7. Règles de contenu (non négociables)

- Toute donnée affichée en UI-001 est **fictive et étiquetée comme telle**.
- Les écrans non implémentés portent la mention « Écran de démonstration :
  aucune donnée réelle. » et un badge « démo » dans la navigation.
- **Jamais** de chaîne de raisonnement affichée, de score de fiabilité inventé,
  de mesure de performance non mesurée, ni de promesse de confidentialité non
  attestée par le backend.
- Une **erreur** et une **abstention** sont deux états visuellement et
  sémantiquement distincts (`role="alert"` contre réponse en bordure
  pointillée). Une panne n'est jamais présentée comme une abstention.
- « Hybride » n'est pas un synonyme du mode `auto` du moteur : ne pas l'employer
  tant que le contrat backend ne le définit pas.

## 8. Accessibilité (exigences de la tranche)

- Repères : `banner`, `navigation` nommée, `main`, `complementary` nommé.
- Focus visible partout : contour accent de 2 px, **vérifié par mesure** sur
  chaque élément atteint au clavier. Un champ peut déléguer l'indicateur à son
  cadre direct (`:focus-within`), jamais le supprimer. En v0.3.3, le contour
  du composer se superpose à sa bordure au lieu de créer deux anneaux séparés ;
  son épaisseur de 2 px et sa couleur d'accent restent mesurées.
- Un panneau ou un tiroir **fermé** doit être retiré de l'ordre de tabulation et
  de l'arbre d'accessibilité (`visibility: hidden`, et non un simple décalage
  hors champ) : `aria-expanded="false"` doit correspondre à la réalité.
- Le retour du focus est obligatoire : fermer un panneau rend le focus au
  contrôle qui l'avait ouvert.
- Sur mobile, le panneau de sources superposé conserve le focus (panneau ou
  commande de fermeture) jusqu'à sa fermeture ; seule sa liste défile. Son
  en-tête et la fermeture restent visibles avec la carte ciblée, y compris à
  390 × 568 px. La carte ne doit pas être seulement surlignée sous le bord.
- Une commande momentanément indisponible utilise `aria-disabled`, pas
  `disabled` : désactiver un élément focalisé renvoie le focus sur `<body>` et
  l'utilisateur perd sa place.
- Cibles tactiles : **44 × 44 px CSS** sur les deux dimensions (exigence
  produit, au-delà du minimum WCAG 2.2 AA de 24 px). **Une exception assumée** :
  la citation en ligne, qui vit dans une phrase et dont l'agrandissement
  déformerait l'interlignage. Sa zone d'activation est élargie par un
  pseudo-élément et **mesurée** au seuil WCAG de 24 px par un test dédié.
- Le contrôle d'apparence utilise des **boutons radio natifs** (navigation par
  flèches, état coché et focus fournis par le navigateur), rendus transparents
  mais recouvrant toute leur option. Jamais `pointer-events: none` : le contrôle
  cesserait d'être actionnable tout en restant annoncé comme un radio.
- Une icône est **toujours** décorative (`aria-hidden`). Le sens est porté par
  le texte visible ou par le nom accessible du contrôle.
- Tout est atteignable et actionnable au clavier ; Échap ferme navigation et
  sources.
- `role="status"` annonce la phase (vide, attente, chargement, terminée,
  abstention, erreur) ; `role="alert"` pour l'erreur. Aucune commande ne reste
  muette : une question vide produit un message d'aide, pas un silence.
- Contraste : les neuf paires texte/fond réellement composées sont vérifiées au
  seuil AA de 4,5:1 sur les deux thèmes.
- Contrôle automatisé axe (`wcag2a`, `wcag2aa`, `wcag21aa`, `wcag22aa`) sur les
  deux thèmes : aucune violation `serious`/`critical`. **Un scan axe ne certifie
  pas la conformité WCAG 2.2 ; un audit humain reste requis.**

## 9. Procédure de changement visuel

1. Lire ce document.
2. Modifier `tokens.json` — jamais une valeur dans le CSS ou dans un composant.
3. Exécuter `npm run tokens` pour régénérer `tokens.generated.css` et le
   committer.
4. Mettre à jour ce document.
5. Exécuter `npm run verify` (jetons, typecheck, tests unitaires, build) puis
   `npm run test:e2e`.
6. Régénérer les captures (`npm run captures`) **et les regarder** : un test vert
   ne vaut pas une revue visuelle.
7. Ajouter une entrée datée dans `docs/ui/CHANGELOG.md`.
8. Passer la double contre-revue : ingénierie, puis artistique et UX.
