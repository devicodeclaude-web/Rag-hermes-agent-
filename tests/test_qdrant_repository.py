from __future__ import annotations

from collections import namedtuple
from dataclasses import replace
import tempfile
import unittest

from rag_hermes.acl import AuthorizationContext
from rag_hermes.ingestion import Document, chunk_document
from rag_hermes.qdrant_filter import build_qdrant_filter
from rag_hermes.qdrant_preflight import QdrantPreflightError
from rag_hermes.qdrant_repository import QdrantChunkRepository
from rag_hermes.qdrant_write_lock import document_write_lock
from rag_hermes.qdrant_store import chunk_to_point
from tests.test_qdrant_preflight import _collection


class FakeQdrantClient:
    def __init__(self) -> None:
        self.deleted: list[tuple[str, dict]] = []
        self.upserted: list[tuple[str, list[dict]]] = []
        self.queries: list[tuple[str, list[float], dict, int]] = []
        self.query_results: list[dict] = []
        self.scrolls: list[tuple[str, dict, int]] = []
        self.scroll_results: list[dict] = []
        self.stored_points: dict[str | int, dict] = {}
        self.upsert_filters: list[dict] = []
        self.fail_upsert = False
        self.tombstoned: list[tuple[str, list]] = []
        self.fail_mark = False
        self.mark_applies = True

    @staticmethod
    def _matches_condition(point: dict, condition: dict) -> bool:
        if "has_id" in condition:
            return point["id"] in condition["has_id"]
        actual = point["payload"].get(condition["key"])
        if "except" in condition["match"]:
            excluded = condition["match"]["except"]
            return any(value not in excluded for value in actual) if isinstance(actual, list) else actual not in excluded
        expected = condition["match"]["value"]
        return expected in actual if isinstance(actual, list) else actual == expected

    def delete_points(self, collection: str, query_filter: dict) -> dict:
        self.deleted.append((collection, query_filter))
        for point_id, point in list(self.stored_points.items()):
            if all(self._matches_condition(point, cond) for cond in query_filter["must"]) and not any(
                self._matches_condition(point, cond) for cond in query_filter.get("must_not", [])
            ):
                del self.stored_points[point_id]
        return {"status": "ok", "result": {"status": "completed"}}

    def upsert(self, collection: str, points: list[dict], *, update_filter: dict) -> dict:
        if self.fail_upsert:
            raise RuntimeError("simulated Qdrant upsert failure")
        self.upserted.append((collection, points))
        self.upsert_filters.append(update_filter)
        for point in points:
            existing = self.stored_points.get(point["id"])
            if existing is None or (
                all(self._matches_condition(existing, cond) for cond in update_filter["must"])
                and not any(self._matches_condition(existing, cond) for cond in update_filter.get("must_not", []))
            ):
                self.stored_points[point["id"]] = point
        return {"status": "ok", "result": {"status": "completed"}}

    def retrieve_points(self, collection: str, ids: list[str | int], *, with_vector=True) -> list[dict]:
        return [self.stored_points[point_id] for point_id in ids if point_id in self.stored_points]

    def mark_points_tombstoned(self, collection: str, ids: list[str]) -> None:
        # Mimics QdrantRestClient.mark_points_tombstoned: sets tombstone:true on
        # the given points server-side. `fail_mark` simulates a refusal/ambiguous
        # status (the real client raises on a non-"completed" result); when
        # `mark_applies` is False the call "succeeds" but the flag never flips,
        # standing in for a lost or partially applied write.
        self.tombstoned.append((collection, list(ids)))
        if self.fail_mark:
            raise RuntimeError("simulated Qdrant tombstone failure")
        if self.mark_applies:
            for point_id in ids:
                point = self.stored_points.get(point_id)
                if point is not None:
                    self.stored_points[point_id] = {
                        **point, "payload": {**point["payload"], "tombstone": True},
                    }

    def query(
        self,
        collection: str,
        vector: list[float],
        *,
        query_filter: dict,
        limit: int,
    ) -> list[dict]:
        self.queries.append((collection, vector, query_filter, limit))
        return self.query_results

    def scroll(self, collection: str, *, query_filter: dict, limit: int = 1) -> list[dict]:
        self.scrolls.append((collection, query_filter, limit))
        return self.scroll_results

    def scroll_filtered_page(
        self, collection: str, *, query_filter: dict, limit: int = 1,
        offset: str | int | None = None,
    ) -> tuple[list[dict], str | int | None]:
        self.scrolls.append((collection, query_filter, limit))
        def matches(point: dict) -> bool:
            payload = point.get("payload", {})
            return all(
                condition["match"]["value"] in payload.get(condition["key"], [])
                if isinstance(payload.get(condition["key"]), list)
                else payload.get(condition["key"]) == condition["match"]["value"]
                for condition in query_filter["must"]
            )

        points = sorted(
            (point for point in self.scroll_results if matches(point)),
            key=lambda point: point["id"],
        )
        if offset is not None:
            points = [point for point in points if point["id"] >= offset]
        cursor = points[limit]["id"] if len(points) > limit else None
        return points[:limit], cursor


class FakeHybridClient(FakeQdrantClient):
    def __init__(self) -> None:
        super().__init__()
        self.metadata = _collection()
        self.metadata["config"]["params"]["vectors"]["dense"]["size"] = 2
        self.metadata["config"]["params"]["sparse_vectors"] = {"sparse": {}}
        self.metadata_calls: list[str] = []

    def get_collection(self, collection: str) -> dict:
        self.metadata_calls.append(collection)
        return self.metadata


class QdrantSemanticsClient(FakeQdrantClient):
    """Emulate Qdrant match semantics for scalar and array payload values."""

    @staticmethod
    def _matches(payload: dict, condition: dict) -> bool:
        value = payload.get(condition["key"])
        expected = condition["match"]["value"]
        if isinstance(value, list):
            return expected in value
        return value == expected

    def scroll(self, collection: str, *, query_filter: dict, limit: int = 1) -> list[dict]:
        self.scrolls.append((collection, query_filter, limit))
        matches = []
        for point in self.scroll_results:
            payload = point.get("payload", {})
            if not all(self._matches(payload, condition) for condition in query_filter["must"]):
                continue
            if any(
                self._matches(payload, condition)
                for condition in query_filter.get("must_not", [])
            ):
                continue
            matches.append(point)
        return matches[:limit]


class QdrantPayloadDecodeLeakTests(unittest.TestCase):
    """Un index altéré ne doit pas faire écrire ses valeurs dans un journal."""

    def payload(self, **overrides) -> dict:
        base = {
            "chunk_id": "c1", "document_id": "d1", "text": "t", "tenant_id": "alpha",
            "visibility": "private", "allowed_group_ids": [], "allowed_user_ids": [],
            "owner_id": "alice", "classification": 1, "doc_version": 1,
            "acl_version": 1, "source_sha": "a" * 64, "source_uri": "u",
            "section": "", "start_offset": 0, "end_offset": 1, "token_count": 0,
            "tokenizer_name": "", "tokenizer_revision": "", "content_hash": "",
            "tombstone": False,
        }
        base.update(overrides)
        return base

    def test_decode_failure_never_echoes_an_index_controlled_value(self) -> None:
        # `raise ValueError(f"... {exc}")` recopiait la cause : sur un champ
        # numérique, `int()` place la VALEUR littérale dans son message, donc
        # un index altéré faisait écrire son contenu dans le message ET dans la
        # trace de l'appelant. `from None` est nécessaire en plus du message
        # fixe : `from exc` laisse la chaîne de cause imprimer la valeur.
        import traceback
        forged = "PASSAGE-CONFIDENTIEL-hunter2"
        for field in ("classification", "doc_version", "acl_version",
                      "start_offset", "end_offset", "token_count"):
            with self.subTest(field=field):
                point = {"id": "x", "payload": self.payload(**{field: forged})}
                with self.assertRaises(ValueError) as caught:
                    QdrantChunkRepository._chunk_from_point(point)
                exc = caught.exception
                self.assertEqual(str(exc), "invalid Qdrant candidate payload")
                self.assertIsNone(exc.__cause__)
                rendered = "".join(
                    traceback.format_exception(type(exc), exc, exc.__traceback__)
                )
                self.assertNotIn(forged, rendered)

    def test_decode_failure_on_a_missing_field_keeps_the_same_fixed_message(self) -> None:
        # Le chemin KeyError doit rendre le MEME message fixe : un message
        # distinct par cause redonnerait à l'index un canal d'information.
        import traceback
        payload = self.payload()
        del payload["chunk_id"]
        with self.assertRaises(ValueError) as caught:
            QdrantChunkRepository._chunk_from_point({"id": "x", "payload": payload})
        self.assertEqual(str(caught.exception), "invalid Qdrant candidate payload")
        self.assertIsNone(caught.exception.__cause__)

    def test_a_valid_payload_still_decodes(self) -> None:
        # Contrôle positif : le durcissement ne doit pas refuser un point sain.
        chunk = QdrantChunkRepository._chunk_from_point(
            {"id": "x", "payload": self.payload()}
        )
        self.assertEqual(chunk.chunk_id, "c1")
        self.assertEqual(chunk.classification, 1)


class QdrantChunkRepositoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = FakeQdrantClient()
        self.document = Document(
            document_id="guide",
            content="Installer Hermes avec pipx install hermes-agent.",
            tenant_id="alpha",
            visibility="private",
            owner_id="alice",
            allowed_groups=("support",),
            allowed_users=(),
            classification=1,
            doc_version=1,
            source_uri="local://guide",
        )
        self.repository = QdrantChunkRepository(
            self.client,
            collection="hermes_chunks_v1",
            embed=lambda text: [float(len(text)), 1.0],
        )

    def test_legacy_client_without_cursor_support_fails_explicitly(self) -> None:
        class LegacyClient:
            def __init__(self):
                self.upserted = []
                self.deleted = []

            def scroll(self, collection, *, query_filter, limit=1):
                return []

            def upsert(self, collection, points):
                self.upserted.append(points)

            def delete_points(self, collection, query_filter):
                self.deleted.append(query_filter)

        client = LegacyClient()
        repository = QdrantChunkRepository(
            client, collection="hermes_chunks_v1", embed=lambda text: [1.0, 0.0],
        )
        with self.assertRaisesRegex(RuntimeError, "scroll_filtered_page"):
            repository.replace_document(self.document, chunk_document(self.document))
        self.assertEqual(client.upserted, [])
        self.assertEqual(client.deleted, [])

    def test_conditional_upsert_refuses_mixed_array_owner_collision(self) -> None:
        chunk = chunk_document(self.document)[0]
        point = chunk_to_point(chunk, [1.0, 0.0])
        foreign = {**point, "payload": {**point["payload"], "owner_id": ["alice", "bob"]}}
        self.client.stored_points[point["id"]] = foreign
        with self.assertRaisesRegex(PermissionError, "conditional upsert"):
            self.repository.replace_document(self.document, [chunk])
        self.assertEqual(self.client.stored_points[point["id"]]["payload"]["owner_id"], ["alice", "bob"])
        self.assertEqual(self.client.deleted, [])

    def test_replacement_uses_server_side_guard_and_refuses_silent_skip(self) -> None:
        chunks = chunk_document(self.document)
        point = chunk_to_point(chunks[0], [1.0, 0.0])
        foreign = {**point, "payload": {**point["payload"], "owner_id": "bob"}}
        self.client.scroll_results = []  # a concurrent writer inserts after scan
        self.client.stored_points = {point["id"]: foreign}
        with self.assertRaisesRegex(PermissionError, "conditional upsert"):
            self.repository.replace_document(self.document, chunks)
        self.assertEqual(self.client.stored_points[point["id"]]["payload"]["owner_id"], "bob")
        self.assertEqual(self.client.deleted, [])

    def test_replacement_deletes_only_ids_seen_in_completed_scan(self) -> None:
        old = chunk_to_point(chunk_document(self.document)[0], [1.0, 0.0])
        self.client.scroll_results = [old]
        self.client.stored_points = {old["id"]: old}
        new = replace(self.document, content="Une autre version de ce guide.", doc_version=2)
        self.repository.replace_document(new, chunk_document(new))
        _collection, deletion = self.client.deleted[-1]
        self.assertIn({"has_id": [old["id"]]}, deletion["must"])
        self.assertNotIn(old["id"], self.client.stored_points)
        self.assertTrue(self.client.stored_points)

    def test_replacement_does_not_delete_point_inserted_after_scan(self) -> None:
        chunks = chunk_document(self.document)
        def insert_after_scan(_text: str) -> list[float]:
            self.client.stored_points["late"] = {"id": "late", "payload": {
                "tenant_id": "alpha", "document_id": "guide", "owner_id": ["alice", "bob"],
            }}
            return [1.0, 0.0]
        repo = QdrantChunkRepository(self.client, collection="hermes_chunks_v1", embed=insert_after_scan)
        repo.replace_document(self.document, chunks)
        self.assertIn("late", self.client.stored_points)

    def test_replacement_refuses_client_without_conditional_or_readback_before_mutation(self) -> None:
        class OldClient(FakeQdrantClient):
            pass
        client = OldClient()
        setattr(client, "retrieve_points", None)
        repository = QdrantChunkRepository(client, collection="hermes_chunks_v1", embed=lambda _: [1.0, 0.0])
        with self.assertRaisesRegex(RuntimeError, "retrieve_points"):
            repository.replace_document(self.document, chunk_document(self.document))
        self.assertEqual(client.upserted, [])
        self.assertEqual(client.deleted, [])

    def test_replacement_refuses_upsert_wait_timeout_without_deleting(self) -> None:
        class TimeoutClient(FakeQdrantClient):
            def upsert(self, collection, points, *, update_filter):
                super().upsert(collection, points, update_filter=update_filter)
                return {"status": "ok", "result": {"status": "wait_timeout"}}
        client = TimeoutClient()
        old_doc = replace(self.document, content="Ancienne notice.")
        old = chunk_to_point(chunk_document(old_doc)[0], [1.0, 0.0])
        client.scroll_results = [old]
        client.stored_points[old["id"]] = old
        repo = QdrantChunkRepository(client, collection="hermes_chunks_v1", embed=lambda _: [1.0, 0.0])
        with self.assertRaisesRegex(RuntimeError, "did not complete"):
            repo.replace_document(self.document, chunk_document(self.document))
        self.assertIn(old["id"], client.stored_points)
        self.assertEqual(client.deleted, [])

    def test_replacement_refuses_delete_wait_timeout(self) -> None:
        class TimeoutDeleteClient(FakeQdrantClient):
            def delete_points(self, collection, query_filter):
                self.deleted.append((collection, query_filter))
                return {"status": "ok", "result": {"status": "wait_timeout"}}
        client = TimeoutDeleteClient()
        old_doc = replace(self.document, content="Ancienne notice.")
        old = chunk_to_point(chunk_document(old_doc)[0], [1.0, 0.0])
        client.scroll_results = [old]
        client.stored_points[old["id"]] = old
        repo = QdrantChunkRepository(client, collection="hermes_chunks_v1", embed=lambda _: [1.0, 0.0])
        with self.assertRaisesRegex(RuntimeError, "delete.*complete"):
            repo.replace_document(self.document, chunk_document(self.document))
        self.assertIn(old["id"], client.stored_points)

    def test_replacement_refuses_stale_vector_at_same_payload_and_id(self) -> None:
        class SkippingClient(FakeQdrantClient):
            def upsert(self, collection, points, *, update_filter):
                self.upserted.append((collection, points))
                return {"status": "ok", "result": {"status": "completed"}}
        client = SkippingClient()
        chunk = chunk_document(self.document)[0]
        expected = chunk_to_point(chunk, [1.0, 0.0])
        client.stored_points[expected["id"]] = {
            **expected, "vector": {"dense": [0.0, 1.0]},
        }
        repo = QdrantChunkRepository(client, collection="hermes_chunks_v1", embed=lambda _: [1.0, 0.0])
        with self.assertRaisesRegex(PermissionError, "verification"):
            repo.replace_document(self.document, [chunk])
        self.assertEqual(client.deleted, [])

    def test_readback_rejects_materially_changed_tiny_sparse_weight(self) -> None:
        expected = {"dense": [1.0, 0.0], "sparse": {"indices": [17], "values": [1e-7]}}
        actual = {"dense": [1.0, 0.0], "sparse": {"indices": [17], "values": [9e-7]}}
        self.assertFalse(self.repository._readback_vector_matches(expected, actual))

    def test_readback_accepts_unit_normalized_dense_vector_only_for_cosine(self) -> None:
        expected = {"dense": [3.0, 4.0]}
        actual = {"dense": [0.6, 0.8]}
        self.assertFalse(self.repository._readback_vector_matches(expected, actual))
        self.repository._dense_distance = "Cosine"
        self.assertTrue(self.repository._readback_vector_matches(expected, actual))

    def test_dense_float16_collection_fails_before_any_mutation(self) -> None:
        class Float16Client(FakeQdrantClient):
            def get_collection(self, collection):
                return {"config": {"params": {"vectors": {"dense": {
                    "distance": "Cosine", "datatype": "float16",
                }}}}}
        client = Float16Client()
        repo = QdrantChunkRepository(client, collection="hermes_chunks_v1", embed=lambda _: [3.0, 4.0])
        with self.assertRaisesRegex(RuntimeError, "float16|datatype"):
            repo.replace_document(self.document, chunk_document(self.document))
        self.assertEqual(client.upserted, [])
        self.assertEqual(client.deleted, [])

    def test_dot_collection_rejects_stale_unit_vector_even_when_payload_matches(self) -> None:
        class DotClient(FakeQdrantClient):
            def get_collection(self, collection):
                return {"config": {"params": {"vectors": {"dense": {"distance": "Dot"}}}}}
            def upsert(self, collection, points, *, update_filter):
                return {"status": "ok", "result": {"status": "completed"}}
        client = DotClient()
        chunk = chunk_document(self.document)[0]
        expected = chunk_to_point(chunk, [3.0, 4.0])
        client.stored_points[expected["id"]] = {**expected, "vector": {"dense": [0.6, 0.8]}}
        repo = QdrantChunkRepository(client, collection="hermes_chunks_v1", embed=lambda _: [3.0, 4.0])
        with self.assertRaisesRegex(PermissionError, "verification"):
            repo.replace_document(self.document, [chunk])
        self.assertEqual(client.deleted, [])

    def test_fake_filtered_scroll_keeps_cursor_after_full_page(self) -> None:
        self.client.scroll_results = [
            {"id": index, "payload": {
                "tenant_id": "alpha", "document_id": "guide", "owner_id": "alice",
            }} for index in range(10_001)
        ]
        first, cursor = self.client.scroll_filtered_page(
            "hermes_chunks_v1", query_filter={"must": [
                {"key": "tenant_id", "match": {"value": "alpha"}},
            ]}, limit=10_000,
        )
        self.assertEqual(len(first), 10_000)
        self.assertEqual(cursor, 10_000)
        last, terminal = self.client.scroll_filtered_page(
            "hermes_chunks_v1", query_filter={"must": [
                {"key": "tenant_id", "match": {"value": "alpha"}},
            ]}, limit=10_000, offset=cursor,
        )
        self.assertEqual([point["id"] for point in last], [10_000])
        self.assertIsNone(terminal)

    def test_hybrid_ingestion_writes_both_vectors_without_changing_id_or_payload(self) -> None:
        client = FakeHybridClient()
        calls: list[str] = []
        repository = QdrantChunkRepository(
            client, collection="hermes_chunks_v1", embed=lambda text: [1.0, 0.0],
            embed_hybrid=lambda text: (calls.append(text) or [1.0, 0.0], {"12": 0.75}),
        )
        chunks = chunk_document(self.document, max_tokens=4, overlap_tokens=0)
        report = repository.replace_document(self.document, chunks)
        self.assertEqual(report.chunk_count, len(chunks))
        self.assertEqual(calls, [chunk.text for chunk in chunks])
        self.assertEqual(client.metadata_calls, ["hermes_chunks_v1"])
        self.assertEqual(len(client.upserted), 1)
        self.assertEqual(client.deleted, [])  # no stale IDs on first ingestion
        for chunk, point in zip(chunks, client.upserted[0][1]):
            original = chunk_to_point(chunk, [1.0, 0.0])
            self.assertEqual((point["id"], point["payload"]),
                             (original["id"], original["payload"]))
            self.assertEqual(point["vector"], {
                "dense": [1.0, 0.0],
                "sparse": {"indices": [12], "values": [0.75]},
            })

    def test_hybrid_ingestion_rejects_foreign_chunk_before_upsert(self) -> None:
        client = FakeHybridClient()
        repository = QdrantChunkRepository(
            client, collection="hermes_chunks_v1", embed=lambda text: [1.0, 0.0],
            embed_hybrid=lambda text: ([1.0, 0.0], {"12": 0.75}),
        )
        chunks = chunk_document(self.document, max_tokens=4, overlap_tokens=0)
        forged = replace(chunks[-1], tenant_id="beta")
        with self.assertRaisesRegex(ValueError, "chunk"):
            repository.replace_document(self.document, [*chunks[:-1], forged])
        self.assertEqual(client.upserted, [])
        self.assertEqual(client.deleted, [])

    def test_dense_ingestion_also_rejects_foreign_chunk_before_upsert(self) -> None:
        client = FakeQdrantClient()
        repository = QdrantChunkRepository(
            client, collection="hermes_chunks_v1", embed=lambda text: [1.0, 0.0],
        )
        chunks = chunk_document(self.document, max_tokens=4, overlap_tokens=0)
        forged = replace(chunks[0], visibility="public", allowed_groups=("all",))
        with self.assertRaisesRegex(ValueError, "chunk"):
            repository.replace_document(self.document, [forged, *chunks[1:]])
        self.assertEqual(client.upserted, [])
        self.assertEqual(client.deleted, [])

    def test_ingestion_rejects_text_absent_from_the_declared_offsets(self) -> None:
        client = FakeQdrantClient()
        repository = QdrantChunkRepository(
            client, collection="hermes_chunks_v1", embed=lambda text: [1.0, 0.0],
        )
        chunks = chunk_document(self.document, max_tokens=4, overlap_tokens=0)
        # Same document, same source_sha, same ACL: only the stored passage
        # text is forged, which a hash over the document cannot detect.
        forged = replace(chunks[0], text="classified payload")
        with self.assertRaisesRegex(ValueError, "chunk"):
            repository.replace_document(self.document, [forged, *chunks[1:]])
        self.assertEqual(client.upserted, [])
        self.assertEqual(client.deleted, [])

    def test_ingestion_rejects_chunk_offsets_outside_the_document(self) -> None:
        client = FakeQdrantClient()
        repository = QdrantChunkRepository(
            client, collection="hermes_chunks_v1", embed=lambda text: [1.0, 0.0],
        )
        chunks = chunk_document(self.document, max_tokens=4, overlap_tokens=0)
        content = self.document.content
        for start, end, text in (
            (-len(content), len(content), content),
            (0, len(content) + 50, content),
            (5, 5, ""),
            (True, len(content), content[1:]),
        ):
            with self.subTest(start=start, end=end):
                forged = replace(
                    chunks[0], text=text, start_offset=start, end_offset=end
                )
                with self.assertRaisesRegex(ValueError, "chunk"):
                    repository.replace_document(
                        self.document, [forged, *chunks[1:]]
                    )
        self.assertEqual(client.upserted, [])
        self.assertEqual(client.deleted, [])

    def test_hybrid_ingestion_stores_dense_only_when_sparse_is_empty(self) -> None:
        client = FakeHybridClient()
        repository = QdrantChunkRepository(
            client, collection="hermes_chunks_v1", embed=lambda text: [1.0, 0.0],
            embed_hybrid=lambda text: ([1.0, 0.0], {}),
        )
        chunks = chunk_document(self.document, max_tokens=4, overlap_tokens=0)
        report = repository.replace_document(self.document, chunks)
        self.assertEqual(report.chunk_count, len(chunks))
        self.assertEqual(len(client.upserted), 1)
        for point in client.upserted[0][1]:
            # A chunk with no lexical signal is stored dense-only (no sparse key).
            self.assertEqual(point["vector"], {"dense": [1.0, 0.0]})

    def test_hybrid_ingestion_rejects_a_missing_sparse_vector(self) -> None:
        client = FakeHybridClient()
        repository = QdrantChunkRepository(
            client, collection="hermes_chunks_v1", embed=lambda text: [1.0, 0.0],
            embed_hybrid=lambda text: ([1.0, 0.0], None),
        )
        chunks = chunk_document(self.document, max_tokens=4, overlap_tokens=0)
        with self.assertRaisesRegex(ValueError, "sparse"):
            repository.replace_document(self.document, chunks)
        self.assertEqual(client.upserted, [])
        self.assertEqual(client.deleted, [])

    def test_hybrid_ingestion_rejects_a_dense_vector_of_the_wrong_size(self) -> None:
        client = FakeHybridClient()
        repository = QdrantChunkRepository(
            client, collection="hermes_chunks_v1", embed=lambda text: [1.0, 0.0],
            embed_hybrid=lambda text: ([1.0, 0.0, 0.5], {"12": 0.75}),
        )
        chunks = chunk_document(self.document, max_tokens=4, overlap_tokens=0)
        with self.assertRaisesRegex(ValueError, "dense vector size"):
            repository.replace_document(self.document, chunks)
        self.assertEqual(client.upserted, [])
        self.assertEqual(client.deleted, [])

    def test_hybrid_ingestion_rejects_an_encoder_that_returns_no_pair(self) -> None:
        client = FakeHybridClient()
        repository = QdrantChunkRepository(
            client, collection="hermes_chunks_v1", embed=lambda text: [1.0, 0.0],
            embed_hybrid=lambda text: {"dense": [1.0, 0.0]},
        )
        chunks = chunk_document(self.document, max_tokens=4, overlap_tokens=0)
        with self.assertRaisesRegex(ValueError, "pair"):
            repository.replace_document(self.document, chunks)
        self.assertEqual(client.upserted, [])
        self.assertEqual(client.deleted, [])

    def test_constructor_requires_a_sparse_vector_in_the_collection(self) -> None:
        client = FakeHybridClient()
        del client.metadata["config"]["params"]["sparse_vectors"]
        with self.assertRaises(QdrantPreflightError):
            QdrantChunkRepository(
                client, collection="hermes_chunks_v1",
                embed=lambda text: [1.0, 0.0],
                embed_hybrid=lambda text: ([1.0, 0.0], {"12": 0.75}),
            )

    def test_constructor_rejects_a_non_callable_hybrid_encoder(self) -> None:
        client = FakeHybridClient()
        with self.assertRaisesRegex(ValueError, "callable"):
            QdrantChunkRepository(
                client, collection="hermes_chunks_v1",
                embed=lambda text: [1.0, 0.0],
                embed_hybrid=[1.0, 0.0],
            )
        self.assertEqual(client.metadata_calls, [])

    def test_collection_name_verified_is_the_one_written_to(self) -> None:
        client = FakeHybridClient()
        repository = QdrantChunkRepository(
            client, collection="  hermes_chunks_v1  ",
            embed=lambda text: [1.0, 0.0],
            embed_hybrid=lambda text: ([1.0, 0.0], {"12": 0.75}),
        )
        chunks = chunk_document(self.document, max_tokens=4, overlap_tokens=0)
        repository.replace_document(self.document, chunks)
        self.assertEqual(client.metadata_calls, ["hermes_chunks_v1"])
        self.assertEqual(
            [collection for collection, _ in client.upserted], ["hermes_chunks_v1"]
        )
        self.assertEqual(client.deleted, [])

    def test_ingestion_rejects_chunks_sharing_a_point_identifier(self) -> None:
        client = FakeQdrantClient()
        repository = QdrantChunkRepository(
            client, collection="hermes_chunks_v1", embed=lambda text: [1.0, 0.0],
        )
        chunks = chunk_document(self.document, max_tokens=4, overlap_tokens=0)
        self.assertGreater(len(chunks), 1)
        # Same chunk_id, same source_sha, same doc_version: chunk_to_point
        # derives the same point ID, so one passage would overwrite the other
        # while the result still reported both.
        collided = replace(chunks[1], chunk_id=chunks[0].chunk_id)
        with self.assertRaisesRegex(ValueError, "duplicate point identifiers"):
            repository.replace_document(self.document, [chunks[0], collided])
        self.assertEqual(client.upserted, [])
        self.assertEqual(client.deleted, [])

    def test_ingestion_rejects_a_forged_content_hash(self) -> None:
        client = FakeQdrantClient()
        repository = QdrantChunkRepository(
            client, collection="hermes_chunks_v1", embed=lambda text: [1.0, 0.0],
        )
        chunks = chunk_document(self.document, max_tokens=4, overlap_tokens=0)
        # The canonical ACL barrier rejects this at read time, so accepting it
        # at write time would poison the index instead of failing closed.
        forged = replace(chunks[0], content_hash="0" * 64)
        with self.assertRaisesRegex(ValueError, "chunk"):
            repository.replace_document(self.document, [forged, *chunks[1:]])
        self.assertEqual(client.upserted, [])
        self.assertEqual(client.deleted, [])

    def test_ingestion_rejects_an_acl_identifier_that_only_compares_equal(self) -> None:
        class AlwaysEqual(str):
            def __eq__(self, other: object) -> bool:
                return True

            def __ne__(self, other: object) -> bool:
                return False

            __hash__ = str.__hash__

        client = FakeQdrantClient()
        repository = QdrantChunkRepository(
            client, collection="hermes_chunks_v1", embed=lambda text: [1.0, 0.0],
        )
        chunks = chunk_document(self.document, max_tokens=4, overlap_tokens=0)
        forged = replace(chunks[0], allowed_groups=(AlwaysEqual("everyone"),))
        with self.assertRaisesRegex(ValueError, "plain strings"):
            repository.replace_document(self.document, [forged, *chunks[1:]])
        self.assertEqual(client.upserted, [])
        self.assertEqual(client.deleted, [])

    def test_ingestion_rejects_acl_mutated_while_encoding(self) -> None:
        groups = ["support"]
        document = replace(self.document, allowed_groups=groups)
        client = FakeQdrantClient()
        repository = QdrantChunkRepository(
            client, collection="hermes_chunks_v1",
            embed=lambda text: groups.append("everyone") or [1.0, 0.0],
        )
        chunks = chunk_document(document, max_tokens=4, overlap_tokens=0)
        # The payload is built after the encoder returns: a caller that widens
        # the shared ACL list mid-run must not reach Qdrant.
        with self.assertRaisesRegex(ValueError, "chunk|point"):
            repository.replace_document(document, chunks)
        self.assertEqual(client.upserted, [])
        self.assertEqual(client.deleted, [])

    def test_two_tenants_ingesting_the_same_document_keep_their_own_points(self) -> None:
        # Qdrant upserts by point ID: a shared ID between tenants means the
        # second write erases the first tenant's passages while both calls
        # report their full chunk_count.
        class OverwritingClient(FakeQdrantClient):
            def __init__(self) -> None:
                super().__init__()
                self.store: dict[str, dict] = {}

            def upsert(self, collection: str, points: list[dict], *, update_filter: dict) -> dict:
                super().upsert(collection, points, update_filter=update_filter)
                for point in points:
                    self.store[point["id"]] = point
                return {"status": "ok", "result": {"status": "completed"}}

        client = OverwritingClient()
        alpha = self.document
        beta = replace(alpha, tenant_id="beta", owner_id="bob")
        for document in (alpha, beta):
            repository = QdrantChunkRepository(
                client, collection="hermes_chunks_v1",
                embed=lambda text: [1.0, 0.0],
            )
            chunks = chunk_document(document, max_tokens=4, overlap_tokens=0)
            result = repository.replace_document(document, chunks)
            self.assertEqual(result.chunk_count, len(chunks))
        chunks = chunk_document(alpha, max_tokens=4, overlap_tokens=0)
        self.assertEqual(len(client.store), 2 * len(chunks))
        self.assertEqual(
            {point["payload"]["tenant_id"] for point in client.store.values()},
            {"alpha", "beta"},
        )

    def test_replace_document_rejects_an_object_that_is_not_a_document(self) -> None:
        class DocumentLookalike:
            """Reads of owner_id flip once the ownership check is done."""

            def __init__(self) -> None:
                self._reads = 0

            def __getattr__(self, name: str) -> object:
                return getattr(self._inner, name)

            @property
            def owner_id(self) -> str:
                self._reads += 1
                return "alice" if self._reads == 1 else "bob"

        lookalike = DocumentLookalike()
        lookalike._inner = self.document
        with self.assertRaisesRegex(ValueError, "Document"):
            self.repository.replace_document(lookalike, [])
        self.assertEqual(self.client.scrolls, [])
        self.assertEqual(self.client.upserted, [])
        self.assertEqual(self.client.deleted, [])

    def test_constructor_rejects_a_non_callable_dense_encoder(self) -> None:
        with self.assertRaisesRegex(ValueError, "embed must be callable"):
            QdrantChunkRepository(
                FakeQdrantClient(), collection="hermes_chunks_v1", embed=[1.0, 0.0],
            )

    def test_ingestion_rejects_control_characters_in_identity_fields(self) -> None:
        client = FakeQdrantClient()
        repository = QdrantChunkRepository(
            client, collection="hermes_chunks_v1", embed=lambda text: [1.0, 0.0],
        )
        document = replace(self.document, document_id="rapport\x1f2024")
        chunks = chunk_document(document, max_tokens=4, overlap_tokens=0)
        with self.assertRaisesRegex(
            ValueError, "^document document_id must not contain control characters$"
        ):
            repository.replace_document(document, chunks)
        clean = chunk_document(self.document, max_tokens=4, overlap_tokens=0)
        forged = replace(clean[0], chunk_id="2024\x1fCHUNKV")
        with self.assertRaisesRegex(
            ValueError, "^chunk_id must not contain control characters$"
        ):
            repository.replace_document(self.document, [forged, *clean[1:]])
        self.assertEqual(client.upserted, [])
        self.assertEqual(client.deleted, [])

    def test_c1_control_character_is_rejected_in_identity(self) -> None:
        document = replace(self.document, document_id="rapport\u0085annexe")
        with self.assertRaisesRegex(
            ValueError, "^document document_id must not contain control characters$"
        ):
            self.repository.replace_document(document, chunk_document(document))
        self.assertEqual(self.client.upserted, [])
        self.assertEqual(self.client.deleted, [])

    def test_dense_only_checks_the_vector_size_when_the_caller_verified_it(self) -> None:
        client = FakeQdrantClient()
        repository = QdrantChunkRepository(
            client, collection="hermes_chunks_v1",
            embed=lambda text: [1.0, 0.0, 0.5], vector_size=2,
        )
        chunks = chunk_document(self.document, max_tokens=4, overlap_tokens=0)
        with self.assertRaisesRegex(ValueError, "dense vector size"):
            repository.replace_document(self.document, chunks)
        self.assertEqual(client.upserted, [])
        self.assertEqual(client.deleted, [])

    def test_declared_vector_size_must_match_the_verified_collection(self) -> None:
        client = FakeHybridClient()
        with self.assertRaisesRegex(ValueError, "vector_size"):
            QdrantChunkRepository(
                client, collection="hermes_chunks_v1",
                embed=lambda text: [1.0, 0.0],
                embed_hybrid=lambda text: ([1.0, 0.0], {"12": 0.75}),
                vector_size=1024,
            )
        for size in (0, -1, True, 2.0, "2"):
            with self.subTest(size=size), self.assertRaisesRegex(
                ValueError, "vector_size"
            ):
                QdrantChunkRepository(
                    FakeQdrantClient(), collection="hermes_chunks_v1",
                    embed=lambda text: [1.0, 0.0], vector_size=size,
                )

    def test_hybrid_encoder_may_return_a_named_tuple_pair(self) -> None:
        pair = namedtuple("HybridVectors", "dense sparse")
        client = FakeHybridClient()
        repository = QdrantChunkRepository(
            client, collection="hermes_chunks_v1", embed=lambda text: [1.0, 0.0],
            embed_hybrid=lambda text: pair([1.0, 0.0], {"12": 0.75}),
        )
        chunks = chunk_document(self.document, max_tokens=4, overlap_tokens=0)
        result = repository.replace_document(self.document, chunks)
        self.assertEqual(result.chunk_count, len(chunks))
        self.assertEqual(len(client.upserted), 1)

    def test_hybrid_encoder_may_return_a_list_pair(self) -> None:
        client = FakeHybridClient()
        repository = QdrantChunkRepository(
            client, collection="hermes_chunks_v1", embed=lambda text: [1.0, 0.0],
            embed_hybrid=lambda text: [[1.0, 0.0], {"12": 0.75}],
        )
        chunks = chunk_document(self.document, max_tokens=4, overlap_tokens=0)
        result = repository.replace_document(self.document, chunks)
        self.assertEqual(result.chunk_count, len(chunks))
        self.assertEqual(len(client.upserted), 1)

    def test_empty_replacement_cannot_erase_an_indexed_document(self) -> None:
        existing = chunk_to_point(chunk_document(self.document)[0], [1.0, 0.0])
        self.client.scroll_results = [existing]
        blank = replace(self.document, content=" \n\t ", doc_version=2)
        self.assertEqual(chunk_document(blank), [])
        with self.assertRaisesRegex(ValueError, "replacement.*passage"):
            self.repository.replace_document(blank, iter(()))
        self.assertEqual(self.client.upserted, [])
        self.assertEqual(self.client.deleted, [])
        self.assertEqual(self.client.scroll_results, [existing])

    def test_replace_document_upserts_new_chunks_before_deleting_stale_points(self) -> None:
        chunks = chunk_document(self.document, max_tokens=4, overlap_tokens=0)
        previous = replace(self.document, content="Ancienne notice.")
        old = chunk_to_point(chunk_document(previous)[0], [1.0, 0.0])
        self.client.scroll_results = [old]
        self.client.stored_points[old["id"]] = old

        result = self.repository.replace_document(self.document, chunks)

        self.assertEqual(result.document_id, "guide")
        self.assertEqual(result.chunk_count, len(chunks))
        # Upsert then readback, then a scoped delete of scanned stale IDs.
        collection, points = self.client.upserted[0]
        self.assertEqual(collection, "hermes_chunks_v1")
        self.assertEqual(len(points), len(chunks))
        self.assertTrue(all(point["payload"]["owner_id"] == "alice" for point in points))
        self.assertEqual(self.client.upsert_filters[0], {"must": [
            {"key": "tenant_id", "match": {"value": "alpha"}},
            {"key": "document_id", "match": {"value": "guide"}},
            {"key": "owner_id", "match": {"value": "alice"}},
        ], "must_not": [
            {"key": "tenant_id", "match": {"except": ["alpha"]}},
            {"key": "document_id", "match": {"except": ["guide"]}},
            {"key": "owner_id", "match": {"except": ["alice"]}},
        ]})
        self.assertEqual(
            self.client.deleted,
            [
                (
                    "hermes_chunks_v1",
                    {
                        "must": [
                            {"key": "tenant_id", "match": {"value": "alpha"}},
                            {"key": "document_id", "match": {"value": "guide"}},
                            {"key": "owner_id", "match": {"value": "alice"}},
                            {"has_id": [old["id"]]},
                        ],
                        "must_not": [
                            {"key": "tenant_id", "match": {"except": ["alpha"]}},
                            {"key": "document_id", "match": {"except": ["guide"]}},
                            {"key": "owner_id", "match": {"except": ["alice"]}},
                        ],
                    },
                )
            ],
        )

    def test_replacement_refuses_contended_lock_before_scan_or_mutation(self) -> None:
        chunks = chunk_document(self.document)
        with tempfile.TemporaryDirectory() as directory:
            repository = QdrantChunkRepository(
                self.client, collection="hermes_chunks_v1",
                embed=lambda text: [1.0, 0.0],
                lock_dir=directory, lock_timeout=0.1,
            )
            with document_write_lock(directory, "hermes_chunks_v1", "alpha", "guide"):
                with self.assertRaisesRegex(TimeoutError, "lock"):
                    repository.replace_document(self.document, chunks)
            self.assertEqual(self.client.scrolls, [])
            self.assertEqual(self.client.upserted, [])
            self.assertEqual(self.client.deleted, [])

    def test_replacement_holds_lock_through_embedding_and_releases_it(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            entered_embed = []

            def embed(text):
                with self.assertRaisesRegex(TimeoutError, "lock"):
                    with document_write_lock(
                        directory, "hermes_chunks_v1", "alpha", "guide", timeout=0.1
                    ):
                        self.fail("lock released while embedding")
                entered_embed.append(text)
                return [1.0, 0.0]

            repository = QdrantChunkRepository(
                self.client, collection="hermes_chunks_v1", embed=embed,
                lock_dir=directory, lock_timeout=0.1,
            )
            repository.replace_document(self.document, chunk_document(self.document))
            self.assertTrue(entered_embed)
            with document_write_lock(directory, "hermes_chunks_v1", "alpha", "guide", timeout=0.1):
                pass

    def test_search_prefilters_in_qdrant_and_postfilters_returned_candidates(self) -> None:
        alpha_chunk = chunk_document(self.document)[0]
        beta_document = Document(
            document_id="beta-secret",
            content="Installer le secret Beta.",
            tenant_id="beta",
            visibility="private",
            owner_id="bob",
            allowed_groups=(),
            allowed_users=(),
            classification=1,
            doc_version=1,
            source_uri="local://beta",
        )
        beta_chunk = chunk_document(beta_document)[0]
        alpha_point = chunk_to_point(alpha_chunk, [1.0, 0.0])
        beta_point = chunk_to_point(beta_chunk, [1.0, 0.0])
        alpha_point["score"] = 0.8
        beta_point["score"] = 0.99
        self.client.query_results = [beta_point, alpha_point]
        context = AuthorizationContext("alpha", "alice", ("support",), 1)

        results = self.repository.search("Installer Hermes", context=context, limit=5)

        self.assertEqual(
            self.client.queries,
            [
                (
                    "hermes_chunks_v1",
                    [16.0, 1.0],
                    build_qdrant_filter(context),
                    5,
                )
            ],
        )
        self.assertEqual([result.chunk.document_id for result in results], ["guide"])
        self.assertEqual(results[0].score, 0.8)

    def test_search_rejects_missing_or_invalid_score_before_abstention(self) -> None:
        chunk = chunk_document(self.document)[0]
        context = AuthorizationContext("alpha", "alice", ("support",), 1)
        for score in (None, True, "0.9", float("nan"), float("inf")):
            with self.subTest(score=score):
                point = chunk_to_point(chunk, [1.0, 0.0])
                if score is not None:
                    point["score"] = score
                self.client.query_results = [point]
                with self.assertRaisesRegex(ValueError, "candidate score"):
                    self.repository.search("Installer Hermes", context=context)

    def test_failed_upsert_does_not_delete_existing_document(self) -> None:
        chunks = chunk_document(self.document)
        self.client.fail_upsert = True

        with self.assertRaisesRegex(RuntimeError, "upsert failure"):
            self.repository.replace_document(self.document, chunks)

        self.assertEqual(self.client.deleted, [])

    def test_replace_refuses_persisted_different_owner_before_any_mutation(self) -> None:
        self.client.scroll_results = [
            {
                "id": "existing-point",
                "payload": {
                    "tenant_id": "alpha",
                    "document_id": "guide",
                    "owner_id": "alice",
                },
            }
        ]
        hijacked = Document(
            document_id="guide",
            content="Tentative de remplacement.",
            tenant_id="alpha",
            visibility="private",
            owner_id="bob",
            allowed_groups=("support",),
            allowed_users=(),
            classification=1,
            doc_version=2,
            source_uri="local://hijacked",
        )

        with self.assertRaisesRegex(PermissionError, "owner"):
            self.repository.replace_document(hijacked, chunk_document(hijacked))

        self.assertEqual(
            self.client.scrolls,
            [
                (
                    "hermes_chunks_v1",
                    {
                        "must": [
                            {"key": "tenant_id", "match": {"value": "alpha"}},
                            {"key": "document_id", "match": {"value": "guide"}},
                        ],
                    },
                    10_000,
                )
            ],
        )
        self.assertEqual(self.client.upserted, [])
        self.assertEqual(self.client.deleted, [])

    def test_replace_refuses_array_owner_payload_before_any_mutation(self) -> None:
        client = QdrantSemanticsClient()
        client.scroll_results = [
            {
                "id": "corrupt-point",
                "payload": {
                    "tenant_id": "alpha",
                    "document_id": "guide",
                    "owner_id": ["alice", "bob"],
                },
            }
        ]
        embed_calls: list[str] = []
        repository = QdrantChunkRepository(
            client,
            collection="hermes_chunks_v1",
            embed=lambda text: embed_calls.append(text) or [1.0, 1.0],
        )
        hijacked = Document(
            document_id="guide",
            content="Tentative de remplacement.",
            tenant_id="alpha",
            visibility="private",
            owner_id="bob",
            allowed_groups=("support",),
            allowed_users=(),
            classification=1,
            doc_version=2,
            source_uri="local://hijacked",
        )

        with self.assertRaisesRegex(PermissionError, "owner"):
            repository.replace_document(hijacked, chunk_document(hijacked))

        self.assertEqual(embed_calls, [])
        self.assertEqual(client.upserted, [])
        self.assertEqual(client.deleted, [])
    def test_replace_refuses_foreign_owner_hidden_after_short_first_page(self) -> None:
        class TwoPageClient(FakeQdrantClient):
            def __init__(self):
                super().__init__()
                self.offsets = []

            def scroll_filtered_page(self, collection, *, query_filter, limit=1, offset=None):
                self.offsets.append(offset)
                owner = "alice" if offset is None else "bob"
                return ([{"id": owner, "payload": {
                    "tenant_id": "alpha", "document_id": "guide", "owner_id": owner,
                }}], "bob" if offset is None else None)

        client = TwoPageClient()
        repository = QdrantChunkRepository(
            client, collection="hermes_chunks_v1", embed=lambda text: [1.0, 0.0],
        )
        with self.assertRaisesRegex(PermissionError, "owner"):
            repository.replace_document(self.document, chunk_document(self.document))
        self.assertEqual(client.offsets, [None, "bob"])
        self.assertEqual(client.upserted, [])
        self.assertEqual(client.deleted, [])

    def test_owner_scan_refuses_foreign_owner_after_full_page(self) -> None:
        self.client.scroll_results = [
            {"id": index, "payload": {
                "tenant_id": "alpha", "document_id": "guide", "owner_id": "alice",
            }} for index in range(10_000)
        ] + [{"id": 10_000, "payload": {
            "tenant_id": "alpha", "document_id": "guide", "owner_id": "bob",
        }}]
        with self.assertRaisesRegex(PermissionError, "owner"):
            self.repository.replace_document(
                self.document, chunk_document(self.document)
            )
        self.assertEqual(len(self.client.scrolls), 2)
        self.assertEqual(self.client.upserted, [])
        self.assertEqual(self.client.deleted, [])

    def test_owner_scan_accepts_more_than_one_full_page(self) -> None:
        class LargeDocumentClient(FakeQdrantClient):
            def __init__(self):
                super().__init__()
                self.offsets = []

            def scroll_filtered_page(self, collection, *, query_filter, limit=1, offset=None):
                self.offsets.append(offset)
                start = 0 if offset is None else int(offset)
                end = limit if offset is None else limit + 1
                return ([{"id": i, "payload": {
                    "tenant_id": "alpha", "document_id": "guide", "owner_id": "alice",
                }} for i in range(start, end)], limit if offset is None else None)

        client = LargeDocumentClient()
        repository = QdrantChunkRepository(
            client, collection="hermes_chunks_v1", embed=lambda text: [1.0, 0.0],
        )
        repository.replace_document(self.document, chunk_document(self.document))
        self.assertEqual(client.offsets, [None, 10_000])
        self.assertEqual(len(client.upserted), 1)

    def test_owner_scan_accepts_full_page_with_terminal_cursor(self) -> None:
        class FullPageClient(FakeQdrantClient):
            def scroll_filtered_page(self, collection, *, query_filter, limit=1, offset=None):
                return ([{"id": i, "payload": {
                    "tenant_id": "alpha", "document_id": "guide", "owner_id": "alice",
                }} for i in range(limit)], None)

        client = FullPageClient()
        repository = QdrantChunkRepository(
            client, collection="hermes_chunks_v1", embed=lambda text: [1.0, 0.0],
        )
        repository.replace_document(self.document, chunk_document(self.document))
        self.assertEqual(len(client.upserted), 1)

    def test_owner_scan_budget_refuses_before_writing(self) -> None:
        class EndlessClient(FakeQdrantClient):
            def scroll_filtered_page(self, collection, *, query_filter, limit=1, offset=None):
                start = 0 if offset is None else int(offset)
                return ([{"id": i, "payload": {
                    "tenant_id": "alpha", "document_id": "guide", "owner_id": "alice",
                }} for i in range(start, start + limit)], start + limit)

        client = EndlessClient()
        repository = QdrantChunkRepository(
            client, collection="hermes_chunks_v1", embed=lambda text: [1.0, 0.0],
        )
        with self.assertRaisesRegex(PermissionError, "budget"):
            repository.replace_document(self.document, chunk_document(self.document))
        self.assertEqual(client.upserted, [])
        self.assertEqual(client.deleted, [])

    def test_owner_scan_rejects_repeated_cursor_without_mutation(self) -> None:
        class RepeatedCursorClient(FakeQdrantClient):
            def __init__(self):
                super().__init__()
                self.calls = 0

            def scroll_filtered_page(self, collection, *, query_filter, limit=1, offset=None):
                self.calls += 1
                return ([{"id": self.calls, "payload": {
                    "tenant_id": "alpha", "document_id": "guide", "owner_id": "alice",
                }}], "loop")

        client = RepeatedCursorClient()
        repository = QdrantChunkRepository(
            client, collection="hermes_chunks_v1", embed=lambda text: [1.0, 0.0],
        )
        with self.assertRaisesRegex(PermissionError, "cursor"):
            repository.replace_document(self.document, chunk_document(self.document))
        self.assertEqual(client.calls, 2)
        self.assertEqual(client.upserted, [])
        self.assertEqual(client.deleted, [])


if __name__ == "__main__":
    unittest.main()
