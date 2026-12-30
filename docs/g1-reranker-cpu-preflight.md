# G1 / reranker + contrat de tokens — tranche CPU bornée (aucun couple scoré)

Exécuter depuis le clone :

```bash
PYTHONPATH=. /root/work/venv/bin/python -m scripts.g1_reranker_preflight
```

La commande **imprime un plan non exécuté**. Elle ne charge aucun checkpoint,
ne télécharge rien, ne touche aucun GPU et ne score aucun couple
(question, passage). Aucun argument n'est accepté : il n'y a ici aucune
quantité laissée au choix de l'opérateur — tout vient de
`manifests/gpu/g1-human-154.json` et de `manifests/locks/bge-reranker-v2-m3.lock.json`,
et un override en ligne de commande ne servirait qu'à contredire le manifeste
que le prévol prétend épingler.

## L'arithmétique du contrat de tokens

```
passage_max_tokens      384
question_max_tokens      96
special_token_reserve    32
                       ----
pire cas du couple      512   =  reranker.max_length 512
headroom                  0
```

**Le contrat tient — par égalité stricte, avec zéro token de marge.** Ce n'est
pas un détail de présentation : c'est la principale fragilité des nombres
épinglés eux-mêmes, et aucun artefact du dépôt ne la signalait jusqu'ici.
`scripts/run_g1_campaign.py:114` teste `question + passage + reserve >
pair_budget`, donc accepte l'égalité sans rien dire ; le plan émis ici porte
désormais `token_contract.budget_saturated: true` et `headroom_tokens: 0`.
Conséquences à connaître avant toute reprise :

- augmenter **n'importe laquelle** des trois valeurs d'un seul token rend le
  budget déclaré infaisable, donc le prévol refuse ce contrat. Cela **ne prouve
  pas** que toutes les paires réelles seraient refusées : leur longueur dépend
  du nombre effectif de tokens spéciaux, encore non mesuré. Une paire dont la
  longueur effective dépasse 512 doit, elle, être refusée sous `reject` ;
- `special_token_reserve: 32` est la seule provision déclarée pour les tokens
  spéciaux, pas une marge effective déjà mesurée. Le nombre de tokens
  spéciaux que le tokenizer ajoute à un couple n'est **pas mesuré** par ce
  prévol (`special_token_count_measured: false`) : aucun `tokenizer.json`
  n'est présent dans le dépôt et rien n'est téléchargé. Si ce nombre dépassait
  32, un couple au plafond serait refusé à l'exécution ;
- le reçu de la seule exécution mesurée confirme la tension côté passage :
  `report.chunking.maximum_observed_chunk_tokens = 384`, soit **exactement** le
  plafond, tandis que `report.reranker.maximum_observed_pair_tokens = 427`
  laissait 85 tokens libres pour cette paire observée. Ces deux maxima peuvent
  concerner des paires différentes ; le reçu ne démontre ni la longueur de sa
  question ni le nombre réel de tokens spéciaux au pire cas déclaré.

Le prévol refuse sur l'arithmétique **avant** de contrôler la dérive des
valeurs épinglées : ré-épingler `passage_max_tokens` à 448 produit
« G1 token contract cannot fit: … = 576 > reranker max_length 512 », pas un
simple « valeur inattendue ». `overlap_tokens` (64) est également vérifié
strictement inférieur à `passage_max_tokens`, sans quoi le découpage
n'avancerait jamais ; le pas de découpage dérivé est 384 − 64 = 320.

## « reject » : sonde CPU de la barrière amont, pas du modèle réel

`truncation_policy: "reject"` est un contrat d'intégrité de mesure : un couple
tronqué en silence rendrait un score parfaitement plausible et invaliderait
toute mesure aval sans laisser de trace. Le prévol ne se contente donc pas de
lire la chaîne « reject » : il **exécute** la barrière de production
`rag_hermes.reranker_budget.assert_pair_fits` sur CPU avec un tokenizer
synthétique, et refuse d'émettre un plan si elle ne refuse pas. Il vérifie

1. qu'un couple de 513 tokens lève `RerankerBudgetExceeded` (sous-classe de
   `ValueError`, donc bien rattrapée par la CLI) ;
2. que la barrière demande au tokenizer `truncation=False` — une barrière qui
   laisserait tronquer verrait 512 tokens et laisserait passer un texte amputé ;
3. que `add_special_tokens=True`, sans quoi le budget du couple serait
   sous-estimé ;
4. qu'un couple de 512 tokens, lui, est accepté et compté exactement.

Les tests prouvent que cette sonde n'est pas une tautologie : en remplaçant la
barrière par une variante tronquante, omettant les tokens spéciaux, demandant
la troncature ou décalée d'un token, la sonde refuse à chaque fois.

Les quatre constats 513/512 et les variantes mutées ne concernent que la
barrière amont et le tokenizer **synthétique**. Ils ne mesurent ni les tokens
spéciaux réels, ni la troncature interne du reranker, ni la frontière du modèle.
La protection à cette frontière reste **NON MESURÉE** : même un
`truncated_pairs: 0` déclaratif ne suffit pas. Le reçu historique porte
`report.reranker.truncated_pairs_measurement =
"not_instrumented_inside_flag_reranker_compute_score"` et
`truncated_pairs: null`. Le plan garde
`truncation_enforcement_at_model_boundary_verified: false`. Le reçu indique
`rejected_pairs: 0` : aucune paire refusée n'y a exercé cette voie. Le prévol
n'accepte désormais ce compteur que s'il s'agit d'un entier non négatif exact
(pas un booléen, une chaîne ou un nombre flottant) ; une valeur malformée
ne peut pas servir de preuve.

## Entonnoir de candidats

```
dense ≤40 + sparse ≤40 ──(WRRF k=60, dédup chunk_id)──▶ reranker ≤20 ──▶ top_k ≤8
```

Les valeurs **40, 40, 20, 8** sont des plafonds demandés, non des nombres
obtenus. Si les deux recherches renvoient chacune 40 résultats, leur vivier
fusionné est compris entre **40** (recouvrement total) et **80** (listes
disjointes) ; la contrainte `20 ≤ 40` ne vérifie que la capacité **nominale
sous cette hypothèse**. Une requête peut ne rendre aucun candidat : le
minimum réel possible est **0**, et les comptes `actual_dense_count`,
`actual_sparse_count`, `actual_fused_pool_size`, `actual_reranked_count` et
`actual_top_k_count` restent `null` dans ce plan non exécuté.
`funnel_fill_verified: false` ; seul le pipeline exécuté pourra les mesurer.
`forward_passes_per_query_max: 20` est un **plafond**, pas vingt passes
garanties. Ni le rappel de l'entonnoir ni la qualité du reclassement ne sont
mesurés ici (`funnel_recall_approved: false`,
`reranked_quality_approved: false`).

## Verrou et contrôles exacts

Le verrou `manifests/locks/bge-reranker-v2-m3.lock.json` est **recalculé**, pas
cru sur parole : `bundle_sha256` est reconstruit par
`rag_hermes.artifact_lock.validate_artifact_lock` et vaut bien
`106026bd…56a2eb` sur les 4 fichiers listés. Le prévol exige en outre une
empreinte `sha256` pour `tokenizer.json` et `model.safetensors`, et signale
honnêtement que `config.json` et `tokenizer_config.json` n'en ont pas
(`file_sha256_pins_complete: false`). Il vérifie que `chunking.tokenizer` et
`chunking.tokenizer_revision` sont bien le dépôt et la révision verrouillés du
reranker — un découpage mesuré avec un autre vocabulaire rendrait tous les
comptes de tokens faux. **Aucun octet local n'est lu** :
`local_files_present_verified: false`, `checkpoint_bytes_verified: false`.

Comme pour le prévol vLLM, **les jeux de clés de `chunking`, `reranker`,
`hybrid`, `retrieval`, `models`, du verrou et de chaque entrée de fichier sont
contrôlés à l'identique, pas en sous-ensemble**, et le message nomme la clé
fautive. Le helper de refus est importé du prévol vLLM de la même tranche : une
copie divergente laisserait un prévol accepter ce que l'autre refuse.

## VRAM : ne jamais confondre capacité et consommation

Le plan recopie les trois chiffres du reçu avec leur chemin exact. Un chiffre
non fini (`NaN`/infini), négatif, ou une capacité nulle est refusé avant la
publication du plan ; chaque pic de phase doit aussi rester inférieur ou égal
à la capacité de la carte déclarée dans le même reçu. La forme `float` seule ne
suffit pas à valider une mesure :

| champ du plan | source |
| --- | --- |
| `reranker_peak_allocated_vram_gib` = 1.0978736877441406 | `report.reranker.peak_allocated_vram_gib` |
| `embedding_peak_allocated_vram_gib` = 1.1083498001098633 | `report.embedding.peak_allocated_vram_gib` |
| `card_capacity_vram_gib` = 44.423828125 | `report.hardware.vram_gib` |

44,42 Gio est la **capacité de la carte**, jamais une consommation
(`card_capacity_is_not_a_consumption: true`). Les deux pics sont des maxima de
phases distinctes : les additionner inventerait une empreinte simultanée que
personne n'a mesurée, d'où `simultaneous_peak_vram_gib: null` et
`simultaneous_peak_measured: false`. Un test parcourt tous les nombres du plan
et échoue si l'un d'eux vaut la somme. Enfin, le générateur Qwen2.5-7B sous
vLLM partagerait la même A40 que l'embedder et le reranker : aucune fraction
`--gpu-memory-utilization` n'est validée au regard de ces pics, d'où
`coexistence_with_vllm_fraction_approved: false`.

## Ce que ce prévol ne prouve pas

`reranker_checkpoint_verified`, `tokenizer_identity_verified`,
`real_token_counts_measured`, `fp16_numerics_approved`,
`token_budget_approved`, `funnel_recall_approved`,
`reranked_quality_approved`, `gpu_execution_performed` : tous `false`. Un test
parcourt récursivement le plan et exige que **tout** champ suffixé `_approved`
ou `_verified` soit `false`, pour qu'aucun drapeau ne devienne vrai sans
mesure. La seule affirmation mesurée est celle de la sonde de refus, et c'est
une affirmation **CPU sur `rag_hermes.reranker_budget`**, obtenue avec un
tokenizer synthétique : elle ne dit rien du vrai vocabulaire BGE.

## Tranche suivante, en RED → GREEN sur CPU avant pod

1. Mesurer le vrai nombre de tokens spéciaux du couple pour
   `BAAI/bge-reranker-v2-m3`, à partir du `tokenizer.json` vérifié par
   empreinte, et trancher si `special_token_reserve: 32` doit rester. Tant que
   ce nombre n'est pas mesuré, le headroom nul reste un risque non quantifié.
2. Instrumenter la troncature **à l'intérieur** de l'appel au modèle pour que
   `truncated_pairs` cesse d'être `null`, et faire échouer la campagne si ce
   compteur est non nul. Même `truncated_pairs: 0` déclaré dans un reçu ne
   prouve rien à lui seul : il faudra vérifier l'implantation et l'identité
   des artefacts avant de lever
   `truncation_enforcement_at_model_boundary_verified`.
3. Exercer la voie de refus au moins une fois sur un couple réellement
   sur-budget pendant une exécution instrumentée : `rejected_pairs: 0` signifie
   aujourd'hui « jamais emprunté », pas « jamais nécessaire ».
4. Rapprocher, sur pod réel et avec consentement de coût explicite, les pics
   VRAM par étage et la fraction vLLM effectivement appliquée, générateur et
   retrieval chargés **en même temps**. Les tests CPU ne démontrent ni service
   GPU réel, ni qualité du reclassement, ni empreinte simultanée. Les reçus,
   verrous et datasets existants restent intacts.
