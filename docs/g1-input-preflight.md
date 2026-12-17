# G1 — prévol des entrées, pas une campagne

Avant de comparer G1 (R3 + ACL + génération + citations) à G0, lancer depuis la
racine du dépôt :

```sh
PYTHONPATH=. /root/work/venv/bin/python scripts/preflight_g1_inputs.py
```

Le script vérifie hors ligne : le snapshot de référence `human-154` (154 identifiants
uniques), son SHA-256 dans les deux reçus v2 consommables, les identifiants des
cas retrieval et la capture des **154 sorties textuelles G0** (réponses ou
abstentions, question, étiquette et texte non vide). Le drapeau `did_abstain`
doit correspondre au texte d'abstention après `strip()` ; les comptes et taux
d'abstention du rapport, ainsi que la liste des cas à relire, sont confrontés
aux sorties. Les champs `generation.temperature` et `generation.max_tokens`
doivent également respecter le décodage épinglé dans le manifeste. L'identité
déclarée du générateur G0 y est comparée. Chaque reçu doit aussi attester le
**chemin et le SHA-256 de son manifeste local à chemin fixe**. Le manifeste
G0 doit lui-même déclarer `classification=infrastructure_smoke_only` et
`protocol.configuration=G0` ; il refuse les constantes JSON non standard
(`NaN`/`Infinity`), sans vérifier les clés dupliquées ni les débordements
de nombres annexes. Le bloc `corpus` du rapport G0 doit désigner ce même
snapshot et sa classification doit rester « essai d'infrastructure, pas
benchmark qualité ». Les statuts des rapports retrieval et G0 doivent indiquer
une exécution complète (distincte du statut de l'enveloppe v2). Le rapport G0
doit avoir `generation_failures = 0` et `total = 154` en face des 154 verbatims :
sinon un rapport prétendant 154 pannes et 154 réponses passerait. L'identité du
générateur est comparée sur `repo_id`, `revision`, `engine`, `quantization`,
`served_model_name` et `decoding`, chacun devant être **présent et non vide dans
le manifeste** — une clé absente des deux côtés ne vaut pas une concordance.

Portée exacte des garanties : un reçu v2 dont le rapport a été modifié **sans
recalcul de son hash** est rejeté, mais un rapport réécrit *avec* son hash
recalculé reste un reçu v2 valide — le hash protège l'intégrité, pas la
provenance. Il ne vérifie pas non plus que les fichiers locaux sont encore ceux
d'un commit donné : les hashes sont comparés aux reçus, pas à une ancre externe.
De même, l'identité du modèle servi est **déclarée par l'opérateur**,
jamais prouvée cryptographiquement. Les révisions de code des deux campagnes
peuvent être différentes : on exige une révision de forme SHA-1, sa cohérence
interne et le **même dataset en octets**, pas le même commit ni sa présence
vérifiée dans git. Le prévol ne compare pas `job_id` ni le statut de gel du
protocole entre manifeste et rapport ; ces champs demandent une vérification
séparée avant toute mesure pré-inscrite.

Ce prévol ne donne jamais un feu vert G1 : même `inputs_aligned=true` ne prouve
ni l'index interrogé, ni le filtrage ACL, ni les vecteurs, ni la qualité des
réponses. L'ancien rapport BGE-M3 sur 154 cas est un **composant retrieval en
mémoire**, pas une campagne générative G1, et son seuil de qualité n'est pas une
preuve de production. Le jeu QA actif de 300 cas est une piste distincte du
snapshot `human-154` utilisé ici.

État à revérifier à chaque reprise : les reçus v2 BGE-M3 et G0 sont présents
et lisibles par `load_consumable_receipt_v2`. Le reçu G0 contient les **154
sorties textuelles** ; son statut reste `infrastructure_smoke_only` et
`quality_gate_passed=false`. Sur l'état courant, le prévol retourne
`inputs_aligned=true`, `dataset_cases=154`, `blockers=[]` et le code 0.
L'ancien constat `missing_verified_g0_receipt` ne s'applique plus. Cet
alignement ne transforme ni G0 en benchmark de qualité ni les sorties G0 en
candidats à reclasser ; il ne constitue pas un reçu G1.

Le premier reçu G1 **historique**, daté du 13 décembre 2026, est suivi dans
`data/results/g1_human_154_execution_receipt.json`. Vérifié séparément par
`scripts/summarize_g1_receipt.py`, il porte 154 cas : 31 réponses, 22 abstentions
et **101 `backend_error`**. Les `failure_code` de cette version ancienne sont
absents (`diagnostics_available=false`) : le résumé n'en déduit aucune cause
**pour cet essai**. Cela n'exclut pas un diagnostic dans un essai ultérieur.
Le rapport marque `quality_gate_passed=false` et `security_gate_passed=false`
(campagne incomplète). Le prévol ci-dessus aligne G0 avec le reçu **retrieval**,
pas avec ce reçu G1 ; il ne change pas le verdict de cet essai historique.

Après cet alignement, l'ordre de travail G1 est :

1. **Câblage CPU existant** : la fenêtre candidate G1 et
   `run_bound_audited_g1_campaign_with_records` couvrent R3 dense+sparse/RRF,
   barrière ACL canonique, reranking, génération citée et audits d'ouverture/
   clôture sur un même runtime Qdrant. Les tests CPU utilisent aussi des
   composants factices : ils ne prouvent pas l'exécution des vrais modèles.
2. **Runner autonome existant, non exécuté sur GPU ici** :
   `scripts/run_g1_campaign.py`, `scripts/run_g1_campaign_with_receipt.py` et
   `manifests/gpu/g1-human-154.json` préparent une campagne G1 avec captures
   par cas et reçu `gpu_execution_receipt.v2`. Leur lancement externe, les
   variables nécessaires et la vérification du reçu sont décrits dans
   `docs/g1-campaign-runbook-fr.md`. Un chemin de staging ou un rapport CPU
   n'est pas le reçu consommable d'une campagne GPU/Qdrant.
3. **Preuves externes encore nécessaires** : ingérer le corpus figé dans
   Qdrant, épingler l'empreinte du snapshot d'index, empêcher les écritures
   durant la campagne, contrôler les octets BGE chargés et établir séparément
   l'identité du checkpoint réellement servi par le générateur. L'audit G1
   compare les points et payloads, **pas les vecteurs** ; il n'empêche pas à
   lui seul les écritures. Tout **nouvel** essai G1 exige son propre reçu,
   rapatrié et vérifié par `load_consumable_receipt_v2` avant tout bilan ;
   le reçu historique incomplet ne peut pas le remplacer.
4. **Comparaison de qualité distincte** : même jeu de cas, protocole gelé en
   amont et revue humaine aveugle des réponses/citations. Une exécution G1 sur
   `human-154` sous le protocole v2 encore brouillon reste un essai
   intermédiaire, pas une mesure de qualité pré-inscrite. Les seuils et le gel
   nécessitent leurs validations humaines ; la piste privée finale reste
   à qualifier séparément.

Ne pas relancer G0 à cause de l'ancienne mention de reçu absent, ni louer un GPU
pour « finir d'écrire » un runner déjà implémenté. Ne pas assimiler le prévol
ou les tests CPU à une preuve GPU/Qdrant.
