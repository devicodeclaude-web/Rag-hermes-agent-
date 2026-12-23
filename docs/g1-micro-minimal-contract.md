# Contrat minimal du micro-diagnostic CPU G1 (arbitrage du 23 décembre 2026)

Ce document précède la simplification du code. Son autorité vient des sites d’émission existants, pas d’une seconde description du pipeline : `RerankedCandidateSource._measure` observe retrieval, budget, rerank lorsque ces opérations sont atteintes ; `run_micro.bounded_generator` mesure chaque invocation et son échec ; l’exécuteur audité fournit ses statuts terminaux et le verdict local sur les citations. Une opération non atteinte n’émet pas de phase inventée. L’ordre observé sur le chemin nominal avec doubles CPU est retrieval → budget → rerank → generation → citations ; ce n’est PAS une machine à états à recopier dans le lecteur.

## Frontières et sorties

- Huit IDs figés, ordre et unicité conservés. Une question inconnue ou réutilisée et un neuvième appel sont refusés avant transport. Le plafond de huit appels au seam et celui des tentatives observées au transport ne bornent PAS les retries internes du transport ni les requêtes effectivement reçues par un modèle.
- Chaque enregistrement acquitté par le journal privé est écrit sur descripteur `O_APPEND`, synchronisé avant de poursuivre, sous parent privé hors dépôt, mode 0600. Identité `(case_id, stage)` unique pour une phase et `(case_id, index)` pour un appel. Les erreurs d’écriture ou d’observation interrompent le run ; elles ne deviennent ni abstention ni réponse.
- Une exécution terminée signifie que l’exécuteur audité a rendu huit statuts terminaux uniques, ordonnés et admissibles. Ce fait ne prouve ni huit invocations générateur, ni huit recherches réussies, ni la qualité des réponses. Une exécution interrompue ne produit pas de rapport final ; ses enregistrements déjà acquittés restent des observations partielles.
- Un journal relu est ouvert sans suivre les liens symboliques, par descripteur sous parent vérifié ; son identité est vérifiée contre le descripteur du journal créé pour ce run avant de publier un rapport. Une substitution détectée, un enregistrement structurellement invalide, un marqueur absent ou une troncature rendent l’intégrité structurelle non vérifiée. Le résumé public ne doit alors pas annoncer le run comme validé ; le rapport final n’est publié qu’après les contrôles réellement promis. Aucune lecture par chemin ne doit valider un journal de remplacement. L’identité de l’inode et des contrôles de forme ne prouvent NI l’authenticité NI l’absence d’altération du contenu par un acteur capable d’écrire sur cet inode.
- Le résumé public ne contient que des comptes et des états explicites : terminé/interrompu, observations partielles, intégrité vérifiée/non vérifiée. Aucun identifiant, question, réponse, citation, corps HTTP ou texte d’exception brut. Ces états ne sont jamais un verdict de qualité.
- Sont conservées les contradictions directement observées (échec au seam ↔ statut terminal réponse/abstention, citation rejetée ↔ terminal non-erreur) et les contrôles ACL/provenance du chemin audité. Aucune validation universelle de journaux forgés, aucune certification d’un ordre théorique des phases, aucune preuve d’index, de modèle ou de GPU.

## Traçabilité des 14 tests RED de la sixième revue

Les 14 tests et leur commit historique `2abc98b360730b1a32f8fc23a3bd0e5119ee1740` demeurent intacts dans le worktree isolé `/root/work/Rag-hermes-agent--cr161-sixth`. Ne pas les effacer pour obtenir GREEN. Le tableau de décision ci-dessous classe chaque test par garantie ; une caractérisation reportée ne doit pas être présentée comme une garantie actuelle.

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
