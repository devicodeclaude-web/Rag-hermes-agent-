"""Read-only G1 sparse-embedding diagnosis, CPU tests."""
import contextlib
import io
import json
import unittest
from unittest.mock import patch
from rag_hermes.ingestion import Document, chunk_document
from scripts import diagnose_g1_sparse as diagnosis
from scripts.diagnose_g1_sparse import first_empty_sparse


class SparseDiagnosisTests(unittest.TestCase):
    def setUp(self):
        docs = [Document(document_id=name, content=f"Passage {name}", tenant_id="public",
                         visibility="public", owner_id="system", allowed_groups=(),
                         allowed_users=(), classification=0, doc_version=1,
                         source_uri=f"file:///{name}") for name in ("a", "b")]
        self.chunks = [chunk_document(d)[0] for d in docs]

    def test_returns_first_empty_chunk_without_writing(self):
        seen = []
        def embed(text):
            seen.append(text)
            return [1.0], {} if text == "Passage b" else {"1": 0.5}
        result = first_empty_sparse(self.chunks, embed)
        self.assertEqual(result, (1, self.chunks[1]))
        self.assertEqual(seen, ["Passage a", "Passage b"])

    def test_returns_none_when_all_sparse_vectors_are_nonempty(self):
        self.assertIsNone(first_empty_sparse(self.chunks, lambda text: ([1.0], {"1": 0.5})))

    def test_does_not_encode_after_first_failure(self):
        seen = []
        def embed(text):
            seen.append(text)
            return [1.0], {}
        self.assertEqual(first_empty_sparse(self.chunks, embed), (0, self.chunks[0]))
        self.assertEqual(seen, ["Passage a"])
    def test_repeated_probe_catches_transient_sparse_failure(self):
        calls = []
        def embed(text):
            calls.append(text)
            return [1.0], {} if len(calls) == 4 else {"1": 0.5}
        failure = diagnosis.repeat_sparse_probe(self.chunks, embed, repetitions=3, limit=2)
        self.assertEqual(failure, (2, 1, self.chunks[1], "sparse weights must be a nonempty mapping"))
        self.assertEqual(len(calls), 4)

    def test_repeated_probe_checks_serializer_contract(self):
        def embed(text):
            return [1.0], {"not-a-token-id": 0.5}
        failure = diagnosis.repeat_sparse_probe(self.chunks, embed, repetitions=2, limit=2)
        self.assertEqual(failure, (1, 0, self.chunks[0],
                                   "sparse token id must be a canonical uint32 decimal string"))

    def test_document_filter_isolates_original_second_document_without_chunking_others(self):
        docs = [Document(document_id=name, content=f"Passage {name}", tenant_id="public",
                         visibility="public", owner_id="system", allowed_groups=(),
                         allowed_users=(), classification=0, doc_version=1,
                         source_uri=f"file:///{name}") for name in ("a", "b")]
        seen = []
        def chunker(doc):
            seen.append(doc.document_id)
            return chunk_document(doc)
        selected = diagnosis.select_probe_chunks(docs, chunker, document_index=1)
        self.assertEqual([x.document_id for x in selected], ["b"])
        self.assertEqual(seen, ["b"])

    def test_document_filter_rejects_out_of_range_index(self):
        with self.assertRaisesRegex(ValueError, "document index"):
            diagnosis.select_probe_chunks([], chunk_document, document_index=1)

    def test_command_targets_second_document_in_replay_without_qdrant(self):
        docs = [Document(document_id=name, content=f"Passage {name}", tenant_id="public",
                         visibility="public", owner_id="system", allowed_groups=(),
                         allowed_users=(), classification=0, doc_version=1,
                         source_uri=f"file:///{name}") for name in ("a", "b")]
        output = io.StringIO()
        encoded = []
        def embed(text):
            encoded.append(text)
            return [1.0], {"1": 0.5}
        with patch.dict("os.environ", {"RAG_G1_MANIFEST_SHA256": "sha", "RAG_CODE_REVISION": "rev"}), \
             patch.object(diagnosis, "preflight", return_value=({}, docs, {})), \
             patch.object(diagnosis, "_build_components", return_value={
                 "chunker": chunk_document, "embed_hybrid": embed,
             }), contextlib.redirect_stdout(output):
            diagnosis.main(["--document-index", "1", "--repeat", "3", "--limit", "1000"])
        self.assertEqual(encoded, ["Passage b"] * 3)
        self.assertEqual(json.loads(output.getvalue())["sample_size"], 1)

    def test_replay_reports_serializer_reason_without_leaking_chunk_text(self):
        output = io.StringIO()
        doc = Document(document_id="private", content="DO NOT LEAK TEXT", tenant_id="public",
                       visibility="public", owner_id="system", allowed_groups=(),
                       allowed_users=(), classification=0, doc_version=1,
                       source_uri="file:///private")
        with patch.dict("os.environ", {"RAG_G1_MANIFEST_SHA256": "sha", "RAG_CODE_REVISION": "rev"}), \
             patch.object(diagnosis, "preflight", return_value=({}, [doc], {})), \
             patch.object(diagnosis, "_build_components", return_value={
                 "chunker": chunk_document,
                 "embed_hybrid": lambda _: ([1.0], {"not-a-token-id": 0.5}),
             }), contextlib.redirect_stdout(output):
            diagnosis.main(["--repeat", "2"])
        report = json.loads(output.getvalue())
        self.assertEqual(report["status"], "sparse_failure_on_replay")
        self.assertEqual(report["failure_reason"], "sparse token id must be a canonical uint32 decimal string")
        self.assertNotIn("DO NOT LEAK TEXT", output.getvalue())

    def test_replay_reports_none_sparse_without_text(self):
        output = io.StringIO()
        with patch.dict("os.environ", {"RAG_G1_MANIFEST_SHA256": "sha", "RAG_CODE_REVISION": "rev"}), \
             patch.object(diagnosis, "preflight", return_value=({}, [Document(
                 document_id="private", content="DO NOT LEAK TEXT", tenant_id="public",
                 visibility="public", owner_id="system", allowed_groups=(),
                 allowed_users=(), classification=0, doc_version=1,
                 source_uri="file:///private")], {})), \
             patch.object(diagnosis, "_build_components", return_value={
                 "chunker": chunk_document, "embed_hybrid": lambda _: ([1.0], None),
             }), contextlib.redirect_stdout(output):
            diagnosis.main(["--repeat", "2"])
        self.assertEqual(json.loads(output.getvalue())["failure_reason"], "sparse_weights_none")
        self.assertNotIn("DO NOT LEAK TEXT", output.getvalue())

    def test_unknown_serializer_error_is_redacted(self):
        def raising_serializer(chunk, vector, *, sparse_weights):
            raise ValueError(f"private passage: {chunk.text}")
        with patch.object(diagnosis, "chunk_to_point", side_effect=raising_serializer):
            failure = diagnosis.repeat_sparse_probe(
                self.chunks, lambda _: ([1.0], {"1": 0.5}), repetitions=2, limit=1)
        self.assertIsNotNone(failure)
        assert failure is not None
        self.assertEqual(failure[3], "unclassified_serializer_value_error")
        self.assertNotIn("Passage a", failure[3])

    def test_command_reports_failure_identity_without_qdrant_or_full_text(self):
        output = io.StringIO()
        doc = Document(document_id="private", content="DO NOT LEAK TEXT", tenant_id="public",
                       visibility="public", owner_id="system", allowed_groups=(),
                       allowed_users=(), classification=0, doc_version=1,
                       source_uri="file:///private")
        with patch.dict("os.environ", {"RAG_G1_MANIFEST_SHA256": "sha", "RAG_CODE_REVISION": "rev"}), \
             patch.object(diagnosis, "preflight", return_value=({}, [doc], {})) as preflight, \
             patch.object(diagnosis, "_build_components", return_value={
                 "chunker": chunk_document, "embed_hybrid": lambda _: ([1.0], {})
             }), contextlib.redirect_stdout(output):
            diagnosis.main([])
        self.assertEqual(preflight.call_args.args[2:], ("sha", "rev"))
        report = json.loads(output.getvalue())
        self.assertEqual(report["status"], "empty_sparse")
        self.assertEqual(report["document_id"], "private")
        self.assertNotIn("DO NOT LEAK TEXT", output.getvalue())


if __name__ == "__main__":
    unittest.main()
