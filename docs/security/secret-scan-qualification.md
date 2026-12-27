# Qualification des alertes du scanner de secrets interne

**Date : 24 décembre 2026. Dépôt : `devicodeclaude-web/Rag-hermes-agent-`,
visibilité PUBLIC (vérifié par `gh repo view --json visibility`).**

> **Mise à jour du 26 décembre 2026.** Branche rebasée sur `origin/main`
> (31 commits intercalés, sans conflit) et trois réserves de revue levées :
> le décompte 13 alertes / 10 exemptions est réconcilié ligne par ligne
> (§ 2.1), le scanner est rejoué sur le périmètre élargi sans alerte nouvelle
> ni exemption périmée (§ 5), et l'exposition historique des 16 artefacts
> privés de `data/review/` est tranchée sur preuve (§ 4.1 : jamais exposés,
> aucune rotation requise).

## 1. D'où venaient les « 13 alertes »

Le compte de 13 ne vient d'aucun service GitHub. Sur ce dépôt, au moment de
cette qualification :

| Source | État constaté |
|---|---|
| GitHub secret scanning | désactivé (API : `Secret scanning is disabled on this repository`) |
| GitHub code scanning | aucune analyse (`no analysis found`) |
| Dependabot | désactivé (`Dependabot alerts are disabled`) |
| `gitleaks` sur l'historique **public** | 1 trouvaille, déjà exemptée dans `.gitleaksignore` |
| `scripts/scan_secrets.py` (scanner interne) | **13 trouvailles** |

Les 13 alertes sont donc **la sortie du scanner interne du dépôt**, et de lui
seul. Avant cette tranche, ce scanner n'était référencé par **aucun workflow,
aucun test et aucun document** : il sortait en échec en permanence sans qu'un
seul contrôle ne le lise.

La trouvaille `gitleaks` sur l'historique public est
`tests/test_secret_scan.py` au commit `208c951d` : une fixture volontairement
rédigée pour tester le scanner lui-même, déjà enregistrée comme faux positif
exact dans `.gitleaksignore`. Aucun identifiant réel n'a été publié.

## 2. Qualification des 13 alertes

Les 13 alertes proviennent toutes de la règle `assigned_secret`, qui déclenche
sur un nom de variable (`secret`, `token`, `api_key`…) affecté à un littéral
d'au moins douze caractères. **Zéro identifiant réel.** Deux familles :

**Témoins de non-divulgation (8 alertes).** Les tests de sécurité nomment
délibérément `secret` une valeur dont ils exigent ensuite l'**absence** d'une
sortie. La règle se déclenche donc précisément sur le vocabulaire des tests
qui protègent le produit.

| Fichier | Rôle du témoin |
|---|---|
| `tests/test_canonical_reconciliation.py` (×4) | jeton et compteurs forgés, dont le `repr` du plan de divergence et le rendu CLI doivent masquer la valeur |
| `tests/test_g1_bound_campaign.py` (×1), `tests/test_g1_report.py` (×3) | `CAUSE-DETAIL-MUST-NOT-LEAK` : le texte d'exception d'un générateur inconnu ne doit jamais atteindre le rapport ni le reçu |

**Fixtures de test (5 alertes).** Valeurs factices confinées au processus de
test : un jeton délibérément **inconnu** pour obtenir un 401
(`tests/test_http_api.py`), des secrets de signature ou d'identité Qdrant
(`tests/test_mint_qdrant_jwt.py`, `tests/test_qdrant_identity.py`), une clé
attendue par une assertion sur une fabrique **moquée**
(`tests/test_provision_new_generation_cli.py`), un marqueur de tokenizer dont
les journaux ne doivent pas révéler les octets
(`tests/test_token_chunking_profile.py`).

Le détail entrée par entrée, avec justification, vit dans
`.secret-scan-allowlist.json`.

### 2.1 Pourquoi 13 alertes mais seulement 10 exemptions

Le décompte de ce document (13) et la taille de `.secret-scan-allowlist.json`
(10 entrées) ne se contredisent pas : **ils ne comptent pas la même chose.**

- Le scanner émet **une alerte par LIGNE** déclenchante : c'est une position
  dans un fichier (`SecretFinding(path, line, …)`).
- L'exemption, elle, porte sur un **couple (chemin, sha256 de la valeur)**,
  sans numéro de ligne. Une entrée couvre donc **toutes les occurrences de la
  même valeur dans le même fichier**.

**Aucune alerte n'a disparu, n'a été corrigée ni regroupée arbitrairement :
les 13 sont toujours présentes et les 13 sont qualifiées.** L'écart de 3 est
exactement le nombre d'occurrences **répétées** d'une valeur déjà exemptée au
même chemin. Recensement obtenu en rejouant le scanner avec une liste
d'exemption **vide** (13 alertes brutes), puis en dédoublonnant par couple
(10 couples distincts) :

| # | Alerte (chemin:ligne) | Règle | Empreinte (8 car.) | Devenir |
|---|---|---|---|---|
| 1 | `tests/test_canonical_reconciliation.py:518` | `assigned_secret` | `21f9dbff` | **exemptée** — entrée 1 |
| 2 | `tests/test_canonical_reconciliation.py:634` | `assigned_secret` | `21f9dbff` | **exemptée par la MÊME entrée 1** (occurrence répétée) |
| 3 | `tests/test_canonical_reconciliation.py:653` | `assigned_secret` | `7c863c64` | **exemptée** — entrée 2 |
| 4 | `tests/test_canonical_reconciliation.py:826` | `assigned_secret` | `e9b26110` | **exemptée** — entrée 3 |
| 5 | `tests/test_g1_bound_campaign.py:242` | `assigned_secret` | `66f16e06` | **exemptée** — entrée 4 |
| 6 | `tests/test_g1_report.py:154` | `assigned_secret` | `66f16e06` | **exemptée** — entrée 5 |
| 7 | `tests/test_g1_report.py:180` | `assigned_secret` | `66f16e06` | **exemptée par la MÊME entrée 5** (occurrence répétée) |
| 8 | `tests/test_g1_report.py:202` | `assigned_secret` | `66f16e06` | **exemptée par la MÊME entrée 5** (occurrence répétée) |
| 9 | `tests/test_http_api.py:209` | `assigned_secret` | `c48359ee` | **exemptée** — entrée 6 |
| 10 | `tests/test_mint_qdrant_jwt.py:11` | `assigned_secret` | `e64e8d53` | **exemptée** — entrée 7 |
| 11 | `tests/test_provision_new_generation_cli.py:116` | `assigned_secret` | `ccce1cbb` | **exemptée** — entrée 8 |
| 12 | `tests/test_qdrant_identity.py:15` | `assigned_secret` | `63ed1580` | **exemptée** — entrée 9 |
| 13 | `tests/test_token_chunking_profile.py:176` | `assigned_secret` | `93e21890` | **exemptée** — entrée 10 |

Bilan : **13 exemptées, 0 corrigée, 0 disparue, 0 non qualifiée.**
13 alertes − 3 occurrences répétées (lignes 634, 180, 202) = 10 entrées.

Deux conséquences de la conception méritent d'être lues dans ce tableau :

- Les alertes 5 à 8 partagent **la même empreinte** `66f16e06` mais occupent
  **deux fichiers**, donc **deux entrées** (4 et 5). L'exemption étant liée au
  chemin, déplacer ce témoin dans un troisième fichier relèverait une alerte
  neuve — c'est voulu.
- Le tableau désigne chaque alerte par **chemin + ligne + règle + 8 caractères
  d'empreinte**. Aucune valeur, aucun fragment de littéral n'est reproduit ;
  une empreinte sha256 tronquée n'est pas réversible.

Les numéros de ligne valent pour l'état de la branche à la date de la section 5
et bougeront avec les fichiers de test ; l'identité stable d'une alerte reste
le couple (chemin, sha256), qui est ce que la porte vérifie.

## 3. Ce qui change

Qualifier sans mécanisme ne tient pas : la qualification pourrirait dès le
prochain test. Le scanner distingue désormais une alerte **qualifiée** d'une
alerte **nouvelle**.

- L'exemption porte sur le couple **(chemin, sha256 de la valeur)**. Déplacer
  le même littéral dans un autre fichier relève l'alerte : une exemption n'est
  jamais un blanc-seing.
- La liste **n'enregistre jamais la valeur en clair**, seulement son sha256 :
  une liste qui recopierait le littéral créerait une seconde copie du secret.
- Chaque entrée porte une **justification non vide** ; le chargement échoue
  sinon, comme sur un sha mal formé ou une entrée dupliquée.
- Une entrée qui ne correspond plus à aucune alerte est signalée **PÉRIMÉE**
  et fait échouer la porte : la liste ne peut pas grossir en silence.

Exemption légitime = fixture ou témoin de test. **La seule réponse correcte à
un vrai identifiant reste sa rotation et son retrait de l'historique**, jamais
une entrée dans ce fichier.

Deux fichiers restent exemptés **en entier** par `SKIP_PATHS` : les fixtures du
scanner lui-même (`tests/test_secret_scan.py`,
`tests/test_secret_scan_allowlist.py`), que scanner produirait un faux positif
circulaire. Sauter un fichier entier est plus large qu'exempter une valeur :
un test verrouille la composition exacte de cette liste pour qu'aucun fichier
de production n'y soit glissé.

## 4. Exposition corrigée : `data/review/` sur un dépôt public

`data/review/` mélange des lots d'annotation légitimement suivis (36 fichiers)
et des artefacts **privés** non suivis mais **non ignorés** : 16 fichiers, dont
trois clés de levée d'aveugle de la revue G0 et des grilles nominatives de
relecteurs. Un seul `git add data/review/` les publiait sur un dépôt public et
détruisait l'aveuglement de la revue.

Ces motifs sont désormais ignorés par git, et `tests/test_private_review_artifacts.py`
verrouille les deux sens : les artefacts privés sont ignorés, les lots
d'annotation restent suivis.

### 4.1 Ces 16 artefacts ont-ils été publiés à un moment quelconque ?

Un fichier **désormais** ignoré n'est pas un fichier qui n'a **jamais** été
exposé : `.gitignore` n'a aucun effet rétroactif et n'agit pas sur un chemin
déjà suivi. La question a donc été tranchée sur l'historique lui-même, pas sur
l'état courant.

**Méthode (deux preuves indépendantes, sur la branche rebasée sur `main`) :**

```
# 1. Tout chemin data/review/ de TOUT objet atteignable, toutes refs confondues
git rev-list --objects --all | grep 'data/review/' | awk '{print $2}' | sort -u
#   -> 36 chemins distincts, dont 0 correspondant à *key.json, *private* ou g0-*

# 2. Recherche directe sur les motifs privés, historique complet, toutes refs
git log --all --full-history --oneline -- \
    'data/review/g0-*' 'data/review/*key.json' 'data/review/*private*'
#   -> 0 commit retourné (sortie vide)
```

Chacun des **16** artefacts privés a ensuite été confronté nommément à la liste
exhaustive issue de la preuve 1 : **aucun n'y figure**, et les 16 sont bien
ignorés aujourd'hui (`git check-ignore -q`).

**VERDICT : jamais exposés.** Les 16 artefacts privés de `data/review/` — dont
les **trois clés de levée d'aveugle** (`g0-full-blind-review-key.json`,
`g0-closed-book-blind-review-key.json`, `g0-reviewers-private-key.json`) et les
grilles nominatives de relecteurs — **n'ont jamais été suivis par git dans un
commit atteignable**, sur aucune branche, aucun tag, aucune ref distante. Les
36 chemins jamais sortis de `data/review/` dans l'historique sont **tous** des
lots d'annotation légitimement publics (`dataset-*`, `deficit2-*`,
`_v3_review_order.json`) — exactement les 36 fichiers suivis aujourd'hui.

**Conséquence : aucune rotation de clé n'est requise.** L'aveuglement de la
revue G0 n'a jamais été rompu par le dépôt. Le risque qualifié ici était bien
**prospectif** (un `git add data/review/` distrait suffisait), et non un
incident déjà survenu. Aucune réécriture d'historique n'est donc nécessaire —
ce qui est heureux, car elle n'aurait de toute façon pas effacé les copies
déjà clonées.

Cette vérification est une **constatation datée**, pas une garantie permanente :
c'est `tests/test_private_review_artifacts.py` qui empêche la régression, en
refusant qu'un artefact `g0-*` redevienne suivi.

## 5. Preuves

Rejouées le **26 décembre 2026** sur la branche **rebasée sur `origin/main`**
(31 commits intercalés depuis la rédaction initiale, rebase sans conflit) :

- `PYTHONPATH=. python -m unittest tests.test_secret_scan tests.test_secret_scan_allowlist tests.test_private_review_artifacts` : **21 tests, OK**.
- `PYTHONPATH=. python scripts/scan_secrets.py` : `OK : 659 fichiers traqués
  scannés, aucune alerte non qualifiée, aucune exemption périmée.`
- **Non-régression après rebase** : les 31 commits intercalés ont fait passer
  le périmètre scanné de **574 à 659 fichiers traqués** (+85) **sans produire
  une seule alerte nouvelle** et **sans périmer une seule exemption**. Les 10
  entrées sont toutes encore utilisées, les 13 alertes toutes encore
  qualifiées : la liste n'a eu besoin d'aucun ajout ni d'aucun retrait.
- **Falsification exécutée** : l'ajout d'un fichier suivi affectant une valeur
  factice de 31 caractères à une variable nommée `api_key` fait échouer la CLI
  **et** le test d'intégration (`ECHEC : 1 alerte(s) non qualifiée(s)`) ; son
  retrait les fait repasser. La porte détecte donc réellement un secret neuf,
  elle ne se contente pas d'être verte. La ligne exacte n'est pas reproduite
  ici : `gitleaks` scanne aussi la documentation, et la recopier ferait
  échouer la CI pour un littéral qui n'a jamais été un identifiant.
- **Couverture CI confirmée** : le workflow `Lock install x86_64 Python 3.12`
  enchaîne `scripts/verify_lock_install.py` → `scripts/run_ci_strict.py` →
  `unittest discover tests/`. Les trois fichiers de tests de cette tranche
  vivent bien dans `tests/` et `discover` les ramasse (vérifié : 21 tests
  collectés sur les 2116 du dépôt). La porte est donc réellement appliquée en
  CI par le test d'intégration
  `test_tracked_files_have_no_unqualified_finding_and_no_stale_entry`.
- **Falsification du verrou G0 exécutée** : forcer un `data/review/g0-*.json`
  en suivi (`git add -f`) fait échouer
  `test_no_g0_review_artifact_is_tracked` en nommant le fichier fautif ; son
  retrait le fait repasser. Ce test a été ajouté parce que le filtre
  `key.json|private` du test voisin **laissait passer les grilles nominatives**
  (`g0-reviewer-*-with-sources.csv`, `g0-arbitrage-*`), qui ne contiennent
  aucun des deux motifs : sur le lot G0, c'est le **préfixe** qui fait foi.

**Deux défauts de cette tranche ont été trouvés par la CI, pas en local**, et
sont consignés parce qu'ils se reproduiront :

1. La première version de ce document **recopiait** la ligne exacte de la
   falsification ; `gitleaks`, qui scanne tout l'historique, l'a refusée. Le
   commit a dû être **amendé** puis force-poussé : corriger dans un commit
   suivant aurait laissé la valeur dans l'historique.
2. La porte scanne les fichiers **suivis par git**. Lancée avant le `git add`,
   elle ne voyait pas son propre fichier de tests et passait au vert à tort ;
   une fois le fichier suivi, ses littéraux de fixture ont fait échouer la CI.
   Toute porte de ce type doit être rejouée **après** le staging.

### 5.1 Contre-revue indépendante — réserve P2 (27 décembre 2026)

Le parseur initial acceptait et ignorait les propriétés JSON supplémentaires,
à la racine comme dans chaque entrée. Cela permettait de déposer une donnée en
clair dans un champ non reconnu tout en obtenant un chargement réussi : la
promesse « seulement le sha256, jamais la valeur en clair » n'était donc pas
imposée par le schéma. L'inventaire actuel a été contrôlé : les dix entrées
n'emploient que `path`, `sha256` et `reason` ; aucune copie via un champ
supplémentaire n'y est constatée. La gravité P2 qualifie une **garantie non
appliquée**, pas un incident d'exposition avéré.

Deux tests ont été exécutés **rouges** sur le SHA `13cb2f7` : entrée et racine
avec un champ inconnu, sans aucune valeur sensible. Le correctif refuse ces
clés et conserve les deux champs documentés à la racine (`comment` et
`entries`). Un troisième test a reproduit la régression intermédiaire où le
champ `comment` légitime était rejeté, puis sa conservation a été vérifiée.
Les 19 tests ciblés, la CLI de scan et la suite CPU complète locale
(2120 tests, 72 ignorés, 2 échecs attendus) passent après correction ; la CI
et la contre-revue du nouveau SHA restent à confirmer.

**Limite persistante :** `reason` et `comment` sont du texte libre ; le rejet
des clés inconnues empêche une voie de copie accidentelle, mais ne prouve pas
qu'un humain n'insérera jamais un secret dans ces champs. Leur revue humaine
et le contrôle des changements restent nécessaires. Ne pas présenter ce
correctif comme une preuve absolue d'absence de secrets.

## 6. Ce que cette tranche ne fait pas

- Elle **ne branche pas** le scanner dans un workflow CI : toucher `.github/`
  demande une décision explicite. Tant que ce branchement n'est pas fait, la
  porte n'est appliquée que par le test d'intégration de la suite CPU.
- Elle ne réécrit pas l'historique git et ne touche pas à `.gitleaks.toml` ni
  à `.gitleaksignore`.
- Elle ne retire pas les artefacts privés déjà présents dans les répertoires de
  travail locaux : elle empêche seulement leur publication accidentelle.
- Aucun identifiant n'a été vu, copié ou transmis au cours de cette
  qualification : le scanner ne manipule que des empreintes et des aperçus de
  huit caractères.
