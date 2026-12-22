# Tranche B — intégration sécurité mémoire

Base `origin/main=a85f639df681259344bb9a8e1a8289663ec26af7`. Intégration par cherry-pick explicite de la PR #158 (`7a64748`, `8c51ad1`, `ef2bfd68`), du verrou propriétaire `703a178`, et des tests de contre-revue `2b30fd4`. Le conflit de `service.py` a été résolu en conservant **à la fois** la capture/validation de provenance de #158 et le verrou/la construction-avant-publication de `703a178`. Aucun changement du défaut permissif `strict_citations=False` de V1 ni des ACL.

## Invariants exercés

- `Document(state != "active")` est refusé à l'entrée de `RagService.import_document`, **avant** le chunker et le dépôt, sans modifier la version ni la carte propriétaire ; cela couvre mémoire et repository injecté. Le registre canonique conserve sa propre transition `mark_inactive`.
- En mémoire, le verrou par instance couvre check propriétaire, snapshot du document, chunker, validation des chunks et publication d'une nouvelle liste complète. Les chunks retournés doivent correspondre à la source pré-chunker : identité/ACL, versions, URI, hash, offsets et texte ; l'ancienne liste reste identique sous les pannes du chunker ou une preuve forgée. Le lecteur de production prend le verrou seulement pour capturer le snapshot ; la construction-avant-publication est une défense en profondeur pour les lecteurs directs sans verrou.
- `chunk_id` n'est pas global : l'identité des citations est vérifiée avec `(document_id, chunk_id, source_uri, quote)` contre le chunk cité ; l'identité des points est dérivée de `(tenant_id, document_id, chunk_id, source_sha, doc_version)`.
- Deux importateurs concurrents de la même instance ne peuvent revendiquer la même clé sous deux propriétaires ; un test intercalé verrouille la lecture pendant la publication. Le chemin persistant est couvert par le registre canonique (threads et second processus `spawn`), avec un **double** de dépôt, pas un vrai serveur Qdrant.

## Exécution locale CPU

- RED du test `tests/test_memory_security_b.py` avant la garde d'état : **2 échecs attendus** (`inactive` accepté et callbacks appelés). GREEN : **47 passed, 2 xfailed** sur les tests ciblés avec `tests/test_service.py`, `tests/test_memory_owner_race.py` et `tests/test_owner_isolation_counter_review.py` ; idem sous `python -O` (avertissement pytest sur les assertions optimisées).
- `PYTHONPATH="$PWD" /root/work/venv/bin/python -m pytest -q tests` : **1907 passed, 72 skipped, 2 xfailed**, 835 subtests, 3 avertissements `fork` multithread. Le premier essai sans `PYTHONPATH` avait **un échec d'environnement** : un sous-processus CLI ne trouvait pas `rag_hermes` ; le rerun avec chemin explicite est vert.
- `tests/test_owner_isolation_counter_review.py` est identique octet pour octet au blob du commit `2b30fd4` (SHA-256 `ab5a30ecf37cbf7068ea8dbce0a119f125d12314accfe5da3a567de536701778`). Ses **deux expected failures** restent visibles : revendication par second worker et après redémarrage du mode mémoire.

## Limites / décision

Mode mémoire **mono-instance, volatil** : verrou et propriétaires non partagés entre workers, ni persistés au redémarrage. Le chunker lent bloque toutes les lectures/imports de l'instance durant son exécution. Le chemin repository injecté n'est pas rendu transactionnel par cette intégration ; pour la persistance, seule la barrière canonique donne la garantie de propriété. Les tests ne prouvent pas la reprise après panne mi-écriture Qdrant ni une exécution GPU. Une incohérence registre/index reste fail-closed et peut rendre indisponible une recherche entière. Ne pas annoncer #71 close, ni fusionner avant décision sur ces limites et contrôle CI.
