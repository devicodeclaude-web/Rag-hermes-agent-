# Course de propriétaire à l'import mémoire — preuve CPU

> Historique du correctif isolé `703a178`, avant intégration de #158. Pour l'état intégré et les limites confirmées, voir `memory-security-b.md`.

Base isolée : `origin/main=a85f639df681259344bb9a8e1a8289663ec26af7` ; branche `fix/memory-owner-atomicity`. Aucune reprise de la PR brouillon #158, aucun changement de registre canonique ni de Qdrant.

## Frontières et invariants

- HTTP : `http_api._document` fixe `tenant_id` et `owner_id` depuis le contexte authentifié, pas depuis le corps JSON (`rag_hermes/http_api.py:82-110`). `RagService.import_document` refuse les écarts entre document et contexte, puis refuse le remplacement si `_document_owners[(tenant_id, document_id)]` désigne déjà un autre utilisateur. En mémoire, cette carte n'est pas persistée ni indépendante de l'import.
- Avant correction (`service.py` sur la base), la lecture de la carte, le chunker et le remplacement des passages n'étaient pas atomiques. Deux propriétaires du **même tenant et du même document_id** pouvaient chacun voir une clé absente, puis publier tour à tour leurs chunks et leur propriétaire. La fenêtre entre affectation de la liste filtrée à `_chunks` et son `extend(chunks)` exposait aussi une liste vide à `_search` : abstention transitoire en présence d'un document pourtant valide.
- Après correction (seulement `repository is None`), un verrou réentrant par instance protège la vérification du propriétaire, le chunker et la publication d'une **nouvelle liste complète**, puis l'annotation du propriétaire. La recherche prend une référence de snapshot sous le même verrou ; `LexicalRetriever` copie ensuite cette liste non modifiée. Une exception du chunker ou un import vide n'efface pas l'ancienne version. Les lectures qui commencent pendant la publication attendent ou observent un état complet ; le rendu/générateur peut se terminer après une révision ultérieure, mais ses preuves restent celles du snapshot capturé.

## Impact de sécurité exact

Un Bob authentifié dans le **même tenant** peut gagner la course d'une première importation du même identifiant et remplacer, temporairement ou durablement selon l'ordonnancement, la version d'Alice malgré l'interdiction de remplacement par un autre propriétaire. Bob peut y injecter texte, ACL et `source_uri` : corruption de réponse/citation et disponibilité dégradée pour Alice ; si les chunks de Bob sont visibles par Alice (ACL choisie par Bob : public, `allowed_users`, groupe), elle peut recevoir un contenu/citation forgés. Le test RED constate deux imports réussis et la fenêtre de lecture vide ; il ne prétend pas démontrer une fuite du contenu privé d'Alice vers Bob. `filter_authorized` continue à filtrer selon tenant, classification et ACL du chunk ; cette course seule ne prouve **pas** de lecture inter-tenant, ni un contournement de classification. Le service mémoire partage son état uniquement dans l'instance du processus ; ce correctif n'est pas un verrou distribué.

## Reproduction et exécution

Prérequis : checkout de la base ci-dessus, venv `/root/work/venv`, `PYTHONPATH=.`. Copier uniquement `tests/test_memory_owner_race.py` sur la base **sans** la modification de `service.py`, puis lancer :

```sh
PYTHONPATH=. /root/work/venv/bin/python -m unittest tests.test_memory_owner_race -v
```

**RED observé avant correction** : deux échecs (Bob obtient `ImportResult` au lieu d'un `PermissionError` ; lecture concurrente `abstained=True`). Le test des propriétaires garde Alice dans le chunker jusqu'à la tentative de Bob ; le test de lecture suspend l'écrivain immédiatement après l'affectation de `_chunks`. Les attentes bornées ne simulent ni Qdrant ni horloge extérieure.

**GREEN observé après correction** : les deux tests passent (5 répétitions également), ainsi que `tests.test_service` + `tests.test_http_api` : 67 tests OK. Suite CPU complète :

```sh
PYTHONPATH=. /root/work/venv/bin/python -m unittest discover -s tests -q
```

Résultat local : **1962 tests, OK, 72 ignorés**, ~117 s. La sortie comporte des avertissements `fork` multithread et socket non fermée ; les tests QA négatifs impriment des violations attendues. Ce passage local avec ignorés n'est pas la porte CI stricte avec intégration Qdrant ; aucun GPU exécuté.

## Limites distinctes

- Le chemin `repository is not None` garde son ancien protocole ; l'autorisation propriétaire locale y reste potentiellement sujette à une course, à examiner avec les garanties réelles du registre canonique, du stockage et de la barrière Qdrant avant de revendiquer une correction persistée ou multi-hôte. Aucun changement de ces composants ici.
- La PR #158 ajoute une validation des chunks **retournés** à l'import, non fusionnée dans cette base. Ce correctif n'intègre pas cette garde : il protège l'atomicité et l'ordre, pas la provenance indépendante du document ni un chunker injecté malveillant. `chunk_id` seul n'est pas une identité globale de citation.
- Un chunker injecté lent bloque les autres imports mémoire de la même instance ; les lectures attendent aussi qu'il termine. Ce compromis à verrou global évite les races sans gestion de verrous par clé. Les appels extérieurs au service qui mutent directement `_chunks` ou `_document_owners` ne sont pas protégés par le contrat public.
