# Axe C — feuille de route de distillation (brouillon, sans entraînement)

**Hypothèse de travail :** étudiant `openai/gpt-oss-20b`, modèle *MoE* d'environ 20,91 Md de paramètres **totaux** mais environ 3,61 Md **actifs par token** ; l'activité réduite ne réduit pas à elle seule les poids résidents, les gradients ni les états d'optimiseur. Le checkpoint officiel est en MXFP4 pour les poids MoE ; distinguer cet artefact d'un modèle BF16 déquantifié et d'une conversion NF4 hypothétique. Le modèle Hugging Face est publié sous Apache 2.0 ; vérifier au prévol la révision exacte, les fichiers, la licence et le format du tokenizer. Aucun SHA, compatibilité de pile ni exécution n'est attesté ici.[1][2]

## 1. Contrat pédagogique et données

Le maître n'est pas une autorité de faits. Le schéma train proposé dans `data-factory-architecture.md` exige **1 000 familles indépendantes d'entraînement**, et en plus 200 familles développement et 300 test final gelées (1 500 au total) : ce sont des cibles non collectées. Le maître ne voit que des passages autorisés pour le profil, validés hors index ; réponse finale et citations doivent rester vérifiables contre les références humaines. Une abstention est un label explicite ; un échec technique/ACL ne doit jamais être appris comme une abstention. Dans le bras sans RAG, aucune citation n'est exigible ; le bras avec RAG ajoute retrieval/version/ACL/citation réels et une voie `ERROR`. Ces bras sont nouveaux et **ne sont pas les campagnes historiques G0/G1 verrouillées**. Les observations des deux bras d'une même question sont appariées, pas indépendantes.[9]

Pipeline futur, conditionnel : (a) gel de la source, du split et du modèle maître/étudiant ; (b) acquisition des réponses maîtres sur `train` uniquement, filtrage humain et ACL ; (c) baseline étudiant inchangé ; (d) SFT réponse seule ; (e) éventuelle distillation logits ; (f) variantes d'adaptateurs/profils ; (g) tests gelés. L'exemple OpenAI de fine-tuning gpt-oss couvre un workflow d'ajustement mais ne prouve ni l'efficacité sur ce corpus ni l'empreinte mémoire de notre configuration.[3]

## 2. Méthodes, capacités et limites

| Voie | Cible de perte / paramètres | Atout supposé | Condition de faisabilité (non démontrée) |
|---|---|---|---|
| **Réponses → SFT** | Masquer les tokens de prompt et de passages, optimiser le canal final du maître sur train vérifié ; mesurer séparément l'abstention et les citations. | Pas besoin d'accès aux distributions du maître. | Éviter d'enseigner une citation plausible mais fausse ; template Harmony/tokenizer et masques audités. TRL documente `SFTTrainer`.[13][2] |
| **Logits / distributions** | `L = (1−α) CE(y, p_s) + α T² KL(p_t^T || p_s^T)` sur positions alignées ; α/T choisis sur dev puis gelés. | Information « soft » conditionnelle. | Même vocabulaire/tokenizer, alignement des positions de *teacher forcing*, accès à une distribution pertinente et consentement de conservation ; des `top_k logprobs` tronqués ne sont PAS des logits complets, calculer une approximation avec masse résiduelle déclarée ou abandonner. vLLM documente des voies de logprobs, pas une garantie universelle de tenseur dense via son API.[7][11] |
| **LoRA** | Geler base, entraîner matrices basses-rang sur modules explicitement choisis ; enregistrer rang, alpha, dropout et cibles. | États d'optimiseur limités aux adaptateurs. | Les 20,91 Md poids totaux restent à charger ou à distribuer ; vérifier *en pratique* l'injection sur experts MoE/gates et l'équivalence du modèle servi, pas déduire du seul support générique LoRA.[3][8] |
| **QLoRA / PEFT quantifié** | Base gelée quantifiée + LoRA ; gradients des seuls adaptateurs. | Réduction potentielle des poids résidents. | MXFP4 natif ≠ NF4 bitsandbytes ; la documentation de fine-tuning quantifié ne garantit pas la conversion/reproduction gpt-oss. Tester la combinaison versions, kernels, offload et cibles MoE avant tout run payant ; aucune preuve de tenue en 8 Go.[5][15][18] |
| **SFT complet** | Tous paramètres/experts et routeur mis à jour. | Plus de liberté, plus de risque d'oubli. | États d'optimiseur des **paramètres totaux**, pas des actifs/token ; traité comme bras exploratoire conditionnel multi-GPU, non comme défaut.[1][3] |
| **Multi-professeurs** | Réponses de Qwen3-32B, Mistral Small 3.2 et/ou gpt-oss-120b *seulement si chaque canal et chaque sortie est autorisé* ; conserver `teacher_id`, révision, conditions et scores par exemple, arbitrer désaccord par référence humaine, jamais par vote des modèles seul. | Diversité linguistique et styles de preuve à tester, pas présumée. | Comparer un seul professeur témoin à plusieurs sur les mêmes familles train ; interdire le mélange des lots de droits incompatibles et les sorties API dont le contrat interdit l'usage. Logits multi-professeurs exigent alignement des vocabulaires ou projection validée ; sinon réponse seule. |
| **Multi-profils** | Un adaptateur commun avec condition explicite de profil, ou adaptateurs distincts par profil ; vocabulaire de profil figé. | Personnalisation opérationnelle. | Profils jamais utilisés comme preuve d'autorisation ; l'ACL serveur reste obligatoire, et les secrets d'un profil n'entrent jamais dans l'entraînement d'un autre. vLLM décrit le service de LoRA mais il faut qualifier les swaps et la compatibilité MoE sur le runtime épinglé.[8][9] |

**MoE spécifique.** La perte ne « fine-tune pas seulement 3,61 Md » par magie : les experts activés varient par token, et tous peuvent accumuler des mises à jour sur un corpus ; mesurer séparément routeur, experts, déséquilibre d'activation, experts effectivement couverts, compatibilité avec fusion/serving des adaptateurs. Ne pas traiter la quantification MXFP4 comme une preuve de rétropropagation native. Le template Harmony sépare les canaux ; un canal de raisonnement interne n'est pas une vérité terrain et ne doit pas être copié comme justification/citation.[1][2][3]

## 3. Cinq bras comparables et contrastes pré-inscriptibles

**Cinq bras primaires exigés** (même famille d'élève, checkpoint de départ et tokenizer) :

| Bras | Adaptation | Retrieval au test | Question scientifique |
|---|---|---|---|
| A — original | aucune | non | référence sans RAG |
| B — SFT | SFT humain sur les 1 000 familles train autorisées | non | effet du SFT sans RAG |
| C — distillé | réponses du professeur validées sur ces mêmes familles train (et logits seulement si prouvés licites/alignés) | non | effet de la distillation sans RAG |
| D — original + RAG | aucune, même checkpoint que A | oui | effet de RAG sur l'original |
| E — distillé + RAG | même checkpoint que C | oui, index et règles identiques à D | effet de RAG sur le distillé et contraste D/E |

**Contrastes primaires** à geler : A→B, A→C, A→D, C→E et D→E, en différences appariées par famille. B et C partagent architecture, volume et split, mais leurs cibles de réponse diffèrent : ce n'est pas une attribution causale « pure » à la température ou au professeur sans contrôles supplémentaires. La distinction SFT/distillation tient à la provenance **humaine vs sorties enseignantes** et à la perte ; ne pas présenter B comme un sous-ensemble caché de C. La preuve de citations est N/A pour A/B/C, applicable à D/E. Un éventuel B+RAG serait un **sixième bras exploratoire**, pas un remplacement silencieux d'un des cinq.

**Contrôles communs** : mêmes 300 familles test indépendantes, profils/ACL, documents/révisions, budget de contexte, système et gabarit d'entrée, températures et graines quand applicables, longueur de sortie, matériel/runtime consignés, mêmes métriques et revue aveugle. Le contexte RAG ajoute des tokens et du travail : rapporter ce facteur plutôt que prétendre des latences comparables à charge égale. Si l'empreinte impose un autre matériel, isoler la conclusion et remesurer latence/coût ; les répétitions ne multiplient pas N. Les expériences logits, LoRA vs QLoRA, multi-professeurs et adaptateurs par profil sont des **ablations secondaires pré-enregistrées**, et non les cinq bras demandés ; elles ne démarrent pas sans droits, support runtime et budget prouvés.[5][7][8][14][18]

Référence additionnelle non comptée dans les cinq : le **maître** sur les mêmes cas test, hors entraînement, comme plafond descriptif ; ne pas le présenter comme bras contrôlé identique à l'étudiant. TRL documente un entraîneur de distillation généralisée, mais pas la disponibilité de logits denses du serveur choisi sur ce modèle ; si les logits sont impossibles, C/E restent fondés sur des réponses maîtres validées et la sous-expérience logits est `not_testable`, sans substitution de top-k logprobs tronqués.[14][7]

## 4. Paliers, budget et arrêt

- **P0, papier + CPU** : droits, version source, indépendance/splits, modèle/checkpoint/révision/tokenizer, schémas de réponses/logprobs et environnements épinglés. Aucun GPU ni téléchargement massif.
- **P1, prévol autorisé hors de ce brouillon** : micro-lot public synthétique *non mesurant la qualité* pour établir chargement, tokens, masque de perte, LoRA sur vrais modules MoE, sauvegarde/recharge/serving et mesure mémoire. Sans preuve, ne pas annoncer les ablations logits/LoRA/QLoRA/MoE faisables. Financement et exécution seulement après décision humaine.
- **P2, campagne future** : entrée en entraînement uniquement avec 1 000 familles train qualifiées, réviseurs indépendants, 200 dev gelées, 300 test non vues, et protocole approuvé. Déclarer coûts plafonds avant achat ; enregistrer les échecs au dénominateur.
- **Arrêt immédiat** : fuite de secret ou inter-tenant, source non attestée, contamination du test, faux support logits/LoRA/MoE, dépassement mémoire/temps autorisé, dégradation sécurité/citations, ou absence de progrès sur dev selon seuil de non-régression pré-approuvé. Pas de « sauvetage » par inspection répétée du test final. Aucun seuil de gain n'est prétendu validé par mesure dans ce brouillon.

## Sources

[1] https://deploymentsafety.openai.com/gpt-oss/architecture
[2] https://huggingface.co/openai/gpt-oss-20b
[3] https://developers.openai.com/cookbook/examples/gpt-oss/fine_tuning/readme
[5] https://huggingface.co/docs/peft/developer_guides/quantization
[7] https://docs.vllm.ai/en/latest/training/rollout_artifacts/prompt_token_id_logprobs
[8] https://docs.vllm.ai/en/stable/features/lora
[9] https://cheatsheetseries.owasp.org/cheatsheets/RAG_Security_Cheat_Sheet.html
[11] https://docs.vllm.ai/en/latest/serving/online_serving/openai_compatible_server
[13] https://huggingface.co/docs/trl/sft_trainer
[14] https://huggingface.co/docs/trl/gkd_trainer
[15] https://huggingface.co/docs/transformers/quantization/mxfp4
[18] https://huggingface.co/docs/trl/main/en/peft_integration
