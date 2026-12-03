from __future__ import annotations

import json
import hashlib
from dataclasses import asdict, replace
from functools import partial
import multiprocessing
import os
from pathlib import Path
import tempfile
import unittest
import uuid
from unittest.mock import patch

from rag_hermes.acl import AuthorizationContext
from rag_hermes.canonical_registry import CanonicalDocumentRegistry
from rag_hermes.canonical_reconciliation import (
    audit_canonical_copy_index, plan_canonical_index_reconciliation,
    render_divergence_report,
)
from rag_hermes.g1_audited_candidates import (
    run_audited_g1_candidate_window,
    run_bound_audited_g1_campaign,
)
from rag_hermes.index_integrity import AuditedIndexSessionError, audit_qdrant_index, verify_index_snapshot
from rag_hermes.ingestion import Document, chunk_document
import rag_hermes.qdrant_repository as repository_module
from rag_hermes.qdrant_repository import QdrantChunkRepository
from rag_hermes.qdrant_rest import QdrantAuditClient, QdrantRestClient
from rag_hermes.qdrant_store import chunk_to_point
from test_evaluation_runner import (
    DOC_CONTENT, _answerable_case, _documents, _manifest,
)

INDEX_SPEC = Path("qdrant/payload-indexes.json")


def _fixed_vector(_text: str) -> list[float]:
    # Identical vector for every chunk: proves the ACL prefilter, not ranking.
    return [1.0, 0.0, 0.0, 0.0]


def _blocked_replace_worker(url, collection, directory, document, entered, release, results) -> None:
    client = QdrantRestClient(url)
    def embed(text):
        entered.set()
        if not release.wait(15):
            raise TimeoutError("test worker release not received")
        return _fixed_vector(text)

    try:
        repo = QdrantChunkRepository(
            client, collection=collection, embed=embed, lock_dir=directory,
        )
        repo.replace_document(document, chunk_document(document))
        results.put("completed")
    except Exception as exc:
        results.put(type(exc).__name__ + ": " + str(exc))


def _contending_replace_worker(url, collection, directory, document, results) -> None:
    try:
        repo = QdrantChunkRepository(
            QdrantRestClient(url), collection=collection, embed=_fixed_vector,
            lock_dir=directory, lock_timeout=0.2,
        )
        repo.replace_document(document, chunk_document(document))
        results.put("unexpectedly completed")
    except Exception as exc:
        results.put(type(exc).__name__ + ": " + str(exc))


@unittest.skipUnless(
    os.environ.get("QDRANT_INTEGRATION_URL"), "Qdrant integration disabled"
)
class QdrantRepositoryIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = QdrantRestClient(os.environ["QDRANT_INTEGRATION_URL"])
        self.collection = "hermes_repo_" + uuid.uuid4().hex[:12]
        self.client.create_collection(self.collection, vector_size=4)
        specification = json.loads(INDEX_SPEC.read_text())
        for index in specification["payload_indexes"]:
            self.client.create_payload_index(
                self.collection, index["field_name"], index["field_schema"]
            )
        self.repository = QdrantChunkRepository(
            self.client, collection=self.collection, embed=_fixed_vector
        )

    def tearDown(self) -> None:
        self.client.delete_collection(self.collection)

    def _document(self, doc_id: str, tenant: str, owner: str, text: str) -> Document:
        return Document(
            document_id=doc_id,
            content=text,
            tenant_id=tenant,
            visibility="private",
            owner_id=owner,
            allowed_groups=("support",),
            allowed_users=(),
            classification=1,
            doc_version=1,
            source_uri=f"local://{doc_id}",
        )

    def test_apply_document_tombstone_marks_points_on_real_qdrant(self) -> None:
        document = self._document("mask-apply", "alpha", "alice", "alpha beta")
        other = self._document("mask-other", "beta", "bob", "gamma delta")
        chunker = partial(chunk_document, max_tokens=1, overlap_tokens=0)
        points = [chunk_to_point(chunk, _fixed_vector(chunk.text)) for chunk in chunker(document)]
        other_point = chunk_to_point(chunk_document(other)[0], _fixed_vector(other.content))
        self.assertEqual(len(points), 2)
        self.assertEqual(self.client.upsert(
            self.collection, points + [other_point]
        )["result"]["status"], "completed")
        count = self.repository.apply_document_tombstone(document, chunker=chunker)
        self.assertEqual(count, 2)
        observed = self.client.retrieve_points(self.collection, [p["id"] for p in points])
        self.assertEqual(len(observed), 2)
        self.assertTrue(all(point["payload"]["tombstone"] is True for point in observed))
        # Another tenant's point is untouched.
        self.assertIs(self.client.retrieve_points(
            self.collection, [other_point["id"]]
        )[0]["payload"]["tombstone"], False)
        # A second application now fails closed: the points are already masked.
        with self.assertRaises(ValueError):
            self.repository.apply_document_tombstone(document, chunker=chunker)

    def test_half_failure_repair_marks_only_remaining_ids_on_real_qdrant(self) -> None:
        # Index-only primitive: this fixture is NOT an approved historical
        # ingestion or an operator receipt, and cannot authorize production.
        document = self._document("repair-partial", "alpha", "alice", "alpha beta")
        other = self._document("repair-other", "beta", "bob", "other")
        chunker = partial(chunk_document, max_tokens=1, overlap_tokens=0)
        points = [chunk_to_point(c, _fixed_vector(c.text)) for c in chunker(document)]
        other_point = chunk_to_point(chunk_document(other)[0], _fixed_vector(other.content))
        self.assertEqual(len(points), 2)
        expected = {p["id"]: p["payload"] for p in points}
        self.assertEqual(self.client.upsert(
            self.collection, [*points, other_point],
        )["result"]["status"], "completed")
        self.client.mark_points_tombstoned(self.collection, [points[0]["id"]])
        with self.repository._document_write_lease("alpha", document.document_id):
            self.assertEqual(self.repository._repair_masked_points_locked(document, expected), 1)
        observed = self.client.retrieve_points(self.collection, [p["id"] for p in points])
        self.assertEqual(len(observed), 2)
        self.assertTrue(all(p["payload"]["tombstone"] is True for p in observed))
        self.assertIs(self.client.retrieve_points(
            self.collection, [other_point["id"]],
        )[0]["payload"]["tombstone"], False)
        with self.repository._document_write_lease("alpha", document.document_id):
            self.assertEqual(self.repository._repair_masked_points_locked(document, expected), 0)

    def test_tombstone_preflight_accepts_current_document_on_real_qdrant(self) -> None:
        document = self._document("mask-valid", "alpha", "alice", "Passage valide.")
        point = chunk_to_point(chunk_document(document)[0], _fixed_vector(document.content))
        self.assertEqual(self.client.upsert(self.collection, [point])["result"]["status"], "completed")
        self.assertEqual(self.repository.inspect_tombstone_candidates(document), (point["id"],))
        self.assertIs(self.client.retrieve_points(
            self.collection, [point["id"]]
        )[0]["payload"]["tombstone"], False)

    def test_canonical_tombstone_manifest_on_real_qdrant(self) -> None:
        document = self._document("manifest", "alpha", "alice", "alpha beta")
        chunker = partial(chunk_document, max_tokens=1, overlap_tokens=0)
        points = [chunk_to_point(chunk, _fixed_vector(chunk.text))
                  for chunk in chunker(document)]
        self.assertEqual(len(points), 2)
        self.assertEqual(self.client.upsert(self.collection, points)["result"]["status"], "completed")
        self.assertEqual(
            self.repository.inspect_canonical_tombstone_candidates(document, chunker=chunker),
            tuple(sorted(point["id"] for point in points)),
        )
        changed = {**points[0], "payload": {**points[0]["payload"], "section": "fake"}}
        self.assertEqual(self.client.upsert(self.collection, [changed])["result"]["status"], "completed")
        with self.assertRaisesRegex(ValueError, "canonical chunk manifest"):
            self.repository.inspect_canonical_tombstone_candidates(document, chunker=chunker)
        observed = self.client.retrieve_points(self.collection, [point["id"] for point in points])
        self.assertEqual(len(observed), 2)
        self.assertTrue(all(point["payload"]["tombstone"] is False for point in observed))

    def test_tombstone_preflight_rejects_late_foreign_owner_on_real_qdrant(self) -> None:
        document = self._document("mask-preflight", "alpha", "alice", "Passage alice.")
        foreign = replace(document, owner_id="bob", content="Passage bob.")
        points = [chunk_to_point(chunk_document(doc)[0], _fixed_vector(doc.content))
                  for doc in (document, foreign)]
        # Qdrant scroll sorts by point ID: force Alice on page 1, Bob on page 2.
        points[0]["id"] = str(uuid.UUID(int=1))
        points[1]["id"] = str(uuid.UUID(int=2))
        self.assertNotEqual(points[0]["id"], points[1]["id"])
        self.assertEqual(self.client.upsert(self.collection, points)["result"]["status"], "completed")
        with patch.object(repository_module, "_OWNER_SCAN_PAGE_SIZE", 1), patch.object(
            self.client, "scroll_filtered_page", wraps=self.client.scroll_filtered_page
        ) as scroll:
            with self.assertRaises(PermissionError):
                self.repository.inspect_tombstone_candidates(document)
            self.assertEqual(scroll.call_count, 2)
        observed = self.client.retrieve_points(self.collection, [point["id"] for point in points])
        self.assertEqual(len(observed), 2)
        self.assertTrue(all(point["payload"]["tombstone"] is False for point in observed))

    def test_tombstone_payload_is_completed_and_visible_on_real_qdrant(self) -> None:
        document = self._document("mask-test", "alpha", "alice", "Visible passage.")
        chunk = chunk_document(document)[0]
        point = chunk_to_point(chunk, _fixed_vector(chunk.text))
        other = self._document("other-mask-test", "beta", "bob", "Other passage.")
        other_chunk = chunk_document(other)[0]
        other_point = chunk_to_point(other_chunk, _fixed_vector(other_chunk.text))
        self.assertEqual(self.client.upsert(self.collection, [point, other_point])["result"]["status"], "completed")
        self.client.mark_points_tombstoned(self.collection, [point["id"]])
        observed = self.client.retrieve_points(self.collection, [point["id"]])
        self.assertEqual(len(observed), 1)
        self.assertIs(observed[0]["payload"]["tombstone"], True)
        self.assertEqual(observed[0]["payload"]["owner_id"], "alice")
        self.assertEqual(observed[0]["payload"]["text"], chunk.text)
        visible = self.client.scroll(
            self.collection, query_filter={"must": [
                {"key": "tombstone", "match": {"value": False}},
            ]}, limit=10,
        )
        self.assertEqual([item["id"] for item in visible], [other_point["id"]])
        self.assertIs(self.client.retrieve_points(
            self.collection, [other_point["id"]]
        )[0]["payload"]["tombstone"], False)

    def test_hybrid_rrf_queries_real_qdrant_with_acl_prefilter(self) -> None:
        collection = "hermes_hybrid_" + uuid.uuid4().hex[:12]
        self.client.create_collection(collection, vector_size=4, sparse=True)
        try:
            specification = json.loads(INDEX_SPEC.read_text())
            for index in specification["payload_indexes"]:
                self.client.create_payload_index(
                    collection, index["field_name"], index["field_schema"]
                )
            encoded = {
                "dense-first": ([0.9, 0.435889894, 0.0, 0.0], {"8": 1.0}),
                "both": ([0.8, 0.6, 0.0, 0.0], {"7": 1.0}),
                "sparse-second": ([0.0, 1.0, 0.0, 0.0], {"7": 0.4}),
            }

            def embed_hybrid(text):
                if text == "question":
                    return [1.0, 0.0, 0.0, 0.0], {"7": 1.0}
                return encoded[text]

            repo = QdrantChunkRepository(
                self.client, collection=collection,
                embed=lambda text: embed_hybrid(text)[0], embed_hybrid=embed_hybrid,
            )
            for doc_id in encoded:
                doc = self._document(doc_id, "alpha", "alice", doc_id)
                repo.replace_document(doc, chunk_document(doc))
            # An unfiltered top-40 from either lane is saturated by foreign
            # points: postfiltering alone can no longer rescue the three alpha
            # results. This distinguishes a real Qdrant prefilter from a local
            # ACL-only check on the final list.
            foreign_points = [
                chunk_to_point(
                    chunk_document(self._document(
                        f"foreign-{index:02d}", "beta", "bob", f"foreign-{index:02d}"
                    ))[0], [1.0, 0.0, 0.0, 0.0], sparse_weights={"7": 2.0},
                )
                for index in range(40)
            ]
            inserted = self.client.upsert(collection, foreign_points)
            self.assertEqual(inserted["result"]["status"], "completed")
            foreign_in_index = self.client.scroll(collection, query_filter={"must": [
                {"key": "tenant_id", "match": {"value": "beta"}},
            ]}, limit=50)
            self.assertEqual(len(foreign_in_index), 40)
            ranked = repo.hybrid_candidates(
                "question", context=AuthorizationContext("alpha", "alice", ("support",), 1),
                output_limit=4,
            )
            self.assertEqual([candidate.chunk.document_id for candidate in ranked],
                             ["both", "sparse-second", "dense-first"])
            for candidate, expected in zip(
                ranked, (1 / 62 + 1 / 61, 1 / 63 + 1 / 62, 1 / 61)
            ):
                self.assertAlmostEqual(candidate.rrf_score, expected)
        finally:
            self.client.delete_collection(collection)

    def test_g1_candidate_window_real_qdrant_is_audited_before_and_after_query(self) -> None:
        collection = "hermes_window_" + uuid.uuid4().hex[:12]
        self.client.create_collection(collection, vector_size=4, sparse=True)
        try:
            specification = json.loads(INDEX_SPEC.read_text())
            for index in specification["payload_indexes"]:
                self.client.create_payload_index(
                    collection, index["field_name"], index["field_schema"]
                )
            valid = self._document("guide", "alpha", "alice", "Installer Hermes.")
            foreign = tuple(
                self._document(f"foreign-{index:02d}", "beta", "bob", f"Privé beta {index:02d}.")
                for index in range(40)
            )
            documents = (valid, *foreign)
            def hybrid(text):
                if text == valid.content:
                    # Strictement moins pertinent que CHAQUE étranger sur les
                    # deux voies. Sans l'un des préfiltres serveur, le top-40
                    # de cette voie perd le point autorisé.
                    return [0.1, 0.994987437, 0.0, 0.0], {"7": 0.1}
                return [1.0, 0.0, 0.0, 0.0], {"7": 2.0}
            chunks = [chunk for doc in documents for chunk in chunk_document(doc)]
            points = [
                chunk_to_point(chunk, hybrid(chunk.text)[0], sparse_weights=hybrid(chunk.text)[1])
                for chunk in chunks
            ]
            inserted = self.client.upsert(collection, points)
            self.assertEqual(inserted["result"]["status"], "completed")
            self.assertEqual(len(self.client.scroll(collection, query_filter={"must": [
                {"key": "tenant_id", "match": {"value": "beta"}},
            ]}, limit=50)), 40)
            manifest_sha = verify_index_snapshot(chunks, points).payload_sha256
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "source.jsonl"
                path.write_text("".join(
                    json.dumps(asdict(doc)) + "\n" for doc in documents
                ), encoding="utf-8")
                source_sha = hashlib.sha256(path.read_bytes()).hexdigest()
                class Tokenizer:
                    def __call__(self, query, passage, **kwargs):
                        return {"input_ids": [1, 2]}
                class Reranker:
                    pairs = None
                    def compute_score(self, pairs, **kwargs):
                        self.pairs = pairs
                        return [0.8 for _ in pairs]
                model = Reranker()
                window = run_audited_g1_candidate_window(
                    base_url=os.environ["QDRANT_INTEGRATION_URL"],
                    collection=collection, source_path=path,
                    expected_source_sha256=source_sha,
                    expected_manifest_sha256=manifest_sha,
                    chunker=chunk_document, embed_hybrid=hybrid,
                    reranker=model, tokenizer=Tokenizer(),
                    question="Installer Hermes", context=AuthorizationContext(
                        "alpha", "alice", (), 1
                    ),
                )
                # Le deuxième scroll est réellement rejoué : simuler une
                # divergence de payload dans SA réponse doit bloquer la sortie.
                original_scroll = QdrantAuditClient.scroll_page
                scroll_calls = []
                def changed_at_close(client, name, *, limit, offset=None):
                    page, cursor = original_scroll(client, name, limit=limit, offset=offset)
                    scroll_calls.append(1)
                    if len(scroll_calls) == 2:
                        page = [{**point, "payload": {
                            **point["payload"], "owner_id": "intrus",
                        }} for point in page]
                    return page, cursor
                with patch.object(QdrantAuditClient, "scroll_page", new=changed_at_close):
                    with self.assertRaisesRegex(AuditedIndexSessionError, "closing audit failed"):
                        run_audited_g1_candidate_window(
                            base_url=os.environ["QDRANT_INTEGRATION_URL"],
                            collection=collection, source_path=path,
                            expected_source_sha256=source_sha,
                            expected_manifest_sha256=manifest_sha,
                            chunker=chunk_document, embed_hybrid=hybrid,
                            reranker=Reranker(), tokenizer=Tokenizer(),
                            question="Installer Hermes", context=AuthorizationContext(
                                "alpha", "alice", (), 1
                            ),
                        )
                self.assertEqual(len(scroll_calls), 2)
            self.assertEqual(window.opening.point_count, 41)
            self.assertEqual(window.closing.point_count, 41)
            self.assertEqual([item.chunk.document_id for item in window.candidates], ["guide"])
            self.assertAlmostEqual(window.candidates[0].rrf_score, 2 / 61)
            self.assertEqual(model.pairs, [["Installer Hermes", valid.content]])
        finally:
            self.client.delete_collection(collection)

    def test_bound_g1_campaign_runs_through_real_qdrant_clients(self) -> None:
        collection = "hermes_bound_g1_" + uuid.uuid4().hex[:12]
        self.client.create_collection(collection, vector_size=4, sparse=True)
        try:
            specification = json.loads(INDEX_SPEC.read_text())
            for index in specification["payload_indexes"]:
                self.client.create_payload_index(
                    collection, index["field_name"], index["field_schema"]
                )
            document = Document(
                document_id="guide", content=DOC_CONTENT, tenant_id="public",
                visibility="public", owner_id="system", allowed_groups=(),
                allowed_users=(), classification=0, doc_version=1,
                source_uri="synthetic://guide",
            )
            chunks = chunk_document(document)
            points = [
                chunk_to_point(
                    chunk, [1.0, 0.0, 0.0, 0.0], sparse_weights={"7": 1.0},
                )
                for chunk in chunks
            ]
            inserted = self.client.upsert(collection, points)
            self.assertEqual(inserted["result"]["status"], "completed")
            manifest_sha = verify_index_snapshot(chunks, points).payload_sha256
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "source.jsonl"
                path.write_text(
                    json.dumps(asdict(document)) + "\n", encoding="utf-8",
                )
                source_sha = hashlib.sha256(path.read_bytes()).hexdigest()

                class Tokenizer:
                    def __call__(self, query, passage, **kwargs):
                        return {"input_ids": [1, 2]}

                class Reranker:
                    def compute_score(self, pairs, **kwargs):
                        return [0.8 for _ in pairs]

                report = run_bound_audited_g1_campaign(
                    base_url=os.environ["QDRANT_INTEGRATION_URL"],
                    collection=collection, source_path=path,
                    expected_source_sha256=source_sha,
                    expected_manifest_sha256=manifest_sha,
                    chunker=chunk_document,
                    embed_hybrid=lambda question: (
                        [1.0, 0.0, 0.0, 0.0], {"7": 1.0},
                    ),
                    reranker=Reranker(), tokenizer=Tokenizer(),
                    generator=lambda question, evidence: "Installez avec pipx [S1].",
                    cases=[_answerable_case()], documents=_documents(),
                    manifest=_manifest(),
                    context_for_case=lambda case: AuthorizationContext(
                        "public", "evaluator", (), 0,
                    ),
                    k=1, top_k=1,
                )
            self.assertEqual(report.case_count, 1)
            self.assertEqual(report.recall_at_k, 1.0)
            self.assertTrue(report.security_gate_passed)
        finally:
            self.client.delete_collection(collection)

    def test_search_never_returns_foreign_tenant_even_with_identical_vector(self) -> None:
        alpha = self._document("alpha-doc", "alpha", "alice", "Installer Hermes localement.")
        beta = self._document("beta-doc", "beta", "bob", "Installer Hermes localement.")
        self.repository.replace_document(alpha, chunk_document(alpha))
        self.repository.replace_document(beta, chunk_document(beta))

        context = AuthorizationContext("alpha", "alice", ("support",), 1)
        results = self.repository.search("Installer Hermes", context=context, limit=10)

        tenants = {result.chunk.tenant_id for result in results}
        self.assertTrue(results)
        self.assertEqual(tenants, {"alpha"})

    def test_replace_document_removes_previous_revision_points(self) -> None:
        first = self._document("guide", "alpha", "alice", "Ancienne version du guide.")
        self.repository.replace_document(first, chunk_document(first))

        second = self._document("guide", "alpha", "alice", "Nouvelle version du guide.")
        self.repository.replace_document(second, chunk_document(second))

        context = AuthorizationContext("alpha", "alice", ("support",), 1)
        results = self.repository.search("version du guide", context=context, limit=10)
        texts = {result.chunk.text for result in results}
        self.assertIn("Nouvelle version du guide.", texts)
        self.assertNotIn("Ancienne version du guide.", texts)

    def test_two_processes_serialize_replacement_on_real_qdrant(self) -> None:
        ctx = multiprocessing.get_context("spawn")
        first = self._document("flock", "alpha", "alice", "Révision initiale.")
        held = self._document("flock", "alpha", "alice", "Révision en cours.")
        second = self._document("flock", "alpha", "alice", "Révision suivante.")
        self.repository.replace_document(first, chunk_document(first))
        with tempfile.TemporaryDirectory() as directory:
            entered, release = ctx.Event(), ctx.Event()
            results = ctx.Queue()
            url = os.environ["QDRANT_INTEGRATION_URL"]
            worker = ctx.Process(
                target=_blocked_replace_worker,
                args=(url, self.collection, directory, held, entered, release, results),
            )
            contender = ctx.Process(
                target=_contending_replace_worker,
                args=(url, self.collection, directory, second, results),
            )
            worker.start()
            try:
                self.assertTrue(entered.wait(15), "first writer did not reach encoder")
                contender.start()
                contender.join(15)
                self.assertEqual(contender.exitcode, 0)
                contender_outcome = results.get(timeout=5)
                self.assertTrue(
                    contender_outcome.startswith("DocumentWriteLockTimeout: document write lock"),
                    contender_outcome,
                )
                # The held writer has not changed Qdrant, and the contender
                # must not even scan while it waits for this lock.
                points = self.client.scroll(self.collection, query_filter={"must": [
                    {"key": "tenant_id", "match": {"value": "alpha"}},
                    {"key": "document_id", "match": {"value": "flock"}},
                ]}, limit=10)
                self.assertEqual({point["payload"]["text"] for point in points}, {first.content})
                release.set()
                worker.join(15)
                self.assertEqual(worker.exitcode, 0)
                self.assertEqual(results.get(timeout=5), "completed")
                following = QdrantChunkRepository(
                    self.client, collection=self.collection, embed=_fixed_vector,
                    lock_dir=directory,
                )
                following.replace_document(second, chunk_document(second))
                points = self.client.scroll(self.collection, query_filter={"must": [
                    {"key": "tenant_id", "match": {"value": "alpha"}},
                    {"key": "document_id", "match": {"value": "flock"}},
                ]}, limit=10)
                self.assertEqual({point["payload"]["text"] for point in points}, {second.content})
            finally:
                release.set()
                for process in (worker, contender):
                    if process.pid is not None:
                        process.join(2)
                        if process.is_alive():
                            process.terminate()
                            process.join(5)

    def test_filtered_scroll_pages_round_trip_with_real_qdrant(self) -> None:
        for index in range(3):
            self.client.upsert(self.collection, [{
                "id": str(uuid.uuid4()),
                "vector": {"dense": _fixed_vector("")},
                "payload": {
                    "tenant_id": "scroll-tenant", "document_id": "scroll-doc",
                    "owner_id": "alice", "sequence": index,
                },
            }])
        query_filter = {"must": [
            {"key": "tenant_id", "match": {"value": "scroll-tenant"}},
            {"key": "document_id", "match": {"value": "scroll-doc"}},
        ]}
        seen = set()
        offset = None
        for _ in range(4):
            points, next_offset = self.client.scroll_filtered_page(
                self.collection, query_filter=query_filter, limit=1, offset=offset
            )
            seen.update(point["id"] for point in points)
            if next_offset is None:
                break
            self.assertNotEqual(next_offset, offset)
            offset = next_offset
        else:
            self.fail("scroll never reached terminal cursor")
        self.assertEqual(len(seen), 3)

    def test_replace_across_real_pages_preserves_foreign_tenant(self) -> None:
        for index in range(2):
            self.client.upsert(self.collection, [{
                "id": str(uuid.UUID(int=index + 11)),
                "vector": {"dense": _fixed_vector("")},
                "payload": {
                    "tenant_id": "alpha", "document_id": "guide",
                    "owner_id": "alice",
                },
            }])
        foreign = self._document("guide", "beta", "bob", "Données du tenant beta.")
        self.repository.replace_document(foreign, chunk_document(foreign))
        with patch.object(repository_module, "_OWNER_SCAN_PAGE_SIZE", 1):
            replacement = self._document("guide", "alpha", "alice", "Version finale du guide.")
            self.repository.replace_document(replacement, chunk_document(replacement))
        alpha = self.repository.search(
            "guide", context=AuthorizationContext("alpha", "alice", (), 1)
        )
        beta = self.repository.search(
            "beta", context=AuthorizationContext("beta", "bob", (), 1)
        )
        self.assertEqual({result.chunk.text for result in alpha}, {"Version finale du guide."})
        self.assertEqual({result.chunk.text for result in beta}, {"Données du tenant beta."})

    def test_replace_refuses_foreign_owner_on_later_real_page(self) -> None:
        for index, owner in enumerate(("alice", "alice", "bob"), start=1):
            self.client.upsert(self.collection, [{
                "id": str(uuid.UUID(int=index)),
                "vector": {"dense": _fixed_vector("")},
                "payload": {
                    "tenant_id": "alpha", "document_id": "guide",
                    "owner_id": owner,
                },
            }])
        attempted = self._document("guide", "alpha", "alice", "Nouvelle version.")
        with patch.object(repository_module, "_OWNER_SCAN_PAGE_SIZE", 2):
            with self.assertRaisesRegex(PermissionError, "owner"):
                self.repository.replace_document(attempted, chunk_document(attempted))
        points = self.client.scroll(self.collection, query_filter={"must": [
            {"key": "tenant_id", "match": {"value": "alpha"}},
            {"key": "document_id", "match": {"value": "guide"}},
        ]}, limit=10)
        self.assertEqual(len(points), 3)
        self.assertEqual([point["payload"]["owner_id"] for point in points],
                         ["alice", "alice", "bob"])

    def test_float16_collection_refused_before_writing_real_qdrant(self) -> None:
        collection = "hermes_fp16_" + uuid.uuid4().hex[:12]
        self.client._request("PUT", f"/collections/{collection}", {
            "vectors": {"dense": {"size": 4, "distance": "Cosine", "datatype": "float16"}},
        })
        try:
            repository = QdrantChunkRepository(
                self.client, collection=collection, embed=_fixed_vector,
            )
            document = self._document("fp16", "alpha", "alice", "Texte intègre.")
            with self.assertRaisesRegex(RuntimeError, "datatype"):
                repository.replace_document(document, chunk_document(document))
            points = self.client.scroll(collection, query_filter={"must": [
                {"key": "tenant_id", "match": {"value": "alpha"}},
            ]}, limit=10)
            self.assertEqual(points, [])
        finally:
            self.client.delete_collection(collection)

    def test_hybrid_replace_reads_back_normalized_dense_and_sparse_vectors(self) -> None:
        # Hybrid preflight needs a sparse vector and the full ACL payload indexes.
        collection = "hermes_hybrid_" + uuid.uuid4().hex[:12]
        self.client.create_collection(collection, vector_size=4, sparse=True)
        try:
            specification = json.loads(INDEX_SPEC.read_text())
            for index in specification["payload_indexes"]:
                self.client.create_payload_index(
                    collection, index["field_name"], index["field_schema"]
                )
            repository = QdrantChunkRepository(
                self.client, collection=collection, embed=_fixed_vector,
                embed_hybrid=lambda _text: ([3.0, 4.0, 0.0, 0.0], {"12": 0.75, "42": 1e-7}),
            )
            first = self._document("hybrid", "alpha", "alice", "Version hybride initiale.")
            second = self._document("hybrid", "alpha", "alice", "Version hybride changée.")
            repository.replace_document(first, chunk_document(first))
            result = repository.replace_document(second, chunk_document(second))
            self.assertEqual(result.chunk_count, len(chunk_document(second)))
            points = self.client.scroll(collection, query_filter={"must": [
                {"key": "tenant_id", "match": {"value": "alpha"}},
                {"key": "document_id", "match": {"value": "hybrid"}},
            ]}, limit=10)
            self.assertEqual(len(points), result.chunk_count)
        finally:
            self.client.delete_collection(collection)

    def test_conditional_upsert_refuses_foreign_point_inserted_after_owner_scan(self) -> None:
        attempted = self._document("guide", "alpha", "alice", "Révision cible.")
        chunks = chunk_document(attempted)

        colliding = chunk_to_point(chunks[0], _fixed_vector(""))
        foreign = {**colliding, "payload": {**colliding["payload"], "owner_id": "bob"}}

        def embed_with_concurrent_insert(_text: str) -> list[float]:
            self.client.upsert(self.collection, [foreign])
            return _fixed_vector("")

        repository = QdrantChunkRepository(
            self.client, collection=self.collection, embed=embed_with_concurrent_insert,
        )
        with self.assertRaisesRegex(PermissionError, "conditional upsert"):
            repository.replace_document(attempted, chunks)
        persisted = self.client.retrieve_points(self.collection, [colliding["id"]])
        self.assertEqual(len(persisted), 1)
        self.assertEqual(persisted[0]["payload"]["owner_id"], "bob")

    def test_conditional_upsert_refuses_mixed_owner_array_at_target_id(self) -> None:
        attempted = self._document("guide", "alpha", "alice", "Révision cible.")
        chunks = chunk_document(attempted)
        colliding = chunk_to_point(chunks[0], _fixed_vector(""))
        foreign = {**colliding, "payload": {**colliding["payload"],
                                           "owner_id": ["alice", "bob"]}}
        def embed_with_concurrent_insert(_text: str) -> list[float]:
            self.client.upsert(self.collection, [foreign])
            return _fixed_vector("")
        repository = QdrantChunkRepository(
            self.client, collection=self.collection, embed=embed_with_concurrent_insert,
        )
        with self.assertRaisesRegex(PermissionError, "conditional upsert"):
            repository.replace_document(attempted, chunks)
        persisted = self.client.retrieve_points(self.collection, [colliding["id"]])
        self.assertEqual(persisted[0]["payload"]["owner_id"], ["alice", "bob"])

    def test_replacement_keeps_array_owner_inserted_after_scan_at_unseen_id(self) -> None:
        attempted = self._document("guide", "alpha", "alice", "Révision cible.")
        old_id = str(uuid.uuid4())
        self.client.upsert(self.collection, [{
            "id": old_id, "vector": {"dense": _fixed_vector("")},
            "payload": {"tenant_id": "alpha", "document_id": "guide", "owner_id": "alice"},
        }])
        foreign_id = str(uuid.uuid4())
        foreign = {"id": foreign_id, "vector": {"dense": _fixed_vector("")},
                   "payload": {"tenant_id": "alpha", "document_id": "guide",
                               "owner_id": ["alice", "bob"]}}
        def embed_with_concurrent_insert(_text: str) -> list[float]:
            self.client.upsert(self.collection, [foreign])
            return _fixed_vector("")
        repository = QdrantChunkRepository(
            self.client, collection=self.collection, embed=embed_with_concurrent_insert,
        )
        repository.replace_document(attempted, chunk_document(attempted))
        persisted = self.client.retrieve_points(self.collection, [foreign_id, old_id])
        self.assertEqual(len(persisted), 1)  # actual stale-ID delete ran
        self.assertEqual(persisted[0]["id"], foreign_id)
        self.assertEqual(persisted[0]["payload"]["owner_id"], ["alice", "bob"])

    def test_corrupt_array_owner_is_refused_before_any_mutation(self) -> None:
        self.client.upsert(
            self.collection,
            [
                {
                    "id": str(uuid.uuid4()),
                    "vector": {"dense": _fixed_vector("")},
                    "payload": {
                        "tenant_id": "alpha",
                        "document_id": "guide",
                        "owner_id": ["alice", "bob"],
                    },
                }
            ],
        )
        attempted = self._document(
            "guide", "alpha", "bob", "Tentative de remplacement."
        )

        with self.assertRaisesRegex(PermissionError, "owner"):
            self.repository.replace_document(attempted, chunk_document(attempted))

        points = self.client.scroll(
            self.collection,
            query_filter={
                "must": [
                    {"key": "tenant_id", "match": {"value": "alpha"}},
                    {"key": "document_id", "match": {"value": "guide"}},
                ]
            },
            limit=10,
        )
        self.assertEqual(len(points), 1)
        self.assertEqual(points[0]["payload"]["owner_id"], ["alice", "bob"])

    def test_tombstone_aware_unfiltered_audit_on_real_qdrant(self) -> None:
        old = self._document("inactive-audit", "alpha", "alice", "Old content.")
        other = self._document("active-audit", "beta", "bob", "Other content.")
        chunks = [chunk_document(doc)[0] for doc in (old, other)]
        points = [chunk_to_point(chunk, _fixed_vector(chunk.text)) for chunk in chunks]
        self.assertEqual(self.client.upsert(self.collection, points)["result"]["status"], "completed")
        tombstone_id = points[0]["id"]
        self.client.mark_points_tombstoned(self.collection, [tombstone_id])
        audit_client = QdrantAuditClient(os.environ["QDRANT_INTEGRATION_URL"])
        expected = frozenset({tombstone_id})
        self.assertEqual(audit_qdrant_index(
            audit_client, self.collection, chunks, page_size=1,
            expected_tombstone_ids=expected,
        ).point_count, 2)
        with self.assertRaisesRegex(ValueError, "payload"):
            audit_qdrant_index(audit_client, self.collection, chunks, page_size=1)
        # Wrong tenant hides this point from a filtered owner scan, not audit.
        forged = self.client.retrieve_points(self.collection, [tombstone_id])[0]
        forged["payload"]["tenant_id"] = "foreign"
        forged["vector"] = {"dense": _fixed_vector("")}
        self.assertEqual(self.client.upsert(self.collection, [forged])["result"]["status"], "completed")
        with self.assertRaisesRegex(ValueError, "payload"):
            audit_qdrant_index(
                audit_client, self.collection, chunks, page_size=1,
                expected_tombstone_ids=expected,
            )

    def test_canonical_copy_audit_checks_real_qdrant_scroll(self) -> None:
        document = self._document("audit-copy", "alpha", "alice", "Texte de l'audit.")
        with tempfile.TemporaryDirectory() as directory:
            registry = CanonicalDocumentRegistry(directory)
            registry.register(document)
            self.repository.replace_document(document, chunk_document(document))
            pin = hashlib.sha256(registry.anchor_path.read_bytes()).hexdigest()
            audit_client = QdrantAuditClient(os.environ["QDRANT_INTEGRATION_URL"])
            report = audit_canonical_copy_index(
                directory, anchor_sha256=pin, client=audit_client,
                collection=self.collection, chunker=chunk_document, page_size=1,
            )
            self.assertEqual(report.point_count, 1)
            registry.register(Document(**{
                **document.__dict__, "acl_version": 2, "allowed_users": ("bob",),
            }))
            changed_pin = hashlib.sha256(registry.anchor_path.read_bytes()).hexdigest()
            with self.assertRaisesRegex(ValueError, "indexed payload conflicts"):
                audit_canonical_copy_index(
                    directory, anchor_sha256=changed_pin, client=audit_client,
                    collection=self.collection, chunker=chunk_document, page_size=1,
                )

    def test_canonical_copy_audit_accepts_masked_document_on_real_qdrant(self) -> None:
        document = self._document("mask-audit", "alpha", "alice", "Texte à masquer.")
        with tempfile.TemporaryDirectory() as directory:
            registry = CanonicalDocumentRegistry(directory)
            registry.register(document)
            chunks = chunk_document(document)
            self.repository.replace_document(document, chunks)
            audit_client = QdrantAuditClient(os.environ["QDRANT_INTEGRATION_URL"])
            point_id = chunk_to_point(chunks[0], _fixed_vector(""))["id"]
            registry.mark_inactive("mask-audit", owner_id="alice")
            pin = hashlib.sha256(registry.anchor_path.read_bytes()).hexdigest()
            # Masked canonically but point still active in Qdrant: fail closed.
            with self.assertRaisesRegex(ValueError, "indexed payload conflicts"):
                audit_canonical_copy_index(
                    directory, anchor_sha256=pin, client=audit_client,
                    collection=self.collection, chunker=chunk_document, page_size=1,
                )
            # After the real tombstone write, the historical manifest matches.
            self.client.mark_points_tombstoned(self.collection, [point_id])
            report = audit_canonical_copy_index(
                directory, anchor_sha256=pin, client=audit_client,
                collection=self.collection, chunker=chunk_document, page_size=1,
            )
            self.assertEqual(report.point_count, 1)
            self.assertIs(self.client.retrieve_points(
                self.collection, [point_id]
            )[0]["payload"]["tombstone"], True)

    def test_reconciliation_plan_enumerates_real_qdrant_divergences(self) -> None:
        document = self._document("plan-copy", "alpha", "alice", "Texte du plan.")
        with tempfile.TemporaryDirectory() as directory:
            registry = CanonicalDocumentRegistry(directory)
            registry.register(document)
            chunks = chunk_document(document)
            self.repository.replace_document(document, chunks)
            pin = hashlib.sha256(registry.anchor_path.read_bytes()).hexdigest()
            audit_client = QdrantAuditClient(os.environ["QDRANT_INTEGRATION_URL"])
            expected_id = chunk_to_point(chunks[0], _fixed_vector(""))["id"]

            clean = plan_canonical_index_reconciliation(
                directory, anchor_sha256=pin, client=audit_client,
                collection=self.collection, chunker=chunk_document, page_size=1,
            )
            self.assertTrue(clean.is_clean, clean)

            # A UUID stranger, an integer stranger (legal Qdrant point ID),
            # plus a payload altered at the expected id.
            stranger_id = str(uuid.uuid4())
            integer_stranger_id = 42
            altered = chunk_to_point(chunks[0], _fixed_vector(""))
            altered["payload"] = {**altered["payload"], "acl_version": 7}
            self.client.upsert(self.collection, [
                {"id": stranger_id, "vector": {"dense": _fixed_vector("")},
                 "payload": {"tenant_id": "alpha", "document_id": "intrus"}},
                {"id": integer_stranger_id, "vector": {"dense": _fixed_vector("")},
                 "payload": {"tenant_id": "alpha", "document_id": "intrus-entier"}},
                altered,
            ])
            plan = plan_canonical_index_reconciliation(
                directory, anchor_sha256=pin, client=audit_client,
                collection=self.collection, chunker=chunk_document, page_size=1,
            )
            self.assertFalse(plan.is_clean)
            self.assertEqual(set(plan.unexpected_point_ids), {stranger_id, "42"})
            self.assertIn("  - 42", "\n".join(render_divergence_report(plan)))
            self.assertEqual(plan.divergent_points, ((expected_id, ("acl_version",)),))
            self.assertEqual(plan.missing_point_ids, ())
            # The same divergence must still FAIL the audit gate.
            with self.assertRaises(ValueError):
                audit_canonical_copy_index(
                    directory, anchor_sha256=pin, client=audit_client,
                    collection=self.collection, chunker=chunk_document, page_size=1,
                )


if __name__ == "__main__":
    unittest.main()
