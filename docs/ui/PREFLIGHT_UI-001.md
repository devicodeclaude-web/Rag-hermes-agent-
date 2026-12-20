# UI-001 — prévol (2026-12-20 UTC)

- Source distante `refs/heads/main` vérifiée par `git ls-remote origin` : `a85f639df681259344bb9a8e1a8289663ec26af7` ; `origin/main` local identique avant création.
- Checkout RAG original : `/root/work/Rag-hermes-agent-`, branche `fix/memory-import-provenance`, HEAD `8c51ad10936ab8b14a5d9267c5c52954896188ae` au prévol. Il comportait des changements suivis et des fichiers non suivis dans `data/review/`, notamment des fichiers nommés `*key.json`. Leur contenu n'a pas été consulté ni transféré. État potentiellement évolutif en parallèle.
- Nouveau worktree : `/root/work/Rag-hermes-agent--ui` ; branche `feat/ui-quiet-intelligence` créée à partir du SHA distant ci-dessus. `git status --short --branch` du nouveau worktree ne montrait aucun changement lors de la création.
- Kit source externe : `/root/work/hermes-ui-v0.1`, hors des deux worktrees. Seuls les éléments explicitement sélectionnés seront copiés dans `frontend/` et `docs/ui/`.
- Périmètre autorisé : `frontend/` et `docs/ui/` exclusivement. Environnement npm installé uniquement sous `frontend/`, sans copie d'`.env`, de jetons, de données de revue ni de configuration privée RAG.
- Avant publication : contrôler la liste des fichiers indexés, inspecter l'absence de secrets, interdire `git add -A`, vérifier le diff contre le SHA de départ et l'état distant.
