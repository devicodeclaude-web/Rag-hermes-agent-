"""Tranche B : prévalidation, conservation et identités non globales."""
from dataclasses import replace
import unittest

from rag_hermes.acl import AuthorizationContext
from rag_hermes.ingestion import Document, chunk_document
from rag_hermes.qdrant_store import stable_point_id
from rag_hermes.service import ImportEvidenceError, RagService


class MemorySecurityBTests(unittest.TestCase):
    def setUp(self):
        self.alice = AuthorizationContext("tenant", "alice", (), 0)
        self.document = Document(
            document_id="same", content="Hermes version precedente stable",
            tenant_id="tenant", visibility="private", owner_id="alice",
            allowed_groups=(), allowed_users=(), classification=0,
            doc_version=1, source_uri="file:///alice",
        )

    def test_inactive_document_refused_before_chunker_or_memory_mutation(self):
        calls = []

        def chunker(document):
            calls.append(document)
            return chunk_document(document)

        service = RagService(chunker=chunker)
        service.import_document(self.document, context=self.alice)
        before_chunks = service._chunks
        before_owners = dict(service._document_owners)
        with self.assertRaisesRegex(ValueError, "active"):
            service.import_document(
                replace(self.document, state="inactive", doc_version=2), context=self.alice,
            )
        self.assertEqual(len(calls), 1)
        self.assertIs(service._chunks, before_chunks)
        self.assertEqual(service._document_owners, before_owners)

    def test_inactive_document_refused_before_repository_or_chunker(self):
        calls = []

        class Repository:
            def replace_document(self, document, chunks):
                calls.append("replace")
                raise AssertionError("must not write")

        service = RagService(repository=Repository(), chunker=lambda doc: calls.append("chunk") or chunk_document(doc))
        with self.assertRaisesRegex(ValueError, "active"):
            service.import_document(replace(self.document, state="inactive"), context=self.alice)
        self.assertEqual(calls, [])
        self.assertEqual(service._document_owners, {})

    def test_failed_replacement_preserves_same_previous_snapshot_for_every_fault(self):
        failures = (
            lambda doc: (_ for _ in ()).throw(RuntimeError("chunker crashed")),
            lambda doc: (_ for _ in ()).throw(ValueError("chunker crashed")),
            lambda doc: [],
            lambda doc: [replace(chunk_document(doc)[0], source_uri="file:///forged")],
            lambda doc: [replace(chunk_document(doc)[0], end_offset=10_000)],
            lambda doc: [replace(chunk_document(doc)[0], allowed_users=("intruder",))],
        )
        for chunker in failures:
            with self.subTest(chunker=failures.index(chunker)):
                service = RagService()
                service.import_document(self.document, context=self.alice)
                prior = service._chunks
                service._chunker = chunker
                with self.assertRaises((ValueError, RuntimeError, ImportEvidenceError)):
                    service.import_document(replace(self.document, doc_version=2), context=self.alice)
                self.assertIs(service._chunks, prior)
                self.assertEqual(service._document_owners, {("tenant", "same"): "alice"})
                self.assertEqual({chunk.doc_version for chunk in service._chunks}, {1})

    def test_duplicate_chunk_ids_across_documents_remain_distinct_in_citations_and_points(self):
        def chunker(document):
            return [replace(chunk_document(document)[0], chunk_id="identique")]

        service = RagService(chunker=chunker, top_k=2,
                             generator=lambda question, evidence: "Preuves [S1] [S2].")
        first = self.document
        second = replace(self.document, document_id="other", content="Hermes autre version stable")
        service.import_document(first, context=self.alice)
        service.import_document(second, context=self.alice)
        trace = service.answer_with_trace("Hermes version stable", context=self.alice)
        self.assertEqual(len(trace.response.citations), 2)
        self.assertEqual({c.chunk_id for c in trace.response.citations}, {"identique"})
        for citation, chunk in zip(trace.response.citations, trace.cited_chunks):
            self.assertEqual(
                (citation.document_id, citation.chunk_id, citation.source_uri, citation.quote),
                (chunk.document_id, chunk.chunk_id, chunk.source_uri, chunk.text),
            )
        self.assertEqual({c.document_id for c in trace.response.citations}, {"same", "other"})
        point_ids = [stable_point_id(tenant_id=c.tenant_id, document_id=c.document_id,
                                     chunk_id=c.chunk_id, source_sha=c.source_sha,
                                     doc_version=c.doc_version) for c in trace.cited_chunks]
        self.assertEqual(len(set(point_ids)), 2)
        self.assertNotEqual(point_ids[0], stable_point_id(
            tenant_id="another-tenant", document_id=trace.cited_chunks[0].document_id,
            chunk_id="identique", source_sha=trace.cited_chunks[0].source_sha,
            doc_version=trace.cited_chunks[0].doc_version,
        ))


if __name__ == "__main__":
    unittest.main()
