# Polices locales — v0.3.3

Sources exactes : dépôt officiel `google/fonts`, commit `d50d12f162efc7bde4ce60f64b03949c56c9f317` :

- `ofl/notosansjp/NotoSansJP[wght].ttf` — 9 589 900 octets ; licence exacte `ofl/notosansjp/OFL.txt`, Copyright 2014–2021 Adobe, Reserved Font Name « Source », SIL Open Font License 1.1.
- `ofl/notosansarabic/NotoSansArabic[wdth,wght].ttf` — 844 676 octets ; licence exacte `ofl/notosansarabic/OFL.txt`, Copyright 2022 The Noto Project Authors, SIL Open Font License 1.1.

Les quatre fichiers amont (deux TTF et deux OFL) ont été contrôlés contre les SHA de blobs de l'API GitHub sur CE commit : JP TTF `cdd8f083c1f5928ff3361f8cda4d3fc9462cbe89`, arabe TTF `f1d01edce4ebaedcbe9a06fc75fec07b304ec3df`, JP OFL `1c9f43281b8f216c5461fe9ac729afbade7724e4`, arabe OFL `14c589f6384505ede3f8e52627d397513af3662d` ; quatre concordances exactes avec les octets téléchargés. La transformation WOFF2 ci-dessous est locale et documentée.

Les deux textes intégraux de licence sont conservés dans `frontend/public/fonts/` : ils sont donc copiés dans `dist/fonts/` avec le build, sans requête externe. Les deux polices sont chargées depuis `frontend/src/assets/fonts/`, uniquement pour les paragraphes marqués `lang=ja` ou `lang=ar`. La pile de typographie latine de `tokens.json` est inchangée.

Transformation : `fonttools 4.69.1` avec Brotli, sans téléchargement de police au runtime. Pour le japonais : sous-ensemble des lignes 16–47 de JIS X 0208 (décodage `euc_jp`), hiragana, katakana, ponctuation japonaise, signes pleine chasse et caractères de la fixture ; suppression du hinting, conservation des tables de composition et de l'axe variable wght 100–900. 3 442 points de code couverts. Il ne s'agit PAS d'une couverture exhaustive du japonais : les caractères hors sous-ensemble utilisent le repli système et pourront nécessiter une autre distribution à l'étape d'internationalisation réelle. Pour l'arabe : conversion WOFF2 de la police entière, axes variables wght 100–900 et wdth 62,5–100, 1 561 points de code couverts. Les passages arabes portent `dir=rtl` ; les citations restent des boutons dans la phrase, activables au clavier.

Empreintes SHA-256 des fichiers distribués :

- `NotoSansJP-jis1.woff2` : `40b1ec56c7e2d0a9e0abc642156c55a65eae2b9974716ca3fbbb46cb1f5e564b` (1 088 388 octets)
- `NotoSansArabic.woff2` : `d3fdec8e6d2f89bb3f37bd3e47b6206befbb2e7402d8e1b6fca9fe8a666dbbb4` (361 492 octets)

Poids des assets build : v0.3.2, JS + CSS = 267 015 octets ; v0.3.3, JS + CSS + deux polices = 1 720 829 octets, soit +1 453 814 octets. Les polices totalisent 1 449 880 octets et ne sont chargées que lors de l'affichage du troisième type de réponse. Les licences ajoutent 8 770 octets au répertoire `dist/fonts/`. Poids mesuré sur le build local ; pas une mesure de trafic mobile ni une promesse de performance.

La capture `fil` montre les glyphes japonais et arabes dans les deux thèmes ; le test navigateur vérifie la présence des faces chargées, l'absence de requêtes externes, `lang`/`dir`, la citation arabe cliquable, la source visée et le retour de focus. Une revue humaine et une validation sur appareil réel restent nécessaires avant de prétendre à une prise en charge complète des écritures CJK/RTL.
