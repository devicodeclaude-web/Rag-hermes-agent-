"""Contre-revue du correctif 703a178 : portées NON couvertes.

Trois familles, volontairement séparées :

1. `AtomicMemoryPublicationTests` : épingle la propriété STRUCTURELLE du
   correctif (construire la liste complète AVANT de la publier) sans dépendre
   du verrou. Les deux tests livrés avec 703a178 survivent à la mutation qui
   réintroduit la fenêtre vide ; celui-ci la tue.
2. `MemoryOwnershipScopeTests` : défauts CONFIRMÉS que le `RLock` d'instance
   ne peut pas couvrir (deuxième worker, redémarrage). `expectedFailure` :
   ce sont des manques d'ARCHITECTURE du mode mémoire, pas des régressions.
3. `PersistentOwnershipTests` : preuves POSITIVES que la garantie de propriété
   du chemin persistant vient du registre canonique (même processus,
   redémarrage, et vrai second processus `spawn`). Qdrant est remplacé par un
   DOUBLE : ces tests ne disent rien du vrai serveur Qdrant.
"""

from __future__ import annotations

from dataclasses import replace
import multiprocessing
from pathlib import Path
import tempfile
import threading
import unittest

from rag_hermes.acl import AuthorizationContext
from rag_hermes.canonical_registry import (
    CanonicalDocumentRegistry,
    wrap_repository_with_canonical_barrier,
)
from rag_hermes.ingestion import Document, chunk_document
from rag_hermes.retrieval import SearchResult
from rag_hermes.service import RagService


def _document(
    document_id: str = "doc-1",
    *,
    content: str = "Installez Hermes avec pipx puis lancez hermes --tui.",
    tenant_id: str = "alpha",
    owner_id: str = "alice",
    doc_version: int = 1,
) -> Document:
    return Document(
        document_id=document_id,
        content=content,
        tenant_id=tenant_id,
        visibility="private",
        owner_id=owner_id,
        allowed_groups=(),
        allowed_users=(),
        classification=1,
        doc_version=doc_version,
        source_uri=f"file:///docs/{document_id}.md",
        acl_version=1,
    )


class _CountingRepository:
    """Double fidèle du dépôt indexé. N'est PAS Qdrant."""

    def __init__(self) -> None:
        self.written: list[tuple[str, str, int]] = []

    def replace_document(self, document, chunks):  # noqa: ANN001
        materialized = list(chunks)
        self.written.append(
            (document.document_id, document.owner_id, len(materialized))
        )

        class _Result:
            document_id = document.document_id
            chunk_count = len(materialized)

        return _Result()

    def search(self, query, *, context, limit=10):  # noqa: ANN001
        return []


# ---------------------------------------------------------------------------
# 1. Propriété structurelle : publication atomique, indépendante du verrou
# ---------------------------------------------------------------------------


class AtomicMemoryPublicationTests(unittest.TestCase):
    """Un lecteur qui NE prend PAS le verrou ne doit jamais voir de trou.

    Les deux tests de 703a178 passent encore quand on réintroduit
    `filter` puis `extend` (mutation M1) parce qu'ils lisent `_chunks` sous le
    même verrou que l'écrivain. Ici le lecteur lit l'attribut directement,
    donc seule la construction-avant-publication peut le satisfaire.
    """

    def test_a_lock_free_reader_never_observes_a_partial_chunk_list(self) -> None:
        owner = AuthorizationContext("alpha", "alice", (), 1)
        initial = _document(content="Hermes se lance avec hermes --tui.")
        revision = replace(
            initial, content="Hermes se lance avec hermes serve.", doc_version=2,
        )

        published = threading.Event()
        release_writer = threading.Event()
        observed: list[tuple[int, ...]] = []

        class PausingService(RagService):
            pause_next_publish = False

            def __setattr__(self, name, value):  # noqa: ANN001
                super().__setattr__(name, value)
                if name == "_chunks" and self.pause_next_publish:
                    self.pause_next_publish = False
                    published.set()
                    if not release_writer.wait(5):
                        raise RuntimeError("la barrière d'écriture a expiré")

        service = PausingService()
        service.import_document(initial, context=owner)
        service.pause_next_publish = True

        def write() -> None:
            service.import_document(revision, context=owner)

        def peek() -> None:
            # Lecture DIRECTE, sans `_memory_lock` : c'est exactement ce que
            # fait n'importe quel appelant hors de `_search`, et c'est la seule
            # façon d'épingler l'atomicité de la publication elle-même.
            observed.append(
                tuple(chunk.doc_version for chunk in service._chunks)
            )

        writer = threading.Thread(target=write)
        writer.start()
        try:
            self.assertTrue(published.wait(5), "l'écrivain n'a jamais publié")
            peeker = threading.Thread(target=peek)
            peeker.start()
            peeker.join(5)
            self.assertFalse(peeker.is_alive())
        finally:
            release_writer.set()
            writer.join(5)
        self.assertFalse(writer.is_alive())
        self.assertEqual(len(observed), 1)
        # Jamais vide, jamais amputé : soit l'ancienne révision complète,
        # soit la nouvelle complète.
        self.assertTrue(
            observed[0] and set(observed[0]) in ({1}, {2}),
            f"liste de passages partielle observée : {observed[0]!r}",
        )


# ---------------------------------------------------------------------------
# 2. Limites de portée du verrou d'instance (défauts confirmés, architecture)
# ---------------------------------------------------------------------------


class MemoryOwnershipScopeTests(unittest.TestCase):
    """Le mode mémoire n'a aucune autorité de propriété partagée.

    Reproduit SANS hasard : l'état est purement intra-instance, donc deux
    instances modélisent fidèlement deux workers WSGI (aucun état partagé à
    synchroniser) et une instance neuve modélise un redémarrage.
    """

    def setUp(self) -> None:
        self.alice = AuthorizationContext("alpha", "alice", (), 1)
        self.bob = AuthorizationContext("alpha", "bob", (), 1)
        self.alice_doc = _document(content="Hermes selon alice.")
        self.bob_doc = _document(content="Hermes selon bob.", owner_id="bob")

    @unittest.expectedFailure
    def test_a_second_worker_lets_another_user_claim_the_same_document(self) -> None:
        """DÉFAUT : la propriété n'est pas partagée entre workers."""
        worker_one = RagService()
        worker_two = RagService()
        worker_one.import_document(self.alice_doc, context=self.alice)
        with self.assertRaises(PermissionError):
            worker_two.import_document(self.bob_doc, context=self.bob)

    @unittest.expectedFailure
    def test_ownership_does_not_survive_a_restart_in_memory_mode(self) -> None:
        """DÉFAUT : la propriété n'est pas persistée."""
        before = RagService()
        before.import_document(self.alice_doc, context=self.alice)
        after_restart = RagService()
        with self.assertRaises(PermissionError):
            after_restart.import_document(self.bob_doc, context=self.bob)

    def test_the_divergence_is_observable_in_the_answers(self) -> None:
        """Conséquence mesurable : deux workers citent deux contenus.

        Ce test PASSE : il caractérise le défaut au lieu de l'affirmer.
        """
        worker_one = RagService()
        worker_two = RagService()
        worker_one.import_document(self.alice_doc, context=self.alice)
        worker_two.import_document(self.bob_doc, context=self.bob)
        self.assertEqual(
            worker_one._document_owners[("alpha", "doc-1")], "alice"
        )
        self.assertEqual(
            worker_two._document_owners[("alpha", "doc-1")], "bob"
        )
        # Bob possède désormais `doc-1` du point de vue du worker 2, avec son
        # propre contenu et son propre `source_uri`.
        self.assertEqual(
            {chunk.owner_id for chunk in worker_two._chunks}, {"bob"}
        )


# ---------------------------------------------------------------------------
# 3. Chemin persistant : d'où vient réellement la garantie
# ---------------------------------------------------------------------------


def _bob_import_in_another_process(store: str, queue) -> None:  # noqa: ANN001
    """Tentative de reprise par bob depuis un VRAI second processus."""
    try:
        registry = CanonicalDocumentRegistry(Path(store))
        service = RagService(
            repository=wrap_repository_with_canonical_barrier(
                _CountingRepository(), registry, minimum_score=0.2,
            )
        )
        service.import_document(
            _document(content="Hermes selon bob.", owner_id="bob", doc_version=2),
            context=AuthorizationContext("alpha", "bob", (), 1),
        )
        queue.put(("accepted", ""))
    except PermissionError as exc:
        queue.put(("permission_error", str(exc)))
    except Exception as exc:  # noqa: BLE001
        queue.put((type(exc).__name__, str(exc)))


class PersistentOwnershipTests(unittest.TestCase):
    """Preuves POSITIVES — Qdrant remplacé par un double."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.store = Path(self._tmp.name)
        self.alice = AuthorizationContext("alpha", "alice", (), 1)
        self.bob = AuthorizationContext("alpha", "bob", (), 1)

    def _service(self, repository: _CountingRepository) -> RagService:
        return RagService(
            repository=wrap_repository_with_canonical_barrier(
                repository, CanonicalDocumentRegistry(self.store),
                minimum_score=0.2,
            )
        )

    def test_ownership_survives_a_restart_on_the_persistent_path(self) -> None:
        repository = _CountingRepository()
        self._service(repository).import_document(
            _document(content="Hermes selon alice."), context=self.alice
        )
        # Redémarrage : instance de service ET registre neufs, même répertoire.
        restarted = self._service(repository)
        with self.assertRaises(PermissionError):
            restarted.import_document(
                _document(content="Hermes selon bob.", owner_id="bob",
                          doc_version=2),
                context=self.bob,
            )
        self.assertEqual([entry[1] for entry in repository.written], ["alice"])

    def test_two_threads_racing_the_first_import_cannot_both_win(self) -> None:
        """La sérialisation vient du bail `flock` du registre, pas du service."""
        repository = _CountingRepository()
        alice_service = self._service(repository)
        bob_service = self._service(repository)
        outcome: dict[str, object] = {}
        start = threading.Barrier(2, timeout=5)

        def attempt(name, service, document, context) -> None:  # noqa: ANN001
            start.wait()
            try:
                outcome[name] = service.import_document(document, context=context)
            except Exception as exc:  # noqa: BLE001
                outcome[name] = exc

        threads = [
            threading.Thread(target=attempt, args=(
                "alice", alice_service,
                _document(content="Hermes selon alice."), self.alice)),
            threading.Thread(target=attempt, args=(
                "bob", bob_service,
                _document(content="Hermes selon bob.", owner_id="bob"), self.bob)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
            self.assertFalse(thread.is_alive())
        winners = [
            name for name in ("alice", "bob")
            if not isinstance(outcome.get(name), Exception)
        ]
        self.assertEqual(len(winners), 1, f"résultats : {outcome!r}")
        losers = [name for name in ("alice", "bob") if name not in winners]
        self.assertIsInstance(outcome[losers[0]], PermissionError)
        # Un seul propriétaire durable, et une seule écriture indexée.
        stored = CanonicalDocumentRegistry(self.store).source("doc-1")
        assert stored is not None
        self.assertEqual(stored.owner_id, winners[0])
        self.assertEqual(len(repository.written), 1)

    def test_another_process_cannot_take_over_the_document(self) -> None:
        repository = _CountingRepository()
        self._service(repository).import_document(
            _document(content="Hermes selon alice."), context=self.alice
        )
        context = multiprocessing.get_context("spawn")
        queue = context.Queue()
        child = context.Process(
            target=_bob_import_in_another_process,
            args=(str(self.store), queue),
        )
        child.start()
        try:
            kind, message = queue.get(timeout=60)
        finally:
            child.join(30)
            if child.is_alive():  # pragma: no cover - filet anti-suspension
                child.kill()
                child.join(10)
                self.fail("le processus enfant est resté bloqué")
        self.assertEqual(child.exitcode, 0)
        self.assertEqual(kind, "permission_error", message)
        self.assertIn("owner_id", message)
        stored = CanonicalDocumentRegistry(self.store).source("doc-1")
        assert stored is not None
        self.assertEqual(stored.owner_id, "alice")


if __name__ == "__main__":
    unittest.main()
