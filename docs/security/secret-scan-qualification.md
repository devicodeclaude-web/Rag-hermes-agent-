# Qualification des alertes du scanner de secrets interne

**Date : 24 décembre 2026. Dépôt : `devicodeclaude-web/Rag-hermes-agent-`,
visibilité PUBLIC (vérifié par `gh repo view --json visibility`).**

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

## 5. Preuves

- `PYTHONPATH=. python -m unittest tests.test_secret_scan tests.test_secret_scan_allowlist tests.test_private_review_artifacts` : 20 tests.
- `PYTHONPATH=. python scripts/scan_secrets.py` : `OK : 574 fichiers traqués
  scannés, aucune alerte non qualifiée, aucune exemption périmée.`
- **Falsification exécutée** : l'ajout d'un fichier suivi affectant une valeur
  factice de 31 caractères à une variable nommée `api_key` fait échouer la CLI
  **et** le test d'intégration (`ECHEC : 1 alerte(s) non qualifiée(s)`) ; son
  retrait les fait repasser. La porte détecte donc réellement un secret neuf,
  elle ne se contente pas d'être verte. La ligne exacte n'est pas reproduite
  ici : `gitleaks` scanne aussi la documentation, et la recopier ferait
  échouer la CI pour un littéral qui n'a jamais été un identifiant.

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
