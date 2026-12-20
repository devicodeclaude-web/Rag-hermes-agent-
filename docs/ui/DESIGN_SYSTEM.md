# DESIGN_SYSTEM.md — Hermes « Quiet Intelligence »

**Référence commune. À lire et à mettre à jour AVANT toute modification visuelle**
(Hermes, ChatGPT, Codex ou humain). Toute valeur graphique vit dans
`frontend/src/design-system/tokens.ts` ; ce document explique les règles, le code
porte les valeurs. Les deux changent ensemble, avec une entrée dans
`docs/ui/CHANGELOG.md`.

Version du système : **0.1.0** (tranche UI-001).

## 1. Intention

Positionnement : « Intelligence without compromise. Votre intelligence. Vos
connaissances. Votre liberté. »

Qualités visées : sobriété, densité maîtrisée, typographie soignée, mouvements
discrets, aucune promesse non prouvée affichée à l'écran.

## 2. Source unique des valeurs

`frontend/src/design-system/tokens.ts` exporte :

- `tokens.themes.obsidian` / `tokens.themes.porcelain` (couleurs) ;
- `tokens.spacing`, `tokens.radius`, `tokens.motion`, `tokens.touchTargetPx`,
  `tokens.layout`, `tokens.fonts` ;
- `themeCss()` qui **génère** les variables CSS consommées par les feuilles de
  style ;
- `contrastRatio()` utilisé par les tests de contraste.

Règle : **aucune couleur, taille, durée ou rayon en dur** dans un composant ou
dans `base.css`. Les feuilles ne lisent que `var(--hermes-…)`. Un test unitaire
vérifie que chaque valeur de thème apparaît bien dans le CSS généré.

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
- Focus visible partout (`:focus-visible`, contour accent, 2 px).
- Tout est atteignable et actionnable au clavier ; Échap ferme navigation et
  sources.
- `role="status"` annonce la phase (vide, attente, chargement, terminée,
  abstention, erreur) ; `role="alert"` pour l'erreur.
- Contrôle automatisé axe (`wcag2a`, `wcag2aa`, `wcag21aa`, `wcag22aa`) sur les
  deux thèmes : aucune violation `serious`/`critical`. **Un scan axe ne certifie
  pas la conformité WCAG 2.2 ; un audit humain reste requis.**

## 9. Procédure de changement visuel

1. Lire ce document ; 2. modifier `tokens.ts` (jamais le CSS seul) ;
3. mettre à jour ce document ; 4. exécuter `npm test`, `npm run typecheck`,
`npm run test:e2e` ; 5. regénérer les captures ; 6. ajouter une entrée datée dans
`docs/ui/CHANGELOG.md` ; 7. passer la double contre-revue (ingénierie + artistique).
