# DESIGN_SYSTEM.md — Hermes « Quiet Intelligence »

**Référence commune. À lire et à mettre à jour AVANT toute modification visuelle**
(Hermes, ChatGPT, Codex ou humain). Toute valeur graphique vit dans
`frontend/src/design-system/tokens.json` ; ce document explique les règles, le
fichier porte les valeurs. Les deux changent ensemble, avec une entrée dans
`docs/ui/CHANGELOG.md`.

Version du système : **0.1.1** (tranche UI-001, après double contre-revue).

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

Contrastes mesurés par test automatisé (`tests/unit/tokens.test.ts`) : texte sur
fond, `muted` sur surface et `accent` sur fond sont tous ≥ 4,5:1 dans les deux
thèmes. Ce contrôle ne couvre pas toutes les combinaisons de l'écran ; il ne vaut
pas conformité WCAG complète.

## 4. Typographie

- Interface : `Inter` (fallback `system-ui`), graisse 550 pour les titres.
- Code : `JetBrains Mono`.
- Aucune police n'est téléchargée au runtime dans UI-001 : **aucun CDN**. La
  distribution locale des fichiers de police et la vérification des licences
  (Inter : SIL OFL ; JetBrains Mono : Apache 2.0 — à confirmer par un relevé de
  licence committé) restent à faire dans une tranche ultérieure. Tant que ce
  n'est pas fait, l'interface rend avec la pile système.

## 5. Espacement, rayons, mouvement

- Espacement : échelle 4 / 8 / 12 / 16 / 24 / 32 / 48 px (`--hermes-space-0..6`).
- Rayons : 8 / 12 / 16 / 18 px, plus `pill`.
- Mouvement : 150 / 200 / 250 ms. `prefers-reduced-motion: reduce` réduit toute
  animation et transition à 1 ms.
- Cibles tactiles : **44 × 44 px CSS** (`--hermes-touch-target`), vérifié par un
  test navigateur sur toutes les commandes visibles en 390 px. WCAG 2.2 AA exige
  24 × 24 px minimum ; 44 px est notre exigence produit, plus stricte.

## 6. Structure

- `header` (bannière) : bascule de navigation (petit écran uniquement), marque,
  état de démonstration, sélecteur d'apparence.
- `nav` « Navigation principale » : colonne fixe au-dessus de 680 px, tiroir
  hors-champ en dessous, fermable par Échap et par le voile.
- `main` : écran actif. Accueil = conversation simulée ; les autres écrans sont
  des `PlaceholderScreen` déclarés « démo ».
- Panneau de sources : colonne de droite sur grand écran, tiroir bas sur mobile,
  fermable par Échap.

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
  cadre direct (`:focus-within`), jamais le supprimer.
- Un panneau ou un tiroir **fermé** doit être retiré de l'ordre de tabulation et
  de l'arbre d'accessibilité (`visibility: hidden`, et non un simple décalage
  hors champ) : `aria-expanded="false"` doit correspondre à la réalité.
- Le retour du focus est obligatoire : fermer un panneau rend le focus au
  contrôle qui l'avait ouvert.
- Une commande momentanément indisponible utilise `aria-disabled`, pas
  `disabled` : désactiver un élément focalisé renvoie le focus sur `<body>` et
  l'utilisateur perd sa place.
- Cibles tactiles : **44 × 44 px CSS** sur les deux dimensions (exigence
  produit, au-delà du minimum WCAG 2.2 AA de 24 px).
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
