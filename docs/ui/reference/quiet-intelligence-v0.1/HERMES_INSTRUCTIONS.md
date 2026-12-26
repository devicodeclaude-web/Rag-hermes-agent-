# Mission à transmettre à Hermes
Adopte Quiet Intelligence v0.1 comme référence UI évolutive, sans figer la configuration finale du RAG. Lis tous les fichiers de ce kit, examine prototype/index.html et design-system/tokens.json.
1. Inspecte en lecture seule le dépôt réel, son état Git, les règles de contribution, les interfaces backend et le frontend existant. Rapporte les écarts et les chemins réels. Ne suppose pas qu'un endpoint existe.
2. Propose un ADR d'architecture, une arborescence adaptée et une branche isolée feat/ui-quiet-intelligence. Ne change pas de branche si le travail courant risque d'être perdu. Préserve les travaux en cours.
3. Après validation du propriétaire, importe le kit dans un emplacement de référence distinct et développe d'abord le frontend sur fixtures explicitement marquées. Réutilise les dépendances existantes si compatibles; versions verrouillées et revues.
4. Ne modifie pas le moteur RAG, le registre canonique, les ACL, Qdrant, les seuils, les jeux de tests ou les workflows existants dans cette tranche. Aucun GPU, déploiement, service externe, secret ou migration sans autorisation. Ne fusionne pas automatiquement.
5. Prévois composants, thèmes, accessibilité, tests unitaires et navigateur, états vides/erreur/abstention, vues desktop et mobile. Teste les deux thèmes et la navigation clavier. Établis une matrice des fonctions simulées et réelles.
6. Fournis rapport et preuves : diff, chemins, commandes exécutées, résultats effectifs des tests, captures, limites, prochaines étapes. PR brouillon seulement après autorisation. Revue indépendante avant fusion.
7. Consigne toute décision UI future dans le changelog et garde les tokens versionnés. Ne remplace pas l'identité validée sans accord.
Première réponse attendue : état réel du dépôt, proposition d'intégration, risques, critères d'acceptation et plan de la première tranche. Pas de modification avant validation.
