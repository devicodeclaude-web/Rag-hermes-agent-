# Prévol CPU du micro-diagnostic G1 — 23 décembre 2026

**Verdict : GO uniquement pour la vérification CPU et le transport factice ; NO-GO pour appeler un modèle, louer un GPU, ou conclure sur la qualité.** Le programme `scripts/run_g1_micro_diagnostic.py` est un noyau de test et un prévol local sans lanceur réseau. `python scripts/run_g1_micro_diagnostic.py` n'appelle aucun endpoint ; il imprime un prévol JSON avec `go_live=false` et `model_calls=0`.

Correctifs du 22 décembre 2026, après contre-revue indépendante du SHA
`9b7eaf551b73e22abf6e557c2bdb0eba1ad501c9` : la complétude du journal ne se
déduit plus du seul marqueur, et le verdict `citations` observé au seam est
rendu durable avant le cas suivant (détails en section « Journal privé »).

Seconde contre-revue indépendante, SHA `ca8ba40d6692fe1a28611493910fbcd69ec8909c`,
verdict **NO-GO** — deux bloquants corrigés ici : (1) le garde-fou de
contradiction `citations` était enfermé dans la présence d'un `answer_records`
de longueur huit, donc désarmé par un exécuteur qui omet ce champ ; il est
désormais **indépendant de ce champ**, et un `answer_records` malformé fait
échouer le run au lieu de le désarmer. (2) La complétude du **rapport privé**
était la constante `True` ; elle est maintenant **dérivée** par `_run_is_complete`
des mêmes observations que le journal. Corrigé au passage : l'observateur
d'étages installé sur l'exécuteur ne peut plus témoigner des étages du seam.

Quatrième contre-revue (PR #161) : le lecteur recoupe maintenant l'index de chaque
événement de phase (`stage.call`, distinct de l'indice d'invocation générateur),
les échecs des appels et les verdicts de citations avec les comptes du marqueur.
Un marqueur ne prouve toujours ni les sorties du modèle ni la provenance d'un
journal forgé. Le noyau refuse un rapport qui transforme une panne générateur
(HTTP inclus) ou un code de citation en réponse/abstention, et un ordre d'appels
incompatible avec les cas du lot figé ; un run sans témoignage suffisant reste
incomplet et ne reçoit plus de marqueur final. Le journal refuse toute écriture
après `run_complete`. La couture réelle a été vérifiée uniquement sur clients
Qdrant et transport HTTP factices : ses événements de phase et d'appel ont des
indices indépendants. Aucun réseau ni GPU n'est activé.

Réduction approuvée après la sixième revue : **instrumentation CPU et journal
durable, pas d'automate de transitions ni de moteur universel de journaux
forgés**. L'ordre réellement observé dans le pipeline audité est retrieval →
budget → rerank → generation → citations quand toutes ces opérations sont
atteintes ; une fenêtre vide n'appelle pas le générateur. `_STAGE_ORDER` et la
réconciliation tautologique du rapport après son écriture sont supprimés.
Les contradictions locales entre un échec au seam, son verdict de citation et
le statut terminal restent refusées. Voir `g1-micro-minimal-contract.md` pour
la matrice nominative des 14 falsifications historiques de la sixième revue.

Le rapport public sépare `execution_state=finished` (statuts terminaux
admissibles et verdict `citations` pour chaque cas ayant appelé le générateur),
`observations_partial` (les invocations/constats du lot ne sont pas tous présents),
et `integrity_state=verified` (forme structurelle et identité de l'inode écrit
vérifiées avant publication). Un appel sans verdict de citations interrompt le
journal et empêche tout rapport final, avec ou sans journal ; son absence n'est
jamais recodée en abstention. `complete` est un alias historique de couverture
des appels/observations du lot, **pas** de la fin de la campagne. Une fenêtre
vide correctement journalisée (`citations:not_applicable`, zéro appel) peut
donc être `finished`, `complete=false`, `observations_partial=true`. Une panne
instrumentale n'est ni abstention ni rapport final : journal partiel uniquement.
Le rapport est préparé en fichier
temporaire privé fsynché puis lié exclusivement sous son nom final, après les
contrôles ; un échec de préparation ou de publication ne laisse pas de rapport
final `complete=true`. La relecture isolée d'un journal
inconnu rend toujours `integrity_state=unverified` ; ce n'est pas une preuve
d'authenticité, même si les formes et comptes concordent.

## Reproduction

Depuis ce worktree (aucun appel réseau/GPU) :

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. /root/work/venv/bin/python scripts/run_g1_micro_diagnostic.py
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:tests /root/work/venv/bin/python -m unittest -q test_g1_micro_diagnostic
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:tests /root/work/venv/bin/python -O -m unittest -q test_g1_micro_diagnostic
PYTHONDONTWRITEBYTECODE=1 TMPDIR=/root/.hermes/cache/scratch PYTHONPATH=. /root/work/venv/bin/python -m unittest discover -s tests -q
PYTHONDONTWRITEBYTECODE=1 TMPDIR=/root/.hermes/cache/scratch PYTHONPATH=. /root/work/venv/bin/python -O -m unittest discover -s tests -q
```

Le prévol constaté : dix IDs dans l'ordre `m-004-en`, `m-004-fr`, `m-007-en`, `m-007-fr`, `m-014-fr`, `m-016-en`, `m-028-fr`, `m-064-en`, `m-077-en`, `m-130-fr` ; SHA-256 manifeste `68df1a8b766134182d6901d4ce949ebc8d4990829533ba2c59fb8f7cedc07f29`, dataset `4613e8b3b84fb7b24ad66cf01329f40d95934bec189fe7f6cddf1eb751c767d4`, corpus `af0631abbffaab14b180abc4531497665a6104d6685328d6abbe53a565c53866`. Ces trois empreintes concordent avec le reçu historique du 13 décembre, mais ce reçu n'atteste pas l'index **actuellement** servi. Son digest d'index historique `1bc022a3d07e7ce2273e087c8df79d8f41dab005174d6f7ada4c3e979d5d5849` et la révision de modèle **demandée** `a09a35458c702b33eeacc393d103063234e8bc28` sont affichés comme références, jamais comme attestations du serveur courant. Protocole local `51671e82c9055c657b684404eb64551ed4db21d4af110f2e50cb21cca8ebd8c3`, différent du protocole du reçu historique `02d363367f28af388a5327c9dc59ec6aa573580b38f289a83ad48af25f8aa781` : **pas de comparabilité présumée**. Aucune disponibilité d'index ou de checkpoint servi vérifiée.

Le noyau `run_micro` prend uniquement les cas du lot figé, borne les **invocations générateur** à une par cas (question unique par invocation), pose un délai réel process de 1 à 1 200 s et refuse les statuts terminaux incomplets, dupliqués ou hors vocabulaire. Lorsque le générateur est exactement `InstrumentedGenerator`, un second plafond de dix **tentatives au seam de transport HTTP** s'applique AVANT l'envoi : chaque tentative émise par le générateur, réussie ou non, consomme ce plafond. Ce nombre est exactement `len(IDS)`, et `tests/test_g1_micro_doc_code_agreement.py` fait échouer la suite si cette phrase et le plafond réellement posé divergent. Il ne borne QUE le seam : un callable de transport qui réessaie en interne n'est ni compté ni plafonné (mesuré en contre-revue : trois requêtes réelles par cas pour une seule tentative comptée au seam, soit `model_request_count` égal au nombre de cas), d'où `model_request_count_basis="transport_attempts"` et `model_calls_real_verified=false`. `generator_call_count` désigne les invocations, `model_request_count` les tentatives au seam (ou `null` si non instrumenté), `model_response_count` les retours du transport et `retry_request_count` les tentatives supplémentaires dans une invocation. Ces comptes ne prouvent **pas** qu'un modèle a réellement reçu un appel par cas. Aucun retry n'est ajouté par le noyau ou le générateur standard. `InstrumentedGenerator` conserve en mémoire privée la réponse HTTP brute (jusqu'au plafond du générateur), le contenu pré-rejet, la durée de l'appel, `usage`/`finish_reason` si fournis, et les codes `HTTP`, `TIMEOUT`, `DECODE`, `CITATIONS` ou `UNKNOWN`. Il n'infère jamais `CONTEXT`, `OOM`, `ACL` d'un message d'erreur libre. `run_micro_to_private` refuse un chemin relatif/dans n'importe quel worktree Git, un parent non privé ou une cible déjà présente et crée le résultat complet en mode 0600 ; le retour public contient seulement comptes de statuts, d'étages et d'appels, sans question, sortie, citation ni message d'erreur. **Ces tests simulent le transport ; ils ne prouvent aucun comportement du modèle.**

## Témoins positifs : le lot passe de huit à dix cas (23 décembre 2026)

Relecture CPU des DEUX reçus G1 avec `load_consumable_receipt_v2` (committé du
13/12, révision `8ad0c01` ; privé du 14/12, révision `55c583d`) : les deux
« contrôles répondus » du lot historique, `m-007-fr` et `m-077-en`, ont répondu
le 13/12 puis **échoué** le 14/12. Aucun des huit IDs figés n'avait donc
répondu dans LES DEUX campagnes, et seul `m-130-fr` (abstention) restait
stable. Sans témoin positif, un micro-run qui échoue partout ne distingue pas
« pipeline globalement en panne » de « ces cas-là échouent » : le run ne
répondrait pas à la question qu'il est censé trancher.

Le lot figé contient désormais `DIAGNOSTIC_IDS` (les huit cas historiques,
inchangés) plus `POSITIVE_CONTROL_IDS` = `m-016-en`, `m-014-fr`. Choix
déterministe et documenté : premier ID par ordre lexicographique de chaque
langue parmi les vingt cas `answered` dans les deux reçus. Les deux contrôles
devenus instables restent dans le lot comme cas diagnostiqués — ce sont les cas
les plus informatifs, puisqu'ils peuvent réussir et échouent quand même.
Sélection sur résultats historiques ⇒ **exploratoire, pas holdout** ; un témoin
vert ne démontre aucune qualité, il écarte seulement l'hypothèse « tout est
tombé ».

**Défaut latent corrigé au passage.** Le noyau compare les observations à `IDS`
position par position. Les huit IDs historiques se trouvaient déjà en ordre
lexicographique, exactement l'ordre dans lequel le pipeline audité émet ses
statuts terminaux : le contrôle passait donc par coïncidence. Ajouter deux IDs
hors de cet ordre l'a fait échouer immédiatement. `IDS` est maintenant
`tuple(sorted(...))` avec un commentaire disant que c'est l'ordre d'ÉMISSION,
et `tests/test_g1_micro_positive_control.py` verrouille cette égalité contre un
run réel de `_BoundFixture` (clients Qdrant factices, aucun réseau). Même
classe de défaut que la constante `_STAGE_ORDER` écrite à la main : une
cardinalité ou un ordre supposé plutôt que dérivé du site d'émission. Les
cardinalités littérales des tests sont désormais dérivées de `len(IDS)`.

## Raccordement au VRAI chemin audité (CPU, doubles uniquement)

`bind_audited_executor(**runtime)` rend l'exécuteur du noyau : il appelle
`scripts/run_g1_campaign.execute_g1_campaign` (donc
`run_bound_audited_g1_campaign_with_records` + `build_g1_report`), jamais un
`answer_fn` arbitraire. Le seam ne possède que deux choses — les cas du lot figé
(re-filtrés par `select_cases` au moment de l'appel) et le générateur borné —
et refuse qu'un appelant lui passe `cases`, `generator` ou `answer_fn` : tout le
reste du runtime (client d'audit, client de requête, collection, source
canonique épinglée, étage hybride, reranker, attestations) reste au propriétaire
du runtime audité. Aucune garantie n'est ajoutée ni relâchée : audit d'ouverture
avant tous les cas, audit de clôture avant le rapport, snapshot de provenance,
barrière ACL canonique et `CaseExecutionError` réservé restent dans le chemin
existant.

Vérifié sur CPU avec clients Qdrant factices, reranker/tokenizer factices et
transport HTTP factice : un statut terminal unique et ordonné par cas, rapport
réel (`configuration=G1`, `status=intermediate_g1_rag_campaign`,
`quality_gate_passed=false`), un rerank par cas, un audit d'ouverture et un de
clôture. **Aucun Qdrant vivant, aucun GPU, aucun appel modèle sur cet hôte** :
la couture est prouvée sur doubles, pas sur un index réel.

## Journal privé durable et progressif

`PrivateJournal(path)` crée le journal en `O_CREAT|O_EXCL|O_NOFOLLOW` mode 0600
sous un parent privé vérifié par descripteur, hors de **tout** worktree Git,
puis `fsync` l'entrée de répertoire. Chaque enregistrement est écrit en
`O_APPEND` et synchronisé par `fsync` **avant** que l'appelant
continue : une interruption conserve tous les enregistrements déjà acquittés.
`run_micro(..., journal=...)` écrit un enregistrement par invocation générateur
(case_id, index d'invocation, durée, `failed`, code de transport, `http_status`,
`usage`, `finish_reason`, sortie brute, tentatives/retours de transport) **dans le
`finally` de l'appel**, donc avant que le rejet strict des citations n'atteigne
l'adaptateur audité ; les événements `stage` sont également fsync au fur et à
mesure. `retrieval` couvre la récupération canonique, `budget` le contrôle des
paires après garde de provenance, `rerank` le score et sa validation,
`generation` l'invocation du générateur, `citations` la sortie validée ou un
code local exact ; un statut non attribuable reste `not_applicable`, jamais une
cause inférée. Les durées par événement (sauf citations après le rapport) restent
**privées** ; seuls les comptes d'étages vont au résumé. Un écart de provenance
hors de ces segments avorte sans reclassement. Le marqueur `run_complete` n'est écrit qu'après validation des statuts de tout le lot,
y compris quand aucune invocation n'a eu lieu. Il porte les comptes et le
nombre d'appels observés ; il ne valide pas à lui seul un appel par cas.

Un rejet de citation levé par le générateur **lui-même** est journalisé dans le
`finally` de son appel, donc avant que le cas suivant démarre ou qu'un `SIGKILL`
survienne : un run interrompu conserve le verdict `citations` réellement observé.
Un appel réussi n'en produit aucun à ce stade, car la barrière stricte en aval
n'a pas encore tranché ; son verdict est consigné après le rapport, et jamais une
seconde fois pour un cas déjà témoigné. Si le rapport publiait malgré tout une
réponse pour un cas dont le générateur avait refusé ses propres citations, le run
**échoue fermé** au lieu de produire un résumé contradictoire. Ce contrôle est
**indépendant du champ optionnel `answer_records`** : il compare le verdict
témoigné au seam au statut terminal de chaque cas, qu'un `answer_records` soit
rendu ou non. Un `answer_records` ABSENT n'autorise plus un run à aboutir
lorsqu'un appel reste SANS verdict `citations` : le run **échoue fermé** avant
toute publication, avec ou sans journal (voir le paragraphe sur
`execution_state` plus haut). Deux cas restent donc licites sans
`answer_records` : celui qui n'a jamais atteint le générateur, et celui dont le
générateur a refusé ses propres citations, puisque ce verdict `citations:error`
est alors déjà journalisé au seam. Un run abouti sans `answer_records`
n'implique donc PAS qu'aucun cas n'a appelé le générateur. En revanche un
`answer_records` PRÉSENT et mal formé — qui n'est pas une liste, ou dont la
longueur diffère de celle du lot — fait échouer le run, au lieu de désarmer
silencieusement le croisement ci-dessus. Une panne observée au seam reste au dénominateur : elle n'est
jamais republiée en réponse, ni recodée en abstention.

**Portée exacte de ce verdict de citations — réserve mesurée.** Hors du refus
du générateur observé au seam, le verdict est DÉRIVÉ du statut terminal déclaré
par l'exécuteur et de son `answer_records` ; le contrôle n'exige que la
PRÉSENCE d'un événement `citations` par appel, jamais une observation
indépendante de la citation. Un exécuteur injecté qui déclare un
`answer_records` aligné sur des statuts `answered` obtient donc un run accepté
sans apporter la moindre preuve de citation. Cette réserve est bornée : par
`bind_audited_executor`, le rapport provient du parcours audité réel, et ce
module décline explicitement d'attester un exécuteur injecté.

**Le marqueur `run_complete` est une déclaration, pas une preuve.**
`_journal_is_complete` n'annonce `complete=true` que si tous les `case_id`
attendus apparaissent **dans l'ordre figé de `IDS`**, avec des indices d'appel
`1..len(IDS)`, un compteur cohérent, et un événement `generation` **et** `citations`
pour chacun. Un journal sans aucun appel, aux identifiants dupliqués ou
réordonnés, ou privé d'un verdict d'étage, est donc rapporté **incomplet** —
notamment celui d'un exécuteur qui rendrait tout le lot en `answered` sans jamais
appeler le générateur. Un journal incomplet n'est pas réparé ni réinterprété.
**Le rapport privé n'a pas le droit d'en dire plus que son journal.** Son champ
`complete` est **dérivé** par `_run_is_complete` des observations du run — un
enregistrement d'appel par cas dans l'ordre figé de `IDS`, indices `1..len(IDS)`, et un
événement `generation` **et** `citations` par cas — et vaut donc `false` pour un
exécuteur qui ne rend aucun appel, comme pour un run sans aucune preuve de
citations. Aucun artefact ne déclare sa propre complétude par constante.

**L'observateur d'étages confié à l'exécuteur est restreint** à `retrieval`,
`budget` et `rerank` : `generation` et `citations` ne sont témoignés que par le
seam du noyau. Un exécuteur qui tente de publier lui-même un étage du seam fait
échouer le run, au lieu d'afficher un étage vert par cas sans aucun appel.

`read_private_journal` ouvre un fichier régulier 0600 avec `O_NOFOLLOW` sous
un parent vérifié par descripteur. Avant publication, la relecture compare
`(st_dev, st_ino)` au descripteur d'écriture toujours ouvert ; un lien symbolique
ou une substitution de chemin échoue sans laisser de rapport final. Cette
identité ne prouve pas qu'un auteur privilégié n'a pas altéré les octets du
**même** inode. `read_private_journal` rejoue un journal interrompu : la dernière ligne
partiellement écrite est signalée (`truncated_tail`) et jamais analysée, un
enregistrement dupliqué échoue fermé. Le résumé d'un run interrompu compte
uniquement les tentatives déjà consignées ; une tentative en cours au moment
d'un `SIGKILL` n'est pas attestée et **aucune reprise automatique** n'est sûre.
`summarize_private_journal` ne rend que
des **comptes** (appels, échecs, codes, statuts HTTP) — jamais un ID de cas, une
question, une réponse, une citation ni un corps brut. Un journal qui ne peut pas
persister avorte le run plutôt que de produire un résultat non diagnosticable.

## Contrat de dépenses CPU, non autorisant

`validate_spending_contract` exige un plafond USD explicite (chaînes décimales
finies), prix horaire GPU, durée GPU maximale, temps de démarrage, plafond de
stockage, un plafond de coût API modèle, une réserve autres frais/taxes et deux
engagements explicites `shutdown_enforced=true` et
`storage_cleanup_enforced=true`. Il rejette un plafond inférieur au coût
théorique `(durée GPU + démarrage) × prix/h + stockage + API modèle + autres`. **C'est une validation
de forme et d'arithmétique, non une preuve d'arrêt effectif ni un devis** :
aucun ordonnanceur d'arrêt, accès console, facture ou cap opérant n'est branché.
`live_authorized=false` même quand la forme passe ; le CLI reste un prévol à zéro
appel et zéro coût engagé. Avant GO, il faudrait contrôler l'arrêt effectif,
le devis total réel incluant frais et volumes, l'identité de l'index et du modèle,
la politique de retries du transport et obtenir un accord humain explicite.

## Verrous non implémentés — NO-GO live

1. **Index et checkpoint réellement servis.** Le raccordement au chemin audité
   est testé sur doubles : rien ici n'établit qu'une collection Qdrant existe,
   que ses vecteurs concordent, ni quel checkpoint un endpoint sert. Le CLI
   `scripts/run_g1_micro_diagnostic.py` n'a toujours aucune option de lancement
   (`go_live=false`, `model_calls=0`) : il est impossible de le confondre avec
   un essai du modèle. Avant tout run payant : provisionnement dense+sparse,
   ingestion avec chunker/encodeur épinglés, digest canonique recalculé,
   audit paginé complet, arrêt automatique du pod et accord humain sur le coût.
2. **Corrélation avec le journal serveur.** Le journal privé corrèle par
   `case_id` côté client seulement ; aucun identifiant de requête côté serveur
   n'est encore apparié, et `fsync` ne protège pas d'un disque menteur.
3. **Preuves causales.** `CONTEXT`, `OOM` et `ACL` resteraient des hypothèses :
   seuls `HTTP`, `TIMEOUT`, `DECODE`, `CITATIONS` sont des constats directs, et
   `UNKNOWN` est le seul verdict causal honnête à défaut.
4. **Pas de reçu G1 v2 ni de métrique de qualité** depuis ce prévol : protocole
   DRAFT, dix cas choisis sur des résultats historiques (exploratoires, pas
   holdout), rapport privé non comparable à une campagne de 154 cas.
5. **`acl_error` reste impossible sur ce chemin** (par conception : une
   divergence ACL/provenance avorte toute la campagne). Une fuite ne se lirait
   que via `security_gate_passed`/`leaked_chunk_ids`, jamais via un compteur
   d'erreurs par cas.
