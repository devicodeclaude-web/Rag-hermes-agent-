# Quiet Intelligence v0.3.3 — rapport de pré-fusion

Décision artistique communiquée par l'utilisateur : ChatGPT a examiné 184 captures comparatives et attribué **90/100** à la v0.3.3 (v0.3.1 : 79 ; v0.3.2 : 85). Il autorise la stabilisation, pas la fusion. Ce score est une appréciation artistique externe rapportée par l'utilisateur, non une mesure automatisée ni un nouvel audit effectué ici.

## Contraste « Nouvelle discussion » — Obsidian, 1024 et 1920 px

Le blanc visible dans les anciens PNG venait d'une capture prise pendant la transition Porcelain → Obsidian. La contre-revue a aussi identifié un **vrai défaut transitoire dans l'interface** : le texte basculait immédiatement vers `rgb(241, 242, 245)` tandis que le fond animait encore depuis le blanc. Mesure navigateur indépendante aux deux largeurs : contraste minimal **1,12:1 pendant 5 à 6 frames**, puis **15,69:1** au repos (`rgb(241, 242, 245)` sur `rgb(23, 25, 31)`). Test navigateur écrit d'abord et observé rouge aux deux largeurs. Correction ciblée : la durée de transition de `.sidenav__new` devient `motion.instantMs` ; palette, taille, disposition et autres commandes inchangées. Le même test vérifie les passages Clair → Sombre et Sombre → Clair et passe désormais aux deux largeurs. Le script de capture attend les transitions CSS finies après changement de thème ; ses 88 captures régénérées en scratch ont été produites sans erreur et les vues 1024/1920 ont été examinées. Deux PNG de preuve mis à jour se trouvent dans `/sdcard/Download/Quiet-Intelligence-v0.3.3-Obsidian-{1024,1920}-contraste-verifie.png`. L'archive artistique précédente reste conservée, non réécrite ; elle porte l'artefact historique.

## Commande d'expansion du rail à 768 px

Le rail et les liens de navigation étaient toujours présents même repliés. L'ancien bouton portait pourtant `aria-expanded` et `aria-controls` pointait sur `#hermes-nav-drawer`, un conteneur **ancêtre du bouton lui-même**. Cette relation suggérait à tort l'ouverture d'un panneau caché. Le bouton garde ses noms d'action explicites (« Développer la navigation » / « Réduire la navigation »), mais perd ces deux attributs inexacts. Test rouge puis vert : nom accessible, action au clavier par Entrée, focus conservé, passage de 72 à 248 px, sources et conversation préservées. Audit axe spécifique à 768 px, rail replié **et** développé : aucune violation sérieuse ou critique. Aucun changement de dessin.

## Vérifications et réserves

- Source unique de jetons, typage, build et **78 tests Vitest** réussis en local avec `--maxWorkers=1` ; **75 tests Playwright** réussis, dont axe sur les deux thèmes et les deux états du rail à 768 px. Un premier lancement Vitest parallèle a dépassé le délai sur huit tests sans erreur d'assertion commune ; l'exécution sérialisée a passé les 78. Ce ralentissement local ne vaut pas échec fonctionnel confirmé.
- Aucun raccordement backend, aucune modification du moteur RAG, aucun GPU, aucune refonte. Les 88 paires v0.3.2/v0.3.3 précédentes sont conservées ; les nouvelles captures corrigent la preuve de transition, pas la note artistique attribuée.
- Réserves assumées : clavier virtuel Android natif non testé (viewport raccourci seulement) ; police japonaise sous-ensemblée, couverture CJK non exhaustive ; axe et test clavier ne remplacent pas un essai humain avec lecteur d'écran. L'archive artistique antérieure comporte toujours ses images transitoires, tandis que le script d'export est corrigé pour les futurs exports.
- Les workflows `frontend-ui` et `lock-install` doivent être lus séparément **sur le SHA final de ce rapport**, après publication. Leurs succès sur le SHA antérieur `64d95342d68e88c2041a020f9b9e95dd64b8d7c0` ne suffisent pas.

**PR #159 à maintenir ouverte et non fusionnée jusqu'à autorisation explicite.** Pas de tranche v0.4 dans cette opération.
