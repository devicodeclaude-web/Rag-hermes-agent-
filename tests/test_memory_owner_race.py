"""Deterministic interleavings at the in-memory RagService import boundary."""

from __future__ import annotations

import threading
import unittest
from dataclasses import replace

from rag_hermes.acl import AuthorizationContext
from rag_hermes.answering import AnswerTrace
from rag_hermes.ingestion import Document, chunk_document
from rag_hermes.service import RagService


class MemoryImportConcurrencyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.alice = AuthorizationContext("tenant", "alice", (), 0)
        self.bob = replace(self.alice, user_id="bob")
        self.document = Document(
            document_id="shared-key", content="hermes passage initial alice",
            tenant_id="tenant", visibility="private", owner_id="alice",
            allowed_groups=(), allowed_users=(), classification=0,
            doc_version=1, source_uri="file:///alice",
        )

    def test_two_owners_cannot_both_claim_the_same_memory_document(self) -> None:
        alice_in_chunker = threading.Event()
        release_alice = threading.Event()
        bob_finished = threading.Event()
        outcome: dict[str, object] = {}

        def chunker(document: Document):
            if document.owner_id == "alice":
                alice_in_chunker.set()
                if not release_alice.wait(3):
                    raise RuntimeError("alice's test gate timed out")
            return chunk_document(document)

        service = RagService(chunker=chunker)
        competing = replace(
            self.document, owner_id="bob", content="hermes passage concurrent bob",
            source_uri="file:///bob",
        )

        def import_as(name: str, document: Document, context: AuthorizationContext) -> None:
            try:
                outcome[name] = service.import_document(document, context=context)
            except Exception as exc:
                outcome[name] = exc
            finally:
                if name == "bob":
                    bob_finished.set()

        alice_thread = threading.Thread(target=import_as, args=("alice", self.document, self.alice))
        bob_thread = threading.Thread(target=import_as, args=("bob", competing, self.bob))
        alice_thread.start()
        try:
            self.assertTrue(alice_in_chunker.wait(3))
            bob_thread.start()
            # On the vulnerable service Bob completes before Alice publishes.
            # On the fixed service Bob waits on the authorization/commit lock.
            bob_finished.wait(0.5)
        finally:
            release_alice.set()
            alice_thread.join(3)
            if bob_thread.ident is not None:
                bob_thread.join(3)
        self.assertFalse(alice_thread.is_alive())
        self.assertFalse(bob_thread.is_alive())
        self.assertNotIsInstance(outcome.get("alice"), Exception)
        self.assertIsInstance(outcome.get("bob"), PermissionError)
        self.assertEqual(service._document_owners[("tenant", "shared-key")], "alice")
        self.assertEqual({chunk.owner_id for chunk in service._chunks}, {"alice"})

    def test_reader_never_sees_the_empty_gap_during_replacement(self) -> None:
        published = threading.Event()
        release_writer = threading.Event()
        read_done = threading.Event()
        outcome: dict[str, object] = {}

        class PausingService(RagService):
            pause_next_publish = False

            def __setattr__(self, name, value):
                super().__setattr__(name, value)
                if name == "_chunks" and self.pause_next_publish:
                    self.pause_next_publish = False
                    published.set()
                    if not release_writer.wait(3):
                        raise RuntimeError("writer's test gate timed out")

        service = PausingService()
        service.import_document(self.document, context=self.alice)
        replacement = replace(
            self.document, content="hermes passage nouveau alice", doc_version=2,
        )
        service.pause_next_publish = True

        def write() -> None:
            try:
                outcome["write"] = service.import_document(replacement, context=self.alice)
            except Exception as exc:
                outcome["write"] = exc

        def read() -> None:
            try:
                outcome["read"] = service.answer_with_trace("hermes", context=self.alice)
            except Exception as exc:
                outcome["read"] = exc
            finally:
                read_done.set()

        writer = threading.Thread(target=write)
        reader = threading.Thread(target=read)
        writer.start()
        try:
            self.assertTrue(published.wait(3))
            reader.start()
            # Before the fix a reader can finish in the empty gap. A locked
            # reader instead waits for commit; either result must be complete.
            read_done.wait(0.5)
        finally:
            release_writer.set()
            writer.join(3)
            if reader.ident is not None:
                reader.join(3)
        self.assertFalse(writer.is_alive())
        self.assertFalse(reader.is_alive())
        self.assertNotIsInstance(outcome.get("write"), Exception)
        trace = outcome.get("read")
        self.assertIsInstance(trace, AnswerTrace)
        assert isinstance(trace, AnswerTrace)
        self.assertFalse(trace.response.abstained)
        self.assertEqual({chunk.doc_version for chunk in trace.retrieved_chunks}, {2})
        self.assertEqual({chunk.doc_version for chunk in service._chunks}, {2})


if __name__ == "__main__":
    unittest.main()
