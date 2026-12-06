"""CPU-only G1 indexer contract: no network, CUDA or receipt."""
from dataclasses import asdict, replace
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from rag_hermes.ingestion import Document, chunk_document
from rag_hermes.qdrant_store import chunk_to_point
from scripts import index_g1_runpod as indexer


def doc(name):
    return Document(document_id=name, content=f"Passage {name}", tenant_id="public",
                    visibility="public", owner_id="system", allowed_groups=(),
                    allowed_users=(), classification=0, doc_version=1,
                    source_uri=f"file:///{name}")


class FakeClient:
    def __init__(self, existing=False):
        self.existing = existing
        self.events = []
        self.points = []
        self.fail_on = None

    def collection_exists(self, name):
        self.events.append("exists")
        return self.existing

    def list_collections(self):
        self.events.append("list")
        return ("g1",) if self.existing else ()

    def scroll_page(self, name, *, limit, offset):
        self.events.append("audit")
        return self.points, None


class IndexG1Tests(unittest.TestCase):
    def setUp(self):
        self.client = FakeClient()
        self.documents = [doc("a"), doc("b")]
        self.spec = {"payload_indexes": []}

    def _run(self):
        client = self.client
        events = client.events
        self.embed_calls = []
        def embed(text):
            self.embed_calls.append(text)
            return [1.0], {"1": 0.5}
        suite = self

        def provision(c, **kwargs):
            events.append("provision")
            self.assertTrue(kwargs["sparse"])
            self.assertTrue(kwargs["_require_index_completion"])

        class Repository:
            def __init__(self, c, **kwargs):
                events.append("repository")
                suite.assertIsNot(kwargs["embed_hybrid"], embed)
                self.embed = kwargs["embed_hybrid"]
            def replace_document(self, document, chunks):
                events.append("ingest:" + document.document_id)
                if client.fail_on == document.document_id:
                    raise RuntimeError("write failed")
                for chunk in chunks:
                    suite.assertEqual(self.embed(chunk.text), ([1.0], {"1": 0.5}))
                    client.points.append(chunk_to_point(chunk, [1.0]))
                return SimpleNamespace(document_id=document.document_id, chunk_count=len(chunks))

        with patch.object(indexer, "provision_collection", side_effect=provision), \
             patch.object(indexer, "QdrantChunkRepository", Repository):
            return indexer.index_documents(client=client, audit_client=client,
                collection="g1", documents=self.documents, chunker=chunk_document,
                embed_hybrid=embed, vector_size=1, specification=self.spec)

    def test_complete_pipeline_returns_canonical_sha_after_audit(self):
        report = self._run()
        self.assertEqual(report.point_count, 2)
        self.assertRegex(report.payload_sha256, r"^[0-9a-f]{64}$")
        self.assertEqual(self.client.events,
                         ["list", "exists", "provision", "repository", "ingest:a", "ingest:b", "audit"])
        self.assertEqual(self.embed_calls, ["Passage a", "Passage b"])

    def test_existing_collection_refused_before_any_mutation(self):
        self.client.existing = True
        with self.assertRaisesRegex(ValueError, "existing"):
            self._run()
        self.assertEqual(self.client.events, ["list"])

    def test_duplicate_document_refused_before_mutation(self):
        self.documents.append(doc("a"))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self._run()
        self.assertNotIn("provision", self.client.events)

    def test_empty_chunk_refused_before_mutation(self):
        with patch.object(indexer, "provision_collection") as provision:
            with self.assertRaisesRegex(ValueError, "empty"):
                indexer.index_documents(client=self.client, audit_client=self.client,
                    collection="g1", documents=self.documents, chunker=lambda d: [],
                    embed_hybrid=lambda text: ([1.0], {}), vector_size=1,
                    specification=self.spec)
            provision.assert_not_called()

    def test_mismatched_chunk_refused_before_collection_creation(self):
        def mismatched(document):
            chunks = chunk_document(document)
            if document.document_id == "b":
                return [replace(chunks[0], owner_id="other")]
            return chunks

        with patch.object(indexer, "provision_collection") as provision:
            with self.assertRaisesRegex(ValueError, "chunk conflicts"):
                indexer.index_documents(client=self.client, audit_client=self.client,
                    collection="g1", documents=self.documents, chunker=mismatched,
                    embed_hybrid=lambda text: ([1.0], {}), vector_size=1,
                    specification=self.spec)
            provision.assert_not_called()
        self.assertNotIn("list", self.client.events)

    def test_empty_sparse_chunk_is_indexed_dense_only(self):
        events = self.client.events
        points = self.client.points
        def embed(text):
            return [1.0], {} if text == "Passage b" else {"1": 0.5}

        def provision(c, **kwargs):
            events.append("provision")

        class Repository:
            def __init__(self, c, **kwargs):
                events.append("repository")
                self.embed = kwargs["embed_hybrid"]
            def replace_document(self, document, chunks):
                events.append("ingest:" + document.document_id)
                for chunk in chunks:
                    self.embed(chunk.text)
                    points.append(chunk_to_point(chunk, [1.0]))
                return SimpleNamespace(document_id=document.document_id, chunk_count=len(chunks))

        with patch.object(indexer, "provision_collection", side_effect=provision), \
             patch.object(indexer, "QdrantChunkRepository", Repository):
            report = indexer.index_documents(client=self.client, audit_client=self.client,
                collection="g1", documents=self.documents, chunker=chunk_document,
                embed_hybrid=embed, vector_size=1, specification=self.spec)
        # An empty sparse mapping is NOT a failure: the collection is created and
        # both documents are ingested (the empty-sparse chunk is dense-only).
        self.assertEqual(report.point_count, 2)
        self.assertIn("provision", events)
        self.assertEqual([x for x in events if x.startswith("ingest:")], ["ingest:a", "ingest:b"])

    def test_none_sparse_still_fails_before_any_mutation(self):
        with patch.object(indexer, "provision_collection") as provision:
            with self.assertRaisesRegex(ValueError, "sparse weights"):
                indexer.index_documents(client=self.client, audit_client=self.client,
                    collection="g1", documents=self.documents, chunker=chunk_document,
                    embed_hybrid=lambda text: ([1.0], None), vector_size=1,
                    specification=self.spec)
            provision.assert_not_called()
        self.assertNotIn("audit", self.client.events)

    def test_partial_failure_does_not_rollback_or_print_sha(self):
        self.client.fail_on = "b"
        with self.assertRaisesRegex(RuntimeError, "manual"):
            self._run()
        self.assertEqual([x for x in self.client.events if x.startswith("ingest:")],
                         ["ingest:a", "ingest:b"])
        self.assertNotIn("audit", self.client.events)
        self.assertEqual(len(self.client.points), 1)

    def test_audit_mismatch_never_returns_digest(self):
        with patch.object(indexer, "provision_collection"), \
             patch.object(indexer, "QdrantChunkRepository") as repository:
            repository.return_value.replace_document.side_effect = lambda d, chunks: SimpleNamespace(
                document_id=d.document_id, chunk_count=len(chunks))
            with self.assertRaisesRegex(RuntimeError, "manual"):
                indexer.index_documents(client=self.client, audit_client=self.client,
                    collection="g1", documents=self.documents, chunker=chunk_document,
                    embed_hybrid=lambda text: ([1.0], {"1": 0.5}), vector_size=1,
                    specification=self.spec)

    def test_python_runtime_rejects_non_312(self):
        with self.assertRaisesRegex(ValueError, "Python 3.12"):
            indexer.require_python_312((3, 13))
        indexer.require_python_312((3, 12))

    def test_second_provision_check_rejects_race_before_create_or_index(self):
        from rag_hermes.qdrant_provision import QdrantProvisionError, provision_collection
        client = FakeClient(existing=True)
        with patch("rag_hermes.qdrant_provision._validated_indexes", return_value=[]):
            with self.assertRaisesRegex(QdrantProvisionError, "existing"):
                provision_collection(client, collection="g1", vector_size=1,
                                     specification={}, sparse=True, _require_absent=True)
        self.assertEqual(client.events, ["exists"])

    def test_real_human154_preflight_reads_all_tracked_inputs(self):
        root = Path(__file__).resolve().parents[1]
        manifest_path = root / "manifests/gpu/g1-human-154.json"
        revision = "a" * 40
        with patch.object(indexer, "read_clean_repository_revision", return_value=revision):
            manifest, documents, spec = indexer.preflight(
                root, manifest_path, hashlib.sha256(manifest_path.read_bytes()).hexdigest(), revision)
        self.assertEqual(len(documents), 461)
        self.assertEqual(manifest["qdrant"]["collection"], "hermes_g1_rag_human_154_v2")
        self.assertEqual(len(spec["payload_indexes"]), 11)

    def test_components_expose_index_only_mode(self):
        import inspect
        from scripts.run_g1_campaign import _build_components
        self.assertIn("index_only", inspect.signature(_build_components).parameters)

    def test_preflight_requires_clean_matching_clone_and_attested_inputs(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = {"hybrid": {}, "corpus": {"questions": "questions.jsonl", "documents": ["docs.jsonl"]},
                        "qdrant": {"url": "http://127.0.0.1:6333", "collection": "g1", "version": "1.19.0"},
                        "embedding": {"dense_dimension": 1024}, "protocol": {"evaluation_protocol": "protocol.md"}}
            (root / "manifest.json").write_text(json.dumps(manifest))
            (root / "questions.jsonl").write_text("{}\n")
            (root / "docs.jsonl").write_text(json.dumps(asdict(doc("a"))) + "\n")
            (root / "protocol.md").write_text("draft")
            (root / "spec.json").write_text('{"payload_indexes": []}')
            sha = hashlib.sha256((root / "manifest.json").read_bytes()).hexdigest()
            with patch.object(indexer, "read_clean_repository_revision", return_value="a" * 40), \
                 patch.object(indexer, "_check_effective_profile", return_value=None), \
                 patch.object(indexer, "_check_human_154_cases", return_value=None), \
                 patch.object(indexer, "_evaluation_manifest", return_value={}):
                with self.assertRaisesRegex(ValueError, "RAG_CODE_REVISION"):
                    indexer.preflight(root, root / "manifest.json", sha, "b" * 40)
                with self.assertRaisesRegex(ValueError, "461"):
                    indexer.preflight(root, root / "manifest.json", sha, "a" * 40)
