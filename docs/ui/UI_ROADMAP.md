# UI_ROADMAP.md

Aucune date imposée. Chaque tranche se termine par une double contre-revue :
ingénierie (architecture, code, tests, sécurité) et artistique/UX (esthétique,
ergonomie, fluidité, cohérence, simplicité).

## UI-001 — Foundation & Design System — livré (brouillon de PR)

Coque responsive, navigation, composer, thèmes clair/sombre/système,
conversation simulée, panneau de sources (desktop) et tiroir bas (mobile),
états vide/attente/chargement/réponse/abstention/erreur, fixtures déterministes
étiquetées, navigation clavier et focus visible, tests unitaires, navigateur et
axe, captures aux 8 largeurs de référence.

## UI-002 — Bibliothèque de composants et profondeur visuelle

Primitives extraites et documentées (bouton, champ, carte, tiroir, dialogue,
info-bulle), état vide illustré, micro-interactions, densité de lecture,
hiérarchie typographique affinée. Réévaluer Radix UI, Motion et Storybook selon
les critères de l'ADR-001.

En cours : la première extraction est le bouton visuel, sans modification de
la présentation ni des capacités de démonstration. Les autres primitives,
l'état vide illustré et la revue complète de UI-002 restent à faire.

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

## Au-delà

Polices distribuées localement avec licences vérifiées, internationalisation et
RTL, Tauri desktop / React Native mobile (partage des tokens et contrats, pas
nécessairement des composants), télémétrie opt-in seulement.

## Objectifs de qualité (à mesurer, jamais à revendiquer d'avance)

Interaction visible < 100 ms, animations fluides sur les appareils cibles,
WCAG 2.2 AA audité humainement, zéro requête réseau non voulue, bundle maîtrisé.
Aucune de ces cibles n'est acquise aujourd'hui : seules les mesures publiées
dans le CHANGELOG font foi.
