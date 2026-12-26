# Référence — kit « Hermes UI — Quiet Intelligence v0.1 »

Copie **non modifiée** du kit fourni par l'utilisateur et validé avec ChatGPT le
2026-12-18. Conservée comme référence de direction artistique et comme trace de
l'intention d'origine.

- Archive source : `Hermes-UI-Quiet-Intelligence-v0.1.zip`
- SHA-256 de l'archive : `a11579fdd5c7333b4b490147db77f4e880549ac3287b27c0d471869a90cd2f97`
- Contenu : 8 fichiers (instructions, README, tokens JSON, 4 documents, prototype HTML).

## Statut

Démonstration uniquement. `prototype/index.html` s'ouvre dans un navigateur sans
installation ; il n'appelle aucun backend et ses contenus sont fictifs.

**Ce n'est pas l'application.** L'implémentation vit dans `frontend/`, et c'est
`docs/ui/DESIGN_SYSTEM.md` qui fait foi en cas de divergence. Les écarts
délibérés entre ce prototype et l'implémentation sont consignés dans
`docs/ui/CHANGELOG.md`.

Vérifications faites sur ce prototype le 2026-12-20 : contrôle de syntaxe du
JavaScript (`node --check`, succès) ; ouverture réelle en navigateur ; navigation,
bascule de thème, envoi d'une question et ouverture de la source fictive
fonctionnent. Les boutons « menu » et « thème » y mesurent environ 35 × 40 px,
sous la cible produit de 44 px — corrigé dans l'implémentation.
