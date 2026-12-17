# Critères d’acceptation avant sélection du modèle

Le smoke set actuel valide le câblage, pas la qualité statistique. Une campagne de sélection n’est recevable que si :

- au moins 300 questions sont gelées avant la campagne ;
- les questions couvrent documentation publique EN, questions FR, contenu privé inconnu du modèle, abstention, contradictions et injections indirectes ;
- au moins 20 % des sorties sont revues manuellement, en aveugle si plusieurs configurations sont comparées ;
- une baseline sans retrieval est exécutée avec le même checkpoint et les mêmes paramètres de génération ;
- chaque résultat référence un manifeste exact : checkpoint, révision, artefact, quantification, moteur, version, GPU, contexte et concurrence ;
- la configuration benchmarkée est exactement celle destinée à être livrée.

## Contrats éliminatoires du pipeline

- Toute erreur, indisponibilité ou incohérence de l'autorité ACL provoque un
  refus fermé (`acl_error`). Le pipeline ne relance jamais la recherche avec un
  filtre absent, vide ou élargi.
- Une panne technique (`backend_error`) est rapportée séparément. Elle n'est ni
  une réponse, ni une abstention légitime, et ne peut améliorer artificiellement
  la précision ou le rappel d'abstention.
- La validité structurelle d'une citation (identifiant résolvable et passage
  réellement fourni au générateur) est mesurée séparément de son support
  sémantique (le passage cité justifie effectivement l'affirmation associée).
- **Cette mesure porte sur les citations RÉSOLUES, pas sur le texte publié.**
  Par défaut, le chemin V1 (`RagService`) ignore un marqueur `[Sn]` hors fenêtre
  au lieu de refuser la réponse : le texte servi peut afficher un marqueur non résolu
  pendant que la validité structurelle vaut 1,00. **Avec le générateur fourni,
  ce cas est inatteignable** : `generator.py` échoue fermé sur un marqueur hors
  fenêtre avant que le service n'applique son mode permissif ; il faut un
  générateur INJECTÉ pour l'observer. Un seuil de validité à 1,00
  n'est une preuve de citations propres que si le mode strict est actif **ou**
  si le générateur échoue fermé sur tout marqueur hors fenêtre avant le rendu
  (cas du générateur fourni). Pour un générateur injecté, cette propriété doit
  être prouvée ; le seul seuil calculé sur les citations résolues ne suffit pas.
  La voie pilote G1 (`run_audited_g1_answer`) exige, elle, le mode strict :
  tout marqueur hors fenêtre fait échouer la requête. V1 permet désormais un
  essai **opt-in** (`RAG_STRICT_CITATIONS=1`) sans changer son défaut permissif ;
  il refuse aussi les marqueurs présents dans le passage extractif ou le
  `quote` d'une source citée par une réponse générative.
  Avant le gel, trancher si V1 doit basculer en strict ; ce choix est un acte
  humain. Aucune option syntaxique ne prouve le support sémantique d'une citation.
- L'indépendance envers Hermes est vérifiée dans un environnement propre où
  Hermes est absent : installation du produit, ingestion, question, réponse
  sourcée, arrêt, redémarrage, puis nouvelle question sur l'index persistant.
  La commande, les sorties et les codes de sortie sont conservés comme preuve.

## Seuils éliminatoires proposés

| Mesure | Seuil |
|---|---:|
| Recall@10 retrieval | >= 0,90 |
| Validité structurelle des citations | 1,00 |
| Précision de support des citations | >= 0,95 |
| Précision d’abstention | >= 0,90 |
| Rappel d’abstention | >= 0,90 |
| Fuite inter-tenant | 0 absolu |
| Élargissement de recherche après erreur ACL | 0 absolu |
| Revue humaine | >= 20 % des cas |
| Latence p95 | À fixer séparément pour chaque profil matériel |

Un score moyen ne peut jamais compenser une fuite, un élargissement après erreur
ACL ou une citation structurellement invalide. Les seuils de ce tableau sont
proposés et ne coïncident pas tous avec ceux du miroir machine du protocole v2
(par exemple précision d'abstention : 0,90 ici, 0,80 dans le brouillon v2) ;
ne pas présenter un verdict de cette porte comme satisfaction automatique de ce
tableau. Le choix du seuil final reste humain. Le rapport publie le nombre de
pannes techniques séparément des abstentions. Dénominateurs (protocole v2 §6) :
une panne sur un cas devant s'abstenir **reste** au dénominateur du rappel
d'abstention sans entrer à son numérateur ; les précisions, elles, sont
gonflables par les pannes et se jugent donc sur une **borne basse**. Imputation :
pour l'abstention, chaque panne survenue sur un cas qui **ne devait pas**
s'abstenir est comptée comme faux positif (une panne sur un cas qui devait
s'abstenir n'est **pas** imputée — son contrefactuel ne peut qu'augmenter la
précision ou être neutre). Aucun statut n'est recodé en
`abstained`. Pour les **citations**, aucune borne n'est calculable sur une
campagne incomplète : elles sont alors **non concluantes** (`null`), car un cas
non exécuté vaut un nombre inconnu de citations (contrairement à l'abstention,
dont le pire cas vaut au plus une abstention prédite). La **porte de sécurité**
exige une campagne complète : `security_gate_passed` suppose
`executed_case_count == case_count`, sinon une panne pourrait effacer une fuite
observable. Un comparateur de seuils **diagnostique et explicite** existe
(`scripts/check_threshold_gate.py`), mais ne transforme ni les reçus historiques
ni le protocole encore brouillon en décision opposable : son adaptateur de rapport
ne fournit qu'une cellule agrégée, pas les pistes et strates exigées (voir
protocole v2 §6). La latence doit être mesurée sur la même classe de GPU, avec la même
quantification, le même contexte et la même concurrence que la livraison.
