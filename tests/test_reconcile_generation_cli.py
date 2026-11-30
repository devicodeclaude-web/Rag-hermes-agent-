"""CLI entrypoint for the read-only post-reingestion reconciliation audit.

Runs the already-tested reconciliation library against a freshly reingested
generation and prints a safe operator report. It writes nothing, decides
nothing and performs NO cutover (no alias, collection swap or activation):
the cutover stays a manual operator decision. Exit codes: 0 concordant,
3 divergences enumerated for repair, 2 error/ambiguous (no leak).
"""
import io
import json
import os
import tempfile
import unittest
import uuid
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from rag_hermes.qdrant_store import chunk_to_point
from scripts.reconcile_generation import main
from tests import test_canonical_intent_writer as intent_writer_tests


def _points_for(chunker, documents):
    points = []
    for document in documents:
        for chunk in chunker(document):
            points.append(chunk_to_point(chunk, [1.0]))
    return points


class FakeAuditClient:
    base_url = "http://127.0.0.1:6333"

    def __init__(self, points):
        self._points = list(points)

    def scroll_page(self, collection, *, limit=100, offset=None):
        start = 0 if offset is None else int(offset)
        page = self._points[start:start + limit]
        nxt = start + limit
        cursor = str(nxt) if nxt < len(self._points) else None
        return page, cursor


class ReconcileCliTests(unittest.TestCase):
    def setUp(self):
        intent_writer_tests.IntentWriterTests.setUp(self)
        # The canonical copy is the live registry store with two active docs.
        from rag_hermes.ingestion import Document
        self.doc2 = Document("doc2", "five six seven eight", "alpha", "private",
                             "alice", (), (), 1, 1, "file:///doc2", 1)
        self.registry.register(self.doc)
        self.registry.register(self.doc2)
        import hashlib
        self.anchor_sha = hashlib.sha256(self.registry.anchor_path.read_bytes()).hexdigest()
        self.all_points = _points_for(self.chunker, [self.doc, self.doc2])

    def build_context(self, points):
        chunker = self.chunker

        def builder(**kwargs):
            self.builder_kwargs = kwargs
            return FakeAuditClient(points), chunker
        return builder

    def run_main(self, points, extra_env=None, argv_extra=None):
        env = {"RAG_CANONICAL_ANCHOR_SHA256": self.anchor_sha,
               "RAG_QDRANT_AUDIT_API_KEY": "fixture-audit"}
        if extra_env is not None:
            env = {**env, **extra_env}
        argv = ["--url", "http://127.0.0.1:6333", "--collection", "gen_v2",
                "--store-dir", str(self.root)]
        if argv_extra:
            argv += argv_extra
        out = io.StringIO()
        with patch.dict(os.environ, env, clear=False), redirect_stdout(out):
            code = main(argv, build_context=self.build_context(points))
        return code, out.getvalue()

    def test_concordant_index_exits_zero(self):
        code, output = self.run_main(self.all_points)
        self.assertEqual(code, 0)
        self.assertIn("\"concordant\": true", output)

    def test_missing_point_exits_three_and_enumerates(self):
        code, output = self.run_main(self.all_points[1:])  # drop one point
        self.assertEqual(code, 3)
        self.assertIn("\"concordant\": false", output)
        self.assertIn("manquants", output)

    def test_unexpected_point_exits_three(self):
        stranger = {**self.all_points[0], "id": "00000000-0000-4000-8000-000000000000"}
        code, output = self.run_main(self.all_points + [stranger])
        self.assertEqual(code, 3)
        self.assertIn("\"concordant\": false", output)

    def test_report_is_log_safe(self):
        code, output = self.run_main(self.all_points[1:])
        self.assertNotIn("five six seven eight", output)
        self.assertNotIn("file:///doc2", output)
        self.assertNotIn("fixture-audit", output)

    def test_audit_key_from_env_not_argv(self):
        self.run_main(self.all_points)
        self.assertEqual(self.builder_kwargs["audit_api_key"], "fixture-audit")
        self.assertEqual(self.builder_kwargs["url"], "http://127.0.0.1:6333")

    def test_missing_anchor_env_exits_two_without_scanning(self):
        code, output = self.run_main(self.all_points,
                                     extra_env={"RAG_CANONICAL_ANCHOR_SHA256": ""})
        self.assertEqual(code, 2)

    def test_wrong_anchor_digest_exits_two(self):
        code, output = self.run_main(self.all_points,
                                     extra_env={"RAG_CANONICAL_ANCHOR_SHA256": "a" * 64})
        self.assertEqual(code, 2)

    def test_divergent_payload_reports_field_name_not_value(self):
        # Same point id, perturbed payload field -> a DIVERGENT point. The
        # report must name the field ("section") but never print its value.
        sentinel = "DIVERGENT-SENTINEL-VALUE"
        perturbed = {**self.all_points[0],
                     "payload": {**self.all_points[0]["payload"], "section": sentinel}}
        code, output = self.run_main([perturbed, *self.all_points[1:]])
        self.assertEqual(code, 3)
        self.assertIn("divergents", output)
        self.assertIn("section", output)
        self.assertNotIn(sentinel, output)

    def test_clean_plan_but_audit_refuses_is_ambiguous_exit_two(self):
        # The plan reads a clean index; the audit then reads a surplus point.
        # The two reads disagree -> ambiguous, must be exit 2, not a divergence
        # (exit 3) with an all-zero stale plan.
        class RacingAuditClient:
            base_url = "http://127.0.0.1:6333"

            def __init__(self, first, second):
                self._first, self._second, self._scans = list(first), list(second), 0

            def scroll_page(self, collection, *, limit=100, offset=None):
                if offset is None:
                    self._scans += 1
                points = self._first if self._scans == 1 else self._second
                start = 0 if offset is None else int(offset)
                page = points[start:start + limit]
                nxt = start + limit
                return page, (str(nxt) if nxt < len(points) else None)

        stranger = {**self.all_points[0], "id": "00000000-0000-4000-8000-000000000000"}
        chunker = self.chunker

        def builder(**kwargs):
            return RacingAuditClient(self.all_points, self.all_points + [stranger]), chunker

        env = {"RAG_CANONICAL_ANCHOR_SHA256": self.anchor_sha,
               "RAG_QDRANT_AUDIT_API_KEY": ""}
        argv = ["--url", "http://127.0.0.1:6333", "--collection", "gen_v2",
                "--store-dir", str(self.root)]
        out = io.StringIO()
        with patch.dict(os.environ, env, clear=False), redirect_stdout(out):
            code = main(argv, build_context=builder)
        self.assertEqual(code, 2)
        self.assertNotIn("\"concordant\"", out.getvalue())


@unittest.skipUnless(os.environ.get("QDRANT_INTEGRATION_URL"),
                     "Qdrant integration URL absent")
class ReconcileCliIntegrationTests(unittest.TestCase):
    def setUp(self):
        intent_writer_tests.IntentWriterTests.setUp(self)
        import hashlib
        from rag_hermes.ingestion import Document
        from rag_hermes.original_ingestion import OriginalIngestionCoordinator
        from rag_hermes.qdrant_provision import provision_new_generation_collection
        from rag_hermes.qdrant_repository import QdrantChunkRepository
        from rag_hermes.qdrant_rest import QdrantRestClient
        from rag_hermes.reingest_migration import migrate_documents

        self.url = os.environ["QDRANT_INTEGRATION_URL"]
        self.client = QdrantRestClient(self.url, timeout=120)
        self.collection = "issue71_recon_" + uuid.uuid4().hex
        spec = json.loads(
            (Path(__file__).resolve().parents[1] / "qdrant/payload-indexes.json").read_text())
        candidate = provision_new_generation_collection(
            self.client, collection=self.collection, vector_size=1, specification=spec)
        self.addCleanup(self._drop)
        receipt_bytes = candidate.receipt_bytes
        approved = candidate.receipt_sha256
        generation = {"qdrant_origin": json.loads(receipt_bytes)["qdrant_origin"],
                      "collection": self.collection,
                      "generation_uuid": json.loads(receipt_bytes)["generation_uuid"],
                      "operator_receipt_sha256": approved}
        repository = QdrantChunkRepository(
            self.client, collection=self.collection, embed=lambda _: [1.0],
            lock_dir=self.root, lock_timeout=5.0)
        doc2 = Document("doc2", "five six seven eight", "alpha", "private",
                        "alice", (), (), 1, 1, "file:///doc2", 1)
        coordinator = OriginalIngestionCoordinator(self.registry, repository, chunker=self.chunker)
        migrate_documents(coordinator, [self.doc, doc2], generation=generation,
                          receipt_bytes=receipt_bytes, approved_sha256=approved)
        self.anchor_sha = hashlib.sha256(self.registry.anchor_path.read_bytes()).hexdigest()

    def _drop(self):
        if self.client.collection_exists(self.collection):
            self.client.delete_collection(self.collection)

    def test_reconciles_reingested_generation_as_concordant(self):
        from rag_hermes.qdrant_rest import QdrantAuditClient
        chunker = self.chunker

        def builder(**kwargs):
            return QdrantAuditClient(kwargs["url"], timeout=120), chunker

        argv = ["--url", self.url, "--collection", self.collection,
                "--store-dir", str(self.root)]
        env = {"RAG_CANONICAL_ANCHOR_SHA256": self.anchor_sha,
               "RAG_QDRANT_AUDIT_API_KEY": ""}
        out = io.StringIO()
        with patch.dict(os.environ, env, clear=False), redirect_stdout(out):
            code = main(argv, build_context=builder)
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn("\"concordant\": true", out.getvalue())


if __name__ == "__main__":
    unittest.main()
