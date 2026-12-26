# UI_ROADMAP.md

Aucune date imposée. Chaque tranche se termine par une double contre-revue :
ingénierie (architecture, code, tests, sécurité) et artistique/UX (esthétique,
ergonomie, fluidité, cohérence, simplicité).

## État au 26 décembre 2026

Le cycle de finition artistique **v0.3.x est clos**. La PR #159 est fusionnée
dans `main` (commit de fusion `3d0114a`, SHA candidat `586958f`), avec
`frontend-ui` et `lock-install` verts, lus séparément. Notes du cycle, telles
qu'appréciées par ChatGPT sur captures comparatives : v0.3.1 **79/100**,
v0.3.2 **85/100**, v0.3.3 **90/100**. Ce sont des appréciations sur captures,
pas des mesures automatisées ni un audit humain d'accessibilité.

Réserves techniques ouvertes, à traiter avant commercialisation : issue **#165**
(clavier Android natif, couverture japonaise, audit humain WCAG, archives de
captures, instabilité Vitest en parallèle sur hôte ARM).

**Aucune nouvelle refonte graphique n'est prévue.** La v0.4 est une tranche
d'enrichissement fonctionnel, construite sur l'identité Quiet Intelligence déjà
validée : Obsidian, Porcelain, violet minéral, symbole à huit rayons, sobriété,
citations intégrées, transparence sur les données fictives.

## UI-001 — Foundation & Design System — livré et fusionné

Coque responsive, navigation, composer, thèmes clair/sombre/système,
conversation simulée, panneau de sources (desktop) et tiroir bas (mobile),
états vide/attente/chargement/réponse/abstention/erreur, fixtures déterministes
étiquetées, navigation clavier et focus visible, tests unitaires, navigateur et
axe, captures aux 8 largeurs de référence.

Ajouts des tranches v0.3.2 et v0.3.3, également fusionnés : garde `hover: hover`
complète, jeton `surfaceHover`, en-tête mobile mesuré, confinement du focus du
tiroir, cibles tactiles du menu de scénario, dérivation unique de l'état occupé,
polices Noto locales sous SIL OFL 1.1, densité mobile, rail tablette 681–848 px,
rythme éditorial, distinction réponse/abstention/erreur sans dépendre de la
couleur, et stabilité du contraste pendant le changement de thème.

## UI-002 — Bibliothèque de composants et profondeur visuelle

Primitives extraites et documentées (bouton, champ, carte, tiroir, dialogue,
info-bulle), état vide illustré, micro-interactions, densité de lecture,
hiérarchie typographique affinée. Réévaluer Radix UI, Motion et Storybook selon
les critères de l'ADR-001.

État : seul le bouton visuel est extrait. Les autres primitives, l'état vide
illustré et la revue complète de UI-002 restent à faire.

## UI-003 — Branchement réel au moteur, derrière revue de sécurité

`HttpConversationAdapter`, gestion du jeton en mémoire, affichage de
`resolved_mode`, citations réelles, abstention et pannes distinctes, annulation,
gestion des limites de session. Prérequis : décision d'origine/CSP et revue de
sécurité dédiée.

## UI-004 — Documents et espaces

Import, bibliothèque, espaces de travail — **uniquement** si des endpoints
existent. Tant qu'ils n'existent pas, les écrans restent déclarés « démo ».

## UI-005 — Confidentialité et modèles

Statut local/distant **attesté par le backend** (sinon « inconnu »), sélection de
modèle si le backend l'expose, profils Essentiel/Professionnel/Expert.

## Feuille de route v0.4 — enrichissement fonctionnel

Ordre proposé, à valider avant toute implémentation. Chaque tranche garde les
mêmes interdits que v0.3.x : aucune donnée non étiquetée, aucune mesure non
mesurée, aucune garantie de confidentialité inventée, aucun GPU.

### v0.4.a — Préparer le raccordement sans le faire

Formaliser le contrat de l'adaptateur de conversation côté frontend : types
d'erreur distincts (réseau, autorisation, limite, abstention du moteur),
annulation propre, contrat de citation et de provenance. Toujours **zéro**
requête réseau dans `src/` ; l'adaptateur HTTP reste absent. Confronter
`docs/ui/API_CONTRACT.md` aux endpoints réels de `rag_hermes/` **en lecture
seule**, et documenter chaque écart au lieu de supposer.

Sortie attendue : contrat révisé, types d'erreur testés sur fixtures, liste
écrite des écarts entre contrat proposé et moteur réel.

**État : contrat consolidé dans `V04A_CONTRAT.md`** (analyse statique à
`7578c49`, aucune implémentation). Les cinq arbitrages sont **rendus** —
**ADR-01** même origine, **ADR-02** capacités conservatrices, **ADR-03** jeton
en mémoire avec écran de connexion locale, **ADR-04** « Masquer la réponse »,
**ADR-05** présentation ≠ conversation moteur — plus six exigences de
durcissement (validation à l'exécution, erreur de protocole distincte, trois
natures de défaillance séparées, `404` neutre, citations non fiables, aucune
déduction de traitement local). Trois constats structurants : `mode` est
obligatoire et immuable par conversation ; une fenêtre de candidats vide est une
**panne 502**, pas une abstention ; il n'existe aucune annulation côté serveur.

Suite : **tranche d'implémentation sur fixtures exclusivement** — types,
validation à l'exécution, trois natures de défaillance et tests contractuels
(erreurs, réponses malformées, changements d'identité, réponses tardives,
transitions de conversation). Aucun adaptateur HTTP réel.

### v0.4.b — Modes Essentiel, Professionnel, Expert (UI-005, partie interface)

Trois densités d'affichage d'une même réponse, **sans** inventer de capacité
moteur : Essentiel masque les détails secondaires, Professionnel est l'état
actuel, Expert expose sources, mode résolu et limites. « Hybride » ne doit
jamais être présenté comme le mode `auto` du moteur. Les trois modes restent
fictifs et étiquetés tant que le backend n'atteste rien.

Règle **ADR-05** : la requête envoyée au moteur est **identique** dans les trois
niveaux — ni session, ni budget, ni modèle ne changent. Ce sont des niveaux de
**présentation** d'une même réponse, jamais des profils de recherche ni des
niveaux de puissance. Aucun niveau n'affiche de score de confiance : le moteur
n'en expose aucun. La reformulation (`retrieval_question`) reste **consultable
dans les trois niveaux**, repliable mais jamais supprimée.

Un changement de **mode moteur** (`documents` ↔ `auto`) ouvre en revanche une
**nouvelle conversation** : les anciens tours restent affichés, marqués comme
appartenant à un contexte antérieur, sans transfert automatique.

Prérequis : v0.4.a, pour savoir ce que le moteur peut réellement attester.

### v0.4.c — Fiabilisation d'accessibilité

Traiter les réserves de l'issue #165 qui relèvent du frontend : essai sur
appareil Android réel avec IME, audit humain au lecteur d'écran sur le rail
tablette, le tiroir mobile et le panneau de sources, décision sur la couverture
japonaise. Aucun changement esthétique attendu.

### v0.4.d — Revue de sécurité préalable au branchement (UI-003)

Origine autorisée, CSP, gestion du jeton strictement en mémoire, comportement
en cas d'expiration, surface d'attaque du build. **Condition d'entrée** dans
UI-003 : cette revue doit être écrite et validée avant la première ligne
d'adaptateur HTTP.

## Au-delà

Internationalisation réelle et RTL complet, Tauri desktop / React Native mobile
(partage des tokens et contrats, pas nécessairement des composants), télémétrie
opt-in seulement.

## Objectifs de qualité (à mesurer, jamais à revendiquer d'avance)

Interaction visible < 100 ms, animations fluides sur les appareils cibles,
WCAG 2.2 AA audité humainement, zéro requête réseau non voulue, bundle maîtrisé.
Aucune de ces cibles n'est acquise aujourd'hui : seules les mesures publiées
dans le CHANGELOG font foi. Le poids du build a augmenté de 1 453 814 octets
avec les polices multilingues ; cette dette est documentée dans `FONTS.md` et
doit être rouverte à l'étape d'internationalisation réelle.
