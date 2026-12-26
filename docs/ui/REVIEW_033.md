# Quiet Intelligence v0.3.3 — mesures et contre-revue

Référence avant : v0.3.2, SHA `a38e3f3bc5380a9ccbfb7e821290355ad8836cc5`, 88 captures conservées. Nouvelle série : 88 captures de mêmes noms. Les 88 paires ont été dénombrées et rapprochées automatiquement ; sélection mobile, tablette, fil multilingue et états Obsidian/Porcelain ouverte en pleine résolution. Aucun score artistique v0.3.3 n'est attribué par cette vérification technique.

## Mesures, Chromium Playwright complet, viewport 844 px de haut

| Largeur | Avant | Après | Mesure |
|---|---:|---:|---|
| 320 | 3e tuile finit à y=725,5 ; viewport du fil finit à 655,8 | 3e finit à 613,5 | trois suggestions entières avant le composer ; tuile 76 → 64 px |
| 360 | 4e tuile finit à y=756,0 ; viewport du fil finit à 679,8 | 4e finit à 628,0 | quatre suggestions entières |
| 390 | 4e finit à y=756,0 | 4e finit à 628,0 | aucune cible réduite sous 44 px |
| 430 | 4e finit à y=732,0 | 4e finit à 604,0 | quatre suggestions entières |
| 681 | espace principal 433 px | 609 px | rail 72 px, étiquette courte et badge « démo » |
| 768 | nav 248 px + principal 520 px, texte ≈472 px | nav 72 px + principal 696 px, texte ≈648 px | +176 px (+33,8 %) sur le principal ; +37,3 % sur le texte utile |
| 848 | principal 600 px en nav complète | principal 776 px en rail | seuil déduit du minimum choisi de 600 px sur l'espace principal |
| 849 | principal 601 px | inchangé : 601 px | nav complète rétablie |
| 1024 | principal 776 px | inchangé : 776 px | pas de changement desktop |

Le rail porte des libellés visuels courts, les noms accessibles complets, les badges démo, des cibles ≥44 px et une commande « Menu » qui développe la navigation. Vérifié par tests clavier, tactile sans survol, ouverture/fermeture des sources et changement tablette → mobile → tablette sans perte de la conversation. Ce seuil est une décision de design documentée, pas une constante induite par CSS ; la bascule 848/849 reste visuellement abrupte comme toute media query et mérite l'avis artistique final.

## Typographie, états et polices

- Réponse longue : écart entre paragraphes 12 → 16 px ; interligne 1,6 → 1,72 ; aucune carte ajoutée ; citations intégrées.
- Composer : contour de 2 px conservé, décalage 2 → −2 px pour éviter deux anneaux séparés ; couleur et contraste de la palette inchangés.
- Erreur : en-tête textuel « Erreur », bordure pleine avec bande latérale et `role=alert`. Abstention : intitulé renforcé, bordure pointillée neutre, sans alerte. Réponse : texte éditorial sans cadre.
- Japonais et arabe : fontes locales, glyphes vérifiés par la table cmap et les captures ; `lang=ja` / `lang=ar dir=rtl` ; citation dans le paragraphe RTL ouvrant sa source et rendant le focus. Détail des sources, licences, couvertures, tailles et SHA : `FONTS.md`. Aucun chargement de CDN observé. La pile latine d'interface est inchangée.
- Le build JS+CSS+polices passe de 267 015 à 1 720 829 octets : +1 453 814 octets, principalement les 1 449 880 octets de polices. Leur téléchargement est différé tant que le texte multilingue n'apparaît pas ; la distribution du build est néanmoins plus lourde.

## Vérification

`npm run verify` : 78 tests Vitest, typage et build verts. `npx playwright test` : 71 tests verts (dont axe dans les deux thèmes), après vérification des bornes du rail, du chargement différé des polices et d'un réessai sur un ancien tour. Ce dernier test a révélé une seconde dérivation de `busy` toujours présente dans `HomeScreen` ; elle a été supprimée, puis le test et la suite complète sont passés. 88 nouvelles captures produites par le navigateur Chromium complet. Les notices de licence OFL sont présentes dans `dist/fonts/`.

Le test de viewport raccourci à 568 px représente la perte de hauteur sous clavier virtuel, mais ne déclenche pas l'IME Android réel. Le comportement sur appareil et le rendu de caractères japonais hors du sous-ensemble ne sont pas certifiés. Les captures ne constituent pas une note artistique ; décision finale à ChatGPT. Aucun backend, moteur RAG, GPU ni fusion de PR.
