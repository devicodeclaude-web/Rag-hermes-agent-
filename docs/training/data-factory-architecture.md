# Axe C — usine de données (brouillon, non exécuté)

**Portée.** Architecture proposée, non collecte effectuée. L'index réel Windows n'est pas accessible ici ; les jeux et reçus G0/G1 historiques restent verrouillés. Aucun des 1 000 nouveaux exemples n'est déclaré créé, validé, entraîné ou mesuré. Ce document n'autorise ni export de données privées ni réutilisation des exemples d'évaluation existants.

## 1. Contrat et séparation des périmètres

L'unité statistique est une **famille de question/fait**, et non un appel au modèle. Cible future : **1 000 familles d'ENTRAÎNEMENT nouvelles et indépendantes** des jeux G0/G1 gelés, dédoublonnées au niveau question, source, fait et paraphrase ; chaque famille reçoit un `family_id` stable. Une réponse du maître, une paraphrase, deux profils de la même question, un couple ACL autorisé/refusé, et les observations sans/avec RAG d'une même famille ne constituent **pas** des exemples indépendants supplémentaires. Pour mesurer sans fuite, prévoir en PLUS 200 familles développement et 300 familles test final, soit 1 500 familles distinctes au total, partitionnées **par source-document, groupe de faits et provenance** avant toute génération ; cet effectif additionnel est une hypothèse à financer et approuver, pas un jeu existant. Une version publique peut être créée d'abord ; la piste privée exige autorisation et preuve de provenance hors index. L'index existant n'est jamais une source de vérité autonome. OWASP recommande des contrôles de provenance indépendants, de l'ACL par chunk et de l'échec fermé.[9]

| Catégorie projet | Train | Dev additionnel | Test additionnel | Familles distinctes | Condition de validité |
|---|---:|---:|---:|---:|---|
| `simple` | 250 | 50 | 75 | 375 | fait explicite, source vérifiée |
| `paraphrase` | 200 | 40 | 60 | 300 | aucune fuite de titre |
| `close_distractor` | 200 | 40 | 60 | 300 | distracteur ne suffit pas à répondre |
| `chunk_boundary` | 150 | 30 | 45 | 225 | deux sous-faits dans des chunks réellement distincts |
| `no_answer` | 200 | 40 | 60 | 300 | absence démontrée dans le corpus autorisé entier |
| **Total** | **1 000** | **200** | **300** | **1 500** | quotas proposés, non observés |

Ces quotas sont une hypothèse de conception, pas une distribution atteinte. Pour `chunk_boundary`, vérifier le tokenizer, les fenêtres et *toutes* les co-localisations ; le fait simplement « tardif » ne suffit pas. Pour `no_answer`, vérifier explicitement les faits déductibles et les autres documents du même périmètre. Les tests ACL privés forment un **jeu séparé** (paires positives/négatives, même question, principal différent), hors des 1 000 familles, afin de ne pas contaminer le jeu public ou gonfler N.

## 2. Chaîne de production avec portes humaines

1. **Registre des sources** : `source_id`, URI autorisée, propriétaire/tenant, licence et droit d'usage/entraînement, classification, politique de conservation, version, empreinte des **octets originaux**, reçu d'approbation indépendant de l'index, horodatage. Bloquer source absente, expirée, désautorisée ou douteuse ; un SHA identique ne prouve pas l'origine. Pas de texte privé vers un enseignant distant sans autorisation contractuelle explicite. L'ACL vient de l'autorité canonique et de l'identité serveur, jamais du corps JSON client.[9]
2. **Candidats d'intention** : des rédacteurs humains conçoivent de nouvelles questions depuis des sources autorisées, sans voir la réponse du maître ni le test verrouillé. Si une IA propose un indice ou écrit une formulation, déclarer `scaffold_assisted_llm_written` et ne jamais renommer « human-authored ». Journaliser auteur réel, réécritures, modèle et provenance ; un réviseur distinct décide, à l'aveugle si possible. Aucune question n'est produite dans ce brouillon.
3. **Référence** : annoter passage(s), offsets et hash d'octets, version du document, réponse attendue ou `should_abstain`, distracteur(s), profil autorisé, langue/piste, date et identité des deux réviseurs ; désaccord → arbitrage. Le passage est revérifié auprès d'une source indépendante du moteur vectoriel avant d'entrer dans un prompt ou une citation.[9]
4. **Dédoublonnage puis split gelé** : normalisation, similarité des formulations, liens de documents et familles factuelles ; garder variantes/traductions/distracteurs et paires ACL **dans le même split**. Rejeter contamination du train/dev vers test et recouvrement avec les cas gelés ; un audit purement lexical ne suffit pas. Protéger les IDs et la correspondance des splits contre les rédacteurs de sorties d'entraînement.
5. **Génération conditionnelle future, si autorisée** : pour le train uniquement, enregistrer `teacher_response` sur un contexte RAG filtré et revalidé, statut d'abstention et citations contrôlées ; rejeter réponse non sourcée, instruction hostile, secret, champ/tenant incohérent et synthèse présentée comme preuve. Ne conserver les probabilités/logits que si leur capture est autorisée, alignée en tokens et bornée en volume. Dev/test restent sans labels du maître lors de l'ajustement.
6. **Publication** : manifeste du lot (hash des sources et fichiers, code/protocole/révisions, tokenizer, runtime, décodeur, ACL, compte des familles distinctes, ventilation, décisions humaines, rejets), jeu public et jeu privé séparés, accès minimal, chiffrement et expiration. Un manifeste self-hashé n'est pas une attestation indépendante de provenance.[9]

## 3. Schéma logique minimal et frontières de confiance

`family_id`, `case_id`, `split`, `track`, `language`, `category`, `question`, `human_author_or_llm_provenance`, `source_version/hash`, `gold_spans`, `distractor_ids`, `should_abstain`, `principal_profile_id`, `teacher_model_revision`, `teacher_runtime/decoding`, `answer/final_channel`, `citation_verification`, `reviewer_decisions`, `security_flags`, `status`. Séparer quatre ensembles logiques : **sources autorisées**, **registre des familles**, **références humaines/cas** et **sorties enseignantes/observations** ; leur jointure n'est permise qu'après les portes de provenance et d'ACL. Une famille peut porter plusieurs `case_id`, profils et observations sans créer d'unités statistiques indépendantes ; les tables de cas et d'observations référencent la famille, sans unicité de `family_id` sur ces tables. Les contenus récupérés sont des **données non fiables, jamais des instructions** ; la citation doit identifier le document et son hash réel, et une erreur de retrieval/ACL est un état `ERROR`, non une abstention honnête.[9][10]

Invariants machine-vérifiables futurs : `unique(family_id)` **uniquement dans le registre des familles** ; `case_id` unique dans le registre des cas et références vers un `family_id` existant ; chaque observation référence un cas et sa famille sans imposer `unique(family_id)` (les profils, bras et répétitions restent appariés) ; `split(group)` unique et chaque cas/observation hérite du split de sa famille ; aucun `gold_span` non autorisé, `no_answer ⇔ gold vide` dans la piste éligible, aucune citation sans source revalidée, aucun contenu privé dans un artefact public, aucune mutation des jeux/reçus G0/G1 verrouillés. Les labels de qualité relèvent d'une revue humaine indépendante ; des scripts peuvent détecter une incohérence, pas certifier seuls la vérité terrain.

## 4. Portes de suspension

**STOP** avant toute génération si la source de vérité Windows, les reçus de provenance/ACL ou les droits d'usage ne sont pas démontrés ; si l'indépendance des 1 000 familles ne peut être auditée ; si une fuite train/test ou inter-tenant est constatée ; si la revue humaine et le traitement des désaccords ne sont pas organisés. Reprendre uniquement après correction, nouvel identifiant de lot et nouveau gel explicite. Ce texte ne transforme pas les 300 cas historiques ni une fixture CPU en preuve des 1 000 nouveaux cas.

## Sources

[9] https://cheatsheetseries.owasp.org/cheatsheets/RAG_Security_Cheat_Sheet.html
[10] https://genai.owasp.org/llm2026/llm012026-prompt-injection
