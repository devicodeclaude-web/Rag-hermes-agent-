# Protocole E-1 — qualification EXPLORATOIRE d'un snapshot G1 (CPU)

Statut : proposition technique préparée hors de #182, **aucune restauration réelle
ni validation utilisateur de l'upload**. Point de départ : PR #182 au SHA
`86f87ecd78aa9ce5990f61e6251f37e1acd67e00`. L'index original a été créé
au SHA `880be24cb7285e4a4c9c244c7d8783a711d22d9e` le 29/12/2026.
Le présent protocole n'altère ni la PR #182 ni ses portes G-R1…G-R12.

## Trois propositions NON interchangeables

1. **Exploratoire** : une copie restaurée ressemble, selon les contrôles ci-dessous,
   à un index dérivé du corpus/profil épinglés. Verdict limité à un état observé,
   `EXPLORATORY_ONLY`, éventuellement `BLOCKED/FAIL`.
2. **Provenance historique** : le digest `RAG_G1_INDEX_SNAPSHOT_SHA256` effectivement
   émis par le pod du 29/12 est perdu. G-R11 (#182) demeure **BLOCKED** même si
   le digest recalculé coïncide avec celui du snapshot. Le digest d'un ancien reçu
   du 13/12, à une autre révision, ne remplace jamais celui du 29/12.
3. **Validation G1** : NI restauration NI payloads correspondants ne prouvent
   l'identité historique des vecteurs, les requêtes/métriques, la qualité des
   réponses, une campagne, un audit de fermeture ou une revue humaine. Verdict
   `g1_quality_verified: false`. Aucune réindexation ou exécution GPU ici.

## Constat et origines (ne pas diffuser les fichiers privés)

- Snapshot original Windows **et** copie WSL préservés selon l'opérateur, dans
  `~/hermes-restore-lab/` côté WSL. Fichier :
  `hermes_g1_rag_human_154_v2-5168452870501056-2026-12-29-18-25-37.snapshot`,
  taille 116102144, SHA-256 du **fichier**
  `2a5c9e9f8b0e5ac6cd3c08086b0a7d4bc716d8a00d33ba1cc192bebb9fe3e22c`.
  Ligne exacte de `SHA256SUMS.txt` fournie en texte et concordante ; nos outils
  n'ont pas accès au PC et n'ont pas eux-mêmes relu ces octets.
- Qdrant 1.19.0 x86_64 déclaré vérifié ; ancien serveur arrêté avec Ctrl+C,
  ports 16333/16334, collection vide avant arrêt. **Ne pas réutiliser** son
  storage ni présumer qu'il est toujours arrêté ou vide après redémarrage.
- Code historique : `scripts/index_g1_runpod.py` calcule le digest du manifeste
  de payload canonique AVANT ingestion, puis l'imprime seulement à la fin de
  l'audit ; ce digest ne couvre pas les vecteurs. `scripts/run_g1_campaign.py`
  construit `AutoTokenizer` du reranker, `chunk_document_tokens` à 384 tokens
  avec chevauchement de 64. Aucun encodage BGE-M3 n'est requis pour **rejouer
  les chunks**.
- Entrées attestables en lecture seule : manifeste
  `68df1a8b766134182d6901d4ce949ebc8d4990829533ba2c59fb8f7cedc07f29`,
  corpus `af0631abbffaab14b180abc4531497665a6104d6685328d6abbe53a565c53866`,
  verrou reranker `3b2736e22ebfe9fe173903e1b436561c85ef68e6b9a13eb913ddbd41edc584d6`,
  `tokenizer.json` verrouillé
  `69564b696052886ed0ac63fa393e928384e0f8caada38c1f4864a9bfbf379c15`.
  Révision tokenizer `953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e`,
  `transformers==4.57.6`, `tokenizers==0.22.2` ; les autres fichiers tokenizer
  effectivement lus et leurs empreintes sont inscrits dans la sortie du replay.
- **Calcul CPU local déjà exécuté**, hors PC Windows, sans écrire de dataset ni
  index : 461 documents, 7367 IDs de chunk uniques ; `AutoTokenizer` et
  `Tokenizer.from_str(tokenizer.json)` rendent les mêmes 7367 chunks.
  Candidat dérivé :
  `1bc022a3d07e7ce2273e087c8df79d8f41dab005174d6f7ada4c3e979d5d5849`.
  Il concorde avec un reçu du **13/12** mais cela n'atteste pas l'index du 29/12.
  Les fonctions d'ingestion/payload comparées par SHA au commit historique
  `880be24…` sont identiques dans #182. Une **seconde implémentation distincte**
  sur cet hôte a ensuite recalculé le même digest à partir des entrées brutes,
  avec 7367 IDs de point uniques et 0 divergence champ par champ avec le
  manifeste privé reconstitué ; le script de cette contre-reproduction est
  conservé hors dépôt sous `/root/.hermes/cache/scratch/g1_independent_digest.py`
  (SHA `4f0a58b75523d08bd99895315a820c4528c4f9cc3d513d109ddb24fcc8ad7e1f`).
  Cela ne prouve toujours pas le pod historique. Un second environnement WSL2
  doit reproduire **SHA de code, hashes d'entrée, compte et digest** ; deux
  API d'un même tokenizer sur un même hôte n'équivalent pas à une contre-revue
  indépendante du snapshot.

## Portes et arrêt avant tout effet

E0. Prévol WSL2 x86_64, Python 3.12, `/proc/net/tcp`, Qdrant 1.19.0 et son
archive épinglée, disque libre sur **filesystem Linux WSL** (pas seulement C:),
RAM libre. Les 4,8 Gio annoncés ne garantissent pas la capacité de restaurer
un snapshot de 116 Mo compressés ; vérifier/estimer le stockage réel et prévoir
une marge, sans inventer de seuil. Vérifier ports *dédiés* 17333/17334/17335
libres sur 127.0.0.1, absence de Qdrant non maîtrisé, aucune collection/alias
cible, identité PID/socket, QDRANT__* hérité purgé. Aucun serveur exposé au LAN,
auth locale absente ; usage uniquement sur machine de confiance. La preuve du
`Ctrl+C` passé ne remplace pas un contrôle présent.

E1. Hash du snapshot Windows original, `SHA256SUMS.txt`, copie WSL, taille et
nom exact comparés AVANT essai. Originaux en lecture seule, ne jamais les
renommer, déplacer, écraser, supprimer ou restaurer directement ; éventuelle
copie de travail supplémentaire sous nouveau nom, `sha256sum -c`. Conserver
séparément les trois chemins et leurs hachages dans un journal privé.

E2. Rejouer le corpus depuis la version historique, vérifier ses 461 documents
et tous les hashes ci-dessus ; écrire `producer-chunks.reconstructed.json`
HORS dépôt, dans un répertoire privé neuf en mode 0700, fichier mode 0600.
`check_code_revision` exige HEAD complet et worktree propre. Le script
`scripts/g1_reconstruct_cpu.py` refuse les sources modifiées par rapport au
code historique, confronte les deux chemins de tokenisation, produit le SHA du
fichier de chunks et rapporte SHA de code/entrées/modèle. Une deuxième
reproduction indépendante sur WSL2 avec le même SHA de code et versions doit
rendre exactement le même nombre de chunks, les mêmes IDs et le même digest ;
tout désaccord => STOP, pas de correction manuelle des entrées.
**N'utiliser ce digest reconstruit que dans E, jamais comme `--logical-sha256`
original de #182.**

E3. Les tests RED/GREEN du comparateur et de l'acquisition/upload couvrent faux
digest, omission/duplication/pagination cyclique, association ID/chunk_id,
ordre des chunks, ACL, schéma, NaN/Inf/bool/zéro et sparse invalide. Les tests
s'exécutent en Python normal et `-O`. Refaire la suite CPU et une contre-revue
adversariale sur le **SHA final** et l'arbre de fusion virtuelle. La contre-revue
doit contrôler aussi qu'aucun chemin alternatif ne publie PASS historique/G1 ni
ne modifie snapshot/dataset. Si NO-GO, corriger puis recommencer sur un nouveau
SHA.

E4. **Après nouvel accord explicite seulement** : instance Qdrant 1.19.0 dédiée,
stockage neuf sur ext4 WSL, cible physique neuve et distincte de l'originale,
ports 17333/17334/17335 (seulement s'ils sont réellement libres). Vérifier
processus/sockets et `list_collections` + absence d'alias. Un seul upload
`priority=snapshot` avec `checksum` serveur, jamais le défaut `replica`, jamais
l'ancienne instance 16333/16334, jamais l'outil #182 avec un hash reconstruit
passé comme `--logical-sha256`. En cas de retour incertain/échec : arrêt
contrôlé ; conserver le storage et la cible, inspection en lecture seule,
aucun retry sur les mêmes noms. Le module dédié
`scripts/g1_exploratory_restore.py` ne prend **aucun** `--logical-sha256`
historique, impose révision propre, provenance CPU du candidat avec **SHA exact
des blobs du code historique**, fichiers tokenizer locaux vérifiés par octets
(`--tokenizer-dir` obligatoire hors synthétique), manifestes privés 0600 sous
répertoire 0700, archive verrouillée et version 1.19.0, stockage privé neuf,
ports dédiés et collection/alias absents avant un seul upload. Son existence
n'autorise aucun upload réel.

E5. Lecture exhaustive sur l'instance isolée : `count exact=true` = 7367 ;
scroll **sans filtre** jusqu'à `next_page_offset=null` avec curseurs non répétés,
IDs uniques, 461 `document_id`, répartition par document et correspondance
pour chacun des 7367 tuples ID/chunk_id. Comparer **chaque payload entier**
avec le manifeste E2 via `verify_index_snapshot` (texte, positions, provenance,
ACL : tenant, visibilité, groupes/utilisateurs autorisés, owner,
classification, versions, tombstone, source_sha). Métadonnées collection
`green/ok`, dense nommé de 1024, `Cosine`, sparse nommé, onze index de payload
dont `tenant_id` `is_tenant:true`. Inventorier tous les vecteurs par ID : dense
présent, longueur 1024, coordonnées numériques finies représentables en
float32 et vecteur non nul ; sparse facultatif par point mais **au moins un
point sparse est requis** pour écarter un inventaire entièrement dense-only
incompatible avec la voie hybride attendue. S'il existe, le sparse a des
indices uint32 uniques et des poids float32 finis strictement positifs. Déclarer
`dense_only_points` et `sparse_points`, ne jamais inventer un sparse manquant.
Le comparateur CPU pur `qualify_observed` et l'acquisition REST `collect_inventory`
existent : comptes exacts avant/après, pages jusqu'au curseur nul, IDs uniques,
lecture vectorielle par lots de 100 et schéma lu sur la même instance isolée.
Le banc Qdrant réel 1.19.0 en CI doit encore vérifier le snapshot
**synthétique** ; aucune preuve du snapshot utilisateur. Une lecture successive
n'est pas une transaction ni une preuve d'immuabilité ou d'identité historique
des vecteurs.

E6. Émettre un reçu privé **nouveau** `g1_exploratory_receipt.v1`, avec SHA
du fichier snapshot lu sur WSL (SHA Windows conservé séparément par l'opérateur,
non revérifié automatiquement), SHA du code historico-producteur rapporté par
le replay CPU, SHA du code de vérification, hachages des entrées/tokenizer/
chunks reconstitués, comptes par document, métriques sparse/dense-only,
horodatage et identité PID/starttime/ports de session Qdrant. Le fichier du
rapport de provenance CPU est vérifié contre les octets lus au prévol,
recomparé après l'arrêt de la session et cité par le SHA de ces mêmes octets ;
un changement des octets détecté au contrôle final bloque le reçu. Les deux
entrées producteur doivent encore être des fichiers réguliers non symlink en
mode privé sous parent privé au contrôle final : une modification de permissions
ou une substitution par symlink bloque le reçu même si les octets sont
identiques. Le rapport de provenance
n'accepte que les clés exactement émises par le replay CPU (ou par le banc
synthétique) ; toute clé supplémentaire, notamment un drapeau imbriqué dans
`report`, bloque avant toute session. Il ne s'agit pas d'une protection
transactionnelle contre un processus du même utilisateur qui modifierait les
fichiers entre le dernier contrôle et l'écriture du reçu : l'opérateur doit
garder seul le contrôle du répertoire privé. Les empreintes des fichiers modèle
non épinglés dans le verrou sont vérifiées contre les octets locaux, **pas**
contre un témoin historique indépendant. Répertoire parent
privé 0700, fichier reçu 0600 créé exclusivement APRÈS arrêt confirmé ; aucun
écrasement. Verdicts séparés : `EXPLORATORY_ONLY` si E0-E5 réussissent ;
`historical_g_r11: BLOCKED`, `vector_identity_verified: false`,
`g1_quality_verified: false`. Si un seul contrôle échoue/incomplet :
**aucun reçu positif**, preuves préservées, aucune campagne G1.

## Prochaine session Windows — commandes de prévol SANS restauration

Exécuter **une commande à la fois**, dans PowerShell ; renvoyer les sorties
avant d'adapter les chemins. Aucune des commandes suivantes ne démarre Qdrant :

```powershell
wsl -- bash -lc 'ls -la ~/hermes-restore-lab'
wsl -- bash -lc 'uname -m; python3.12 --version; df -h ~/hermes-restore-lab; free -h'
wsl -- bash -lc 'git -C ~/hermes-restore-lab rev-parse HEAD'
```

La dernière suppose que le dépôt Git est directement dans le lab ; si non,
NE PAS la lancer telle quelle : lire le résultat de la première commande et
adapter le chemin. Même règle pour toute commande à chemin privé.

Après contrôle de l'arbre de travail, du SHA de code **publié et contre-revu**,
de la disponibilité locale des cinq petits fichiers tokenizer, des versions CPU
épinglées et d'un dossier privé distinct, la commande CPU E2 aura la forme
ci-dessous. Elle **ne restaure rien** et ne doit pas être copiée avant que ces
chemins et le SHA complet soient établis :

```bash
umask 077
PYTHONPATH=. python3.12 scripts/g1_reconstruct_cpu.py \
  --root "$PWD" --tokenizer-dir "/CHEMIN/VERIFIE/DU/TOKENIZER" \
  --code-sha "SHA_COMPLET_DU_CANDIDAT_CONTRE_REVU" \
  --manifest-out "/CHEMIN/PRIVE/NEUF_0700/producer-chunks.reconstructed.json" \
  > "/CHEMIN/PRIVE/NEUF_0700/replay-provenance.json"
```

Le futur outil E-1 exige **les deux fichiers**, leur SHA, le digest dérivé,
le SHA complet et une archive Qdrant 1.19.0 verrouillée. Sa CLI
`scripts/g1_exploratory_restore.py --help` est consultable sans effet.
Cette commande imprime les hachages et le digest **reconstruit**, jamais un
reçu historique. La commande d'upload réel reste RETENUE jusqu'au prochain
accord explicite et à la contre-revue du SHA final. Ne pas utiliser
`scripts/g1_qdrant_restore.py` avec le digest reconstruit pour forcer son G-R11.
