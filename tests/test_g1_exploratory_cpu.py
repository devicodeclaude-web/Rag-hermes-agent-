"""Synthetic CPU only; no real snapshot, dataset write or Qdrant process."""
import copy
import unittest

from rag_hermes.qdrant_store import chunk_to_point
from test_g1_qdrant_restore import FakeQdrant, producer
from scripts.g1_exploratory_cpu import qualify_observed


class ExploratoryCpuTests(unittest.TestCase):
    def setUp(self):
        self.chunks = producer()
        client = FakeQdrant(self.chunks)
        self.metadata = client.metadata
        self.points = [{"id": p["id"], "payload": p["payload"]} for p in client.points]
        self.vectors = [{"id": p["id"], "vector": p["vector"]} for p in client.points]

    def qualify(self, **changes):
        args = dict(chunks=self.chunks, observed_points=self.points,
                    vectors=self.vectors, metadata=self.metadata,
                    exact_count=4, expected_count=4, expected_documents=2)
        return qualify_observed(**(args | changes))

    def test_exact_payload_and_vectors_yield_exploratory_not_historical(self):
        result = self.qualify()
        self.assertEqual(result["verdict"], "EXPLORATORY_ONLY")
        self.assertEqual(result["historical_g_r11"], "BLOCKED")
        self.assertFalse(result["vector_identity_verified"])
        self.assertFalse(result["g1_quality_verified"])
        self.assertEqual(result["points"], 4)
        self.assertEqual(result["documents"], 2)
        self.assertEqual(result["sparse_points"], 4)
        self.assertEqual(result["dense_only_points"], 0)

    def test_payload_and_identity_tampering_refused(self):
        points = copy.deepcopy(self.points)
        points[0]["payload"]["owner_id"] = "forged"
        with self.assertRaises(ValueError):
            self.qualify(observed_points=points)
        with self.assertRaises(ValueError):
            self.qualify(observed_points=self.points[:-1])
        with self.assertRaises(ValueError):
            self.qualify(observed_points=self.points + self.points[:1])
        with self.assertRaises(ValueError):
            self.qualify(exact_count=0)

    def test_vector_inventory_must_match_ids(self):
        for vectors in (self.vectors[:-1], self.vectors + self.vectors[:1],
                        [{"id": "forged", "vector": self.vectors[0]["vector"]}] + self.vectors[1:]):
            with self.subTest(vectors=len(vectors)), self.assertRaises(ValueError):
                self.qualify(vectors=vectors)

    def test_invalid_dense_refused(self):
        for bad in ([1.0] * 1023, [0.0] * 1024,
                    [float("nan")] + [1.0] * 1023,
                    [float("inf")] + [1.0] * 1023,
                    [True] + [1.0] * 1023):
            vectors = copy.deepcopy(self.vectors)
            vectors[0]["vector"]["dense"] = bad
            with self.subTest(first=bad[0], size=len(bad)), self.assertRaises(ValueError):
                self.qualify(vectors=vectors)

    def test_invalid_dense_tail_and_middle_refused(self):
        for position in (1, 512, 1023):
            for invalid in (float("nan"), float("inf"), True, 1e100):
                vectors = copy.deepcopy(self.vectors)
                vectors[0]["vector"]["dense"][position] = invalid
                with self.subTest(position=position, invalid=invalid), self.assertRaises(ValueError):
                    self.qualify(vectors=vectors)

    def test_invalid_sparse_refused_but_dense_only_reported(self):
        for bad in ({"indices": [42, 42], "values": [1.0, 1.0]},
                    {"indices": [-1], "values": [1.0]},
                    {"indices": [42], "values": [float("nan")]},
                    {"indices": [42], "values": [0.0]},
                    {"indices": [42], "values": []}):
            vectors = copy.deepcopy(self.vectors)
            vectors[0]["vector"]["sparse"] = bad
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.qualify(vectors=vectors)
        vectors = copy.deepcopy(self.vectors)
        del vectors[0]["vector"]["sparse"]
        result = self.qualify(vectors=vectors)
        self.assertEqual(result["sparse_points"], 3)
        self.assertEqual(result["dense_only_points"], 1)
        for point in vectors:
            point["vector"].pop("sparse", None)
        with self.assertRaisesRegex(ValueError, "no sparse vectors at all"):
            self.qualify(vectors=vectors)

    def test_vector_schema_mismatch_refused(self):
        for change in (lambda m: m["config"]["params"]["vectors"].update(extra={"size": 1024}),
                       lambda m: m["config"]["params"]["sparse_vectors"].clear(),
                       lambda m: m["config"]["params"]["vectors"]["dense"].update(size=512),
                       lambda m: m["payload_schema"]["tenant_id"]["params"].update(is_tenant=False),
                       lambda m: m["payload_schema"].update(extra={"data_type":"keyword","params":{}})):
            metadata = copy.deepcopy(self.metadata)
            change(metadata)
            with self.assertRaises(ValueError):
                self.qualify(metadata=metadata)

    def test_reconstructed_digest_is_not_accepted_as_historical_input(self):
        with self.assertRaises(TypeError):
            self.qualify(historical_sha256="1bc022a3d07e7ce2273e087c8df79d8f41dab005174d6f7ada4c3e979d5d5849")

if __name__ == "__main__":
    unittest.main()
