# Contrat minimal du micro-diagnostic CPU G1 (arbitrage du 23 décembre 2026)

## Historique des six contre-revues (conclusions conservées)

Toutes ont conclu NO-GO pour leur SHA audité ; une CI verte et un correctif du
dernier symptôme n'ont jamais autorisé une fusion. Les contre-exemples initiaux
portaient sur le seul marqueur final et le verdict citations non durable, puis
sur `answer_records` facultatif désarmant un contrôle et `complete=True` constant
(SHA `ca8ba40`). Au SHA `a5cb414`, deux verdicts citations contradictoires pour
un même cas passaient si leurs indices différaient. Au SHA `7a6d984`, huit
assertions RED ont falsifié indices, comptes du marqueur, échecs et statuts,
ordre d'appels et clôture. Au SHA `d6c7ac4`, trois tests RED ont trouvé une
transition amont-échec / aval-succès acceptée sur journal forgé ou exécuteur
injecté et l'absence de `complete` dans le résumé du vrai chemin à fenêtre
vide. Au SHA `c7e88b4`, 14 RED ont mis en évidence l'inversion budget/rerank
dans l'automate théorique, les formes manquantes acceptées, et la relecture
suivant les liens symboliques après publication prématurée du rapport.

Ces preuves ne sont pas effacées : les tests historiques de la cinquième et
sixième revues figurent dans les archives ci-dessous ; les contre-revues
antérieures demeurent dans les commits de tests et commentaires de la PR.
Le présent contrat REMPLACE les prétentions théoriques, sans assouplir les
contrôles sur ce que l'instrumentation voit effectivement.

Ce document précède la simplification du code. Son autorité vient des sites d’émission existants, pas d’une seconde description du pipeline : `RerankedCandidateSource._measure` observe retrieval, budget, rerank lorsque ces opérations sont atteintes ; `run_micro.bounded_generator` mesure chaque invocation et son échec ; l’exécuteur audité fournit ses statuts terminaux et le verdict local sur les citations. Une opération non atteinte n’émet pas de phase inventée. L’ordre observé sur le chemin nominal avec doubles CPU est retrieval → budget → rerank → generation → citations ; ce n’est PAS une machine à états à recopier dans le lecteur.

## Frontières et sorties

- Lot figé de dix IDs — huit cas diagnostiqués plus deux témoins positifs `m-016-en` et `m-014-fr` (voir `g1-micro-cpu-preflight.md`) — ordre et unicité conservés. L'ordre est celui que le pipeline audité ÉMET (tri par `case_id`), dérivé et non supposé, verrouillé par `tests/test_g1_micro_positive_control.py` contre un run réel. Une question inconnue ou réutilisée et tout appel au-delà du lot sont refusés avant transport. Le plafond d'un appel par cas au seam et celui des tentatives observées au transport ne bornent PAS les retries internes du transport ni les requêtes effectivement reçues par un modèle.
- Chaque enregistrement acquitté par le journal privé est écrit sur descripteur `O_APPEND`, synchronisé avant de poursuivre, sous parent privé hors dépôt, mode 0600. Identité `(case_id, stage)` unique pour une phase et `(case_id, index)` pour un appel. Les erreurs d’écriture ou d’observation interrompent le run ; elles ne deviennent ni abstention ni réponse.
- Une exécution terminée signifie que l’exécuteur audité a rendu un statut terminal unique, ordonné et admissible pour chaque cas du lot. Ce fait ne prouve ni autant d'invocations générateur, ni autant de recherches réussies, ni la qualité des réponses. Un témoin positif vert écarte seulement l'hypothèse d'une panne globale ; il ne mesure aucune qualité. Une exécution interrompue ne produit pas de rapport final ; ses enregistrements déjà acquittés restent des observations partielles.
- Un journal relu est ouvert sans suivre les liens symboliques, par descripteur sous parent vérifié ; son identité est vérifiée contre le descripteur du journal créé pour ce run avant de publier un rapport. Une substitution détectée, un enregistrement structurellement invalide, un marqueur absent ou une troncature rendent l’intégrité structurelle non vérifiée. Le résumé public ne doit alors pas annoncer le run comme validé ; le rapport final n’est publié qu’après les contrôles réellement promis. Aucune lecture par chemin ne doit valider un journal de remplacement. L’identité de l’inode et des contrôles de forme ne prouvent NI l’authenticité NI l’absence d’altération du contenu par un acteur capable d’écrire sur cet inode.
- Le résumé public ne contient que des comptes et des états explicites : terminé/interrompu, observations partielles, intégrité vérifiée/non vérifiée. Aucun identifiant, question, réponse, citation, corps HTTP ou texte d’exception brut. Ces états ne sont jamais un verdict de qualité.
- Sont conservées les contradictions directement observées (échec au seam ↔ statut terminal réponse/abstention, citation rejetée ↔ terminal non-erreur) et les contrôles ACL/provenance du chemin audité. Aucune validation universelle de journaux forgés, aucune certification d’un ordre théorique des phases, aucune preuve d’index, de modèle ou de GPU.

## Traçabilité des 14 tests RED de la sixième revue

Les 14 tests et leur commit historique `2abc98b360730b1a32f8fc23a3bd0e5119ee1740` demeurent intacts dans le worktree isolé `/root/work/Rag-hermes-agent--cr161-sixth` ; une copie IDENTIQUE est suivie dans `docs/g1-micro-sixth-review-historical-red.py` (archive non découverte par `unittest`). Ne pas les effacer pour obtenir GREEN. Le tableau de décision ci-dessous classe chaque test par garantie ; une caractérisation reportée ne doit pas être présentée comme une garantie actuelle.

| Test (préfixe `test_`) | Décision | Motif |
|---|---|---|
| `l_ordre_declare_suit_l_ordre_reellement_emis` | Remplacée | Supprimer `_STAGE_ORDER`; tester l’ordre observé sur le vrai chemin audité avec doubles CPU. |
| `un_budget_en_echec_ne_peut_pas_preceder_un_rerank_reussi` | Reportée | Journal forgé et validation universelle du pipeline hors périmètre ; échec réel coupe le chemin audité. |
| `le_verdict_n_est_pas_inverse_par_rapport_au_pipeline` | Remplacée | Sans machine théorique, il n’existe plus de verdict inversé ; conserver la preuve historique RED. |
| `une_couverture_amont_partielle_est_incoherente` | Reportée | Journal forgé ; absence d’une phase n’autorise pas à inférer l’histoire d’un cas réel. |
| `un_budget_sans_retrieval_est_refuse` | Reportée | Journal forgé ; la relecture ne certifie pas le pipeline hypothétique. |
| `un_code_d_echec_transport_contredit_une_generation_reussie` | Conservée | Contradiction locale vérifiable entre champs d’un même appel : ne jamais publier comme observation intègre. |
| `un_champ_failed_absent_ne_desarme_pas_le_croisement` | Conservée | Une observation d’appel sans verdict booléen ne peut être dite vérifiée. |
| `l_ecrivain_refuse_un_appel_sans_verdict_booleen` | Conservée | L’instrumentation de l’appel possède toujours ce verdict ; refuser sa perte. |
| `un_failed_non_booleen_est_refuse` | Conservée | Ne pas neutraliser le contrôle avec un entier ou une valeur mal typée. |
| `un_marqueur_sans_comptes_ne_vaut_pas_run_complet` | Conservée | Marqueur non conforme aux émissions du producteur : intégrité non vérifiée. |
| `un_marqueur_a_comptes_nuls_ne_vaut_pas_run_complet` | Conservée | Même exigence pour `null`. |
| `un_rapport_prive_non_objet_leve_une_valueerror` | Remplacée | Supprimer la réconciliation tardive du rapport ; tester qu’aucun rapport final n’est publié sur échec de contrôle. |
| `la_relecture_du_journal_ne_suit_pas_un_lien_symbolique` | Conservée | Frontière fichier critique ; descripteur et identité de l’inode créé pour ce run. |
| `un_echec_de_reconciliation_ne_laisse_pas_de_rapport_prive` | Remplacée | Effectuer les contrôles promis AVANT la publication d’un rapport final. |

Chaque changement de contrat dans les tests existants doit être accompagné d’une justification nominative ; les contrôles de sécurité et les assertions de confidentialité ne sont pas relaxés. Ce tableau n’est pas une autorisation de déclarer GREEN les tests historiques sur un objet supprimé : ils sont archivés comme falsifications, les garanties conservées étant re-testées à la nouvelle frontière.

## Équivalents actifs et archives (décision nominative)

Les 14 tests RED de la sixième revue restent **intacts** à leur SHA/worktree
historique ci-dessus ; leur fichier n'est pas ajouté à la suite active puisqu'il
importe les symboles retirés. Équivalents de chaque ligne, dans le même ordre :

1. `l_ordre_declare_suit_l_ordre_reellement_emis` → `MinimalBoundPath.test_nominal_observe_l_ordre_reel_et_publie_apres_verification` (ordre émis réel, aucune constante d'ordre).
2. `un_budget_en_echec_ne_peut_pas_preceder_un_rerank_reussi` → `BoundAuditedMicroPathTests.test_budget_failure_is_not_inferred_as_reranker_or_generator_failure` sur la couture réelle ; la validation d'un faux journal reste reportée.
3. `le_verdict_n_est_pas_inverse_par_rapport_au_pipeline` → les deux tests précédents, respectivement chemin nominal et budget en échec ; aucun verdict d'automate théorique.
4. `une_couverture_amont_partielle_est_incoherente` → pas d'équivalent sur journal forgé (reportée) ; `MinimalBoundPath.test_fenetre_vide_finit_sans_inventer_huit_appels` distingue seulement les observations réellement absentes.
5. `un_budget_sans_retrieval_est_refuse` → `BoundAuditedMicroPathTests.test_budget_failure_is_not_inferred_as_reranker_or_generator_failure` établit le chemin réellement atteint ; le faux journal demeure hors périmètre.
6. `un_code_d_echec_transport_contredit_une_generation_reussie` → `ElementaryJournalForm.test_writer_refuse_un_appel_sans_failed_booleen_et_code_coherent` et `.test_reader_ne_valide_pas_champs_manquants_ou_marqueur_sans_comptes`.
7. `un_champ_failed_absent_ne_desarme_pas_le_croisement` → mêmes tests de forme du lecteur, plus `FourthJournalCounterReview.test_http_failure_cannot_be_recoded_as_abstention_or_answer` pour la contradiction au seam.
8. `l_ecrivain_refuse_un_appel_sans_verdict_booleen` → `ElementaryJournalForm.test_writer_refuse_un_appel_sans_failed_booleen_et_code_coherent`.
9. `un_failed_non_booleen_est_refuse` → tests de forme du lecteur et de l'écrivain ci-dessus.
10. `un_marqueur_sans_comptes_ne_vaut_pas_run_complet` → `ElementaryJournalForm.test_reader_ne_valide_pas_champs_manquants_ou_marqueur_sans_comptes` et `PrivateJournalTests.test_completion_marker_with_a_partial_tail_is_not_complete`.
11. `un_marqueur_a_comptes_nuls_ne_vaut_pas_run_complet` → même test de forme du lecteur.
12. `un_rapport_prive_non_objet_leve_une_valueerror` → `MinimalBoundPath.test_erreur_instrumentation_interrompt_sans_rapport` ; la réconciliation tardive n'existe plus.
13. `la_relecture_du_journal_ne_suit_pas_un_lien_symbolique` → `ElementaryJournalForm.test_reader_refuse_le_lien_symbolique` et `MinimalBoundPath.test_substitution_par_lien_symbolique_ne_publie_pas_de_rapport` ; le cas de remplacement régulier est testé par `.test_substitution_par_fichier_regulier_est_refusee_malgre_meme_contenu`.
14. `un_echec_de_reconciliation_ne_laisse_pas_de_rapport_prive` → les tests de substitution et d'erreur d'instrumentation du chemin lié (rapport absent).

Les trois tests de la cinquième revue sont conservés sans modification dans
`docs/g1-micro-fifth-review-historical-red.py` (archive non découverte par
`unittest`) : `test_replay_ne_valide_pas_generation_apres_retrieval_en_echec`
et `test_executor_injecte_ne_peut_valider_une_phase_echouee` imposaient
l'automate et sont reportés (injection/journal forgé). Leur garantie sur le
chemin réel est couverte par `MinimalBoundPath.test_echec_amont_conserve_le_journal_partiel`.
`test_chemin_audite_fenetre_vide_annonce_incomplet_au_public` devient
`MinimalBoundPath.test_fenetre_vide_finit_sans_inventer_huit_appels` : terminé
avec zéro appel et observations partielles, pas interrompu.

La suite antérieure `test_g1_micro_state_contract.py` est conservée à l'identique
dans `docs/g1-micro-state-contract-historical-red.py` : ses tests
`test_un_resume_sans_verdict_est_refuse`, `test_un_rapport_prive_contradictoire_est_refuse`,
`test_un_journal_contradictoire_est_refuse` ciblaient la réconciliation tardive,
désormais remplacée par contrôle avant écriture ; `test_un_echec_amont_interdit_une_phase_aval_reussie`
et `test_un_echec_amont_tolere_une_phase_aval_en_echec` ciblaient l'automate
abandonné. `test_le_resume_public_porte_le_verdict_de_completude` est repris
par le test nominal actif avec trois états explicites. Les tests existants
de `PrivateJournalTests`, `FourthJournalCounterReview` et
`JournalSemanticDuplicationTests` ont seulement été adaptés aux champs
obligatoires `failed`, `counts`, `terminal_status_count` et aux permissions
0600 des journaux fabriqués ; duplications, confidentialité et contradictions
restent testées, sans assouplissement.

## Contre-revue du premier contrat réduit

Le SHA local `a2e82f873ec4259d54e2d10819158514d1e0ac20` a reçu un verdict
indépendant **NO-GO** pour deux défauts sur le chemin G1 audité avec doubles
CPU ; les deux tests RED sont conservés dans
`tests/test_g1_micro_minimal_adversarial_red.py` (origine : commit local de
revue `2fcfb55d068358464d302689f72b557699107c06`).

- Un `OSError` pendant la suppression du fichier temporaire, après son
  hard-link sous le nom final, laissait un rapport `integrity_state=verified`
  visible bien que la fonction signale un échec. La publication ne se déclare
  réussie qu'après suppression du temporaire et fsync du parent ; sinon le
  lien final est retiré. Le descripteur du parent est fermé même si la
  suppression du temporaire échoue une seconde fois lors du nettoyage (test
  RED supplémentaire sur fuite de descripteur).
- Sur une vraie exécution à fenêtre vide (zéro appel), une altération
  `generator_call_count: 0 → false` sur le **même inode** était acceptée par
  égalité Python bool/int. La vérification de forme exige désormais un entier
  strict avant d'affirmer l'intégrité structurelle. Elle ne prétend toujours
  pas authentifier les octets contre un acteur capable d'écrire l'inode.

Ce correctif traite les deux frontières observées et n'ajoute pas de nouvel
automate du pipeline. La contre-revue du SHA corrigé reste nécessaire ; un
NO-GO sur `a2e82f8` ne devient pas automatiquement un GO sur son successeur.

## Deuxième contre-revue du contrat réduit

Le SHA local `1725ef2e703b5b834f7e174a90cea254c70c908e` a reçu un nouveau
verdict indépendant **NO-GO** : trois tests RED sur le vrai chemin G1 audité
avec doubles CPU, conservés à l'identique dans
`docs/g1-micro-second-minimal-review-historical-red.py` (origine : commit
local `c156900ee06b32f054f1ba811730a8d848fe9dfb`).

1. Une erreur de `fsync` du répertoire lors de la création du journal faisait
   échouer son constructeur sans fermer le descripteur du fichier journal.
   L'échec du constructeur ferme désormais le writer, sans jeter les éventuels
   octets privés déjà écrits.
2. `close` du répertoire après le hard-link et le `fsync` levait une exception
   alors que le rapport final déclaré valide restait visible. La publication
   considère le `fsync` du parent comme point de commit : une erreur de
   fermeture **après** ce point n'annule pas la publication et ne se transforme
   pas en fausse panne du run. Cela suppose la sémantique `close(2)` de Linux ;
   ce n'est pas une garantie portable d'arrêt ou de durabilité distante.
3. Le `finally` supprimait une seconde fois le temporaire déjà retiré ; une
   nouvelle erreur transformait un succès commité en échec. La suppression
   après commit a été éliminée. Le test original injectait une erreur dans
   cette seconde tentative ; le test actif exige maintenant **zéro tentative
   redondante**, tout en exigeant le rapport final valide.

Les deux tests originaux qui imposaient soit une exception **et** l'absence du
rapport, soit une tentative de suppression inutile ne peuvent passer sur la
solution choisie : ils restent archivés, avec ces décisions explicites, et
leurs équivalents actifs se trouvent dans
`tests/test_g1_micro_minimal_second_review_red.py`. Aucune garantie de
confidentialité, d'ACL, de provenance ni d'observation n'est réduite.

## Troisième contre-revue du contrat réduit

Au SHA `ee91ffbcd6056c869af145e094643b27c82cdd51`, une nouvelle revue
indépendante a trouvé un NO-GO sur le vrai chemin audité avec doubles CPU : la
fermeture du **writer du journal**, réalisée dans le `finally` après la
publication du rapport, pouvait lever alors qu'un rapport final
`integrity_state=verified` existait déjà. Test RED original conservé intact
dans `docs/g1-micro-third-minimal-review-historical-red.py` (commit local
`f774e0c36b208713a1f4f8017f9b93d5d17c39c7`).

La correction déplace `journal.close()` **après** la relecture contrôlée du
descripteur writer et **avant** la publication finale du rapport. Si cette
fermeture échoue, seuls les enregistrements déjà fsynqués restent dans le
journal ; aucun rapport final n'est publié. Le test original accepte cette
solution (il n'exige pas un callback de fermeture après publication). Un test
actif supplémentaire `test_writer_close_error_before_report_commit_leaves_no_final_report`
injecte l'erreur spécifiquement sur le descripteur writer `O_WRONLY` — et non
sur le lecteur `O_RDONLY` — pour vérifier l'absence de rapport en cas d'échec.
Le test était RED avant déplacement de la fermeture et GREEN après.
