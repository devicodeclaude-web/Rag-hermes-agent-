"""Opt-in provision-time receipt candidate: no automatic operator approval."""
import hashlib
import json
import unittest
from uuid import UUID

from rag_hermes.collection_generation import match_operator_generation_receipt
from rag_hermes.qdrant_provision import QdrantProvisionError, provision_new_generation_collection
from tests.test_qdrant_provision import SPECIFICATION, StatefulFakeClient


class GenerationClient(StatefulFakeClient):
    base_url = "https://qdrant.example"

    def __init__(self):
        super().__init__()
        self.generation = None
        self.reported_generation = None
        self.create_result = True
        self.index_status = "completed"
        self.collection_status = "green"
        self.optimizer_status = "ok"
        self.degrade_on_second_list = False
        self.replace_generation_on_second_list = False
        self.list_count = 0

    def create_collection(self, collection, *, vector_size, distance="Cosine",
                          sparse=False, generation_uuid=None):
        if generation_uuid is None:
            raise AssertionError("generation must be supplied at creation")
        super().create_collection(collection, vector_size=vector_size,
                                  distance=distance, sparse=sparse)
        self.generation = generation_uuid
        return {"status": "ok", "result": self.create_result}

    def list_collections(self):
        self.calls.append(("list",))
        self.list_count += 1
        if self.degrade_on_second_list and self.list_count == 2:
            self.collection_status = "yellow"
        if self.replace_generation_on_second_list and self.list_count == 2:
            self.reported_generation = "d9ae70d3-d293-48f1-98a0-a6a394a4b5d3"
        return ("physical",) if self.exists else ()

    def create_payload_index(self, collection, field_name, field_schema):
        super().create_payload_index(collection, field_name, field_schema)
        return {"status": "ok", "result": {"status": self.index_status}}

    def get_collection(self, collection):
        info = super().get_collection(collection)
        info["status"] = self.collection_status
        info["optimizer_status"] = self.optimizer_status
        info["config"]["metadata"] = {
            "hermes_generation_uuid": self.reported_generation or self.generation,
        }
        return info


class GenerationProvisionTests(unittest.TestCase):
    def setUp(self):
        self.client = GenerationClient()

    def test_new_collection_emits_candidate_only_after_ready_and_generation_observed(self):
        candidate = provision_new_generation_collection(
            self.client, collection="physical", vector_size=4,
            specification=SPECIFICATION,
        )
        receipt = json.loads(candidate.receipt_bytes)
        self.assertEqual(receipt["receipt_version"], 1)
        self.assertEqual(receipt["qdrant_origin"], self.client.base_url)
        self.assertEqual(receipt["collection"], "physical")
        self.assertEqual(receipt["generation_uuid"], self.client.generation)
        self.assertEqual(UUID(self.client.generation).version, 4)
        self.assertEqual(candidate.receipt_sha256,
                         hashlib.sha256(candidate.receipt_bytes).hexdigest())
        self.assertNotIn(candidate.receipt_bytes.decode(), repr(candidate))
        create = next(i for i, call in enumerate(self.client.calls)
                      if call[0] == "create_collection")
        indexes = [i for i, call in enumerate(self.client.calls) if call[0] == "create_index"]
        first_ready_read = next(i for i, call in enumerate(self.client.calls)
                                if call[0] == "get_collection" and i > max(indexes))
        self.assertLess(create, min(indexes))
        self.assertLess(max(indexes), first_ready_read)
        # This checks the producer/verifier contract, NOT independent custody.
        intent = {"qdrant_origin": self.client.base_url,
                  "collection": "physical", "generation_uuid": self.client.generation,
                  "operator_receipt_sha256": candidate.receipt_sha256}
        observed = match_operator_generation_receipt(
            self.client, candidate.receipt_bytes,
            approved_sha256=candidate.receipt_sha256, intent_generation=intent,
        )
        self.assertEqual(observed.generation, self.client.generation)

    def test_control_character_collection_is_rejected_before_creation(self):
        with self.assertRaisesRegex(ValueError, "physical collection"):
            provision_new_generation_collection(
                self.client, collection="phy\nsical", vector_size=4,
                specification=SPECIFICATION,
            )
        self.assertEqual(self.client.calls, [])

    def test_receipt_too_large_to_verify_is_rejected_before_creation(self):
        with self.assertRaisesRegex(ValueError, "physical collection"):
            provision_new_generation_collection(
                self.client, collection="c" * 5000, vector_size=4,
                specification=SPECIFICATION,
            )
        self.assertEqual(self.client.calls, [])

    def test_existing_collection_refused_without_retroactive_candidate(self):
        self.client.exists = True
        with self.assertRaisesRegex(QdrantProvisionError, "existing collection"):
            provision_new_generation_collection(
                self.client, collection="physical", vector_size=4,
                specification=SPECIFICATION,
            )
        self.assertEqual(self.client.calls, [("exists", "physical")])

    def test_creation_reply_unknown_does_not_emit_candidate_or_rollback(self):
        self.client.create_result = False
        with self.assertRaisesRegex(QdrantProvisionError, "unconfirmed"):
            provision_new_generation_collection(
                self.client, collection="physical", vector_size=4,
                specification=SPECIFICATION,
            )
        self.assertTrue(self.client.exists)  # result may have been applied
        self.assertEqual([c[0] for c in self.client.calls], ["exists", "create_collection"])

    def test_acknowledged_index_does_not_emit_candidate_even_if_schema_appears(self):
        self.client.index_status = "acknowledged"
        with self.assertRaisesRegex(QdrantProvisionError, "index.*unconfirmed"):
            provision_new_generation_collection(
                self.client, collection="physical", vector_size=4,
                specification=SPECIFICATION,
            )
        self.assertTrue(self.client.exists)
        self.assertEqual(sum(c[0] == "create_index" for c in self.client.calls), 1)
        self.assertEqual(self.client.calls.count(("list",)), 1)

    def test_degraded_collection_or_optimizer_does_not_emit_candidate(self):
        for status, optimizer in (("yellow", "ok"), ("green", "error")):
            with self.subTest(status=status, optimizer=optimizer):
                self.client = GenerationClient()
                self.client.collection_status = status
                self.client.optimizer_status = optimizer
                with self.assertRaisesRegex(QdrantProvisionError, "health is unconfirmed"):
                    provision_new_generation_collection(
                        self.client, collection="physical", vector_size=4,
                        specification=SPECIFICATION,
                    )
                self.assertTrue(self.client.exists)
                self.assertEqual(self.client.calls.count(("list",)), 1)

    def test_health_changed_on_final_identity_observation_refuses_candidate(self):
        self.client.degrade_on_second_list = True
        with self.assertRaisesRegex(QdrantProvisionError, "health is unconfirmed"):
            provision_new_generation_collection(
                self.client, collection="physical", vector_size=4,
                specification=SPECIFICATION,
            )
        self.assertEqual(self.client.list_count, 2)
        self.assertTrue(self.client.exists)

    def test_generation_changed_on_final_identity_observation_refuses_candidate(self):
        self.client.replace_generation_on_second_list = True
        with self.assertRaisesRegex(QdrantProvisionError, "generation is unconfirmed"):
            provision_new_generation_collection(
                self.client, collection="physical", vector_size=4,
                specification=SPECIFICATION,
            )
        self.assertEqual(self.client.list_count, 2)
        self.assertTrue(self.client.exists)

    def test_deleted_after_first_create_must_not_be_created_a_second_time(self):
        def vanished(collection):
            self.client.calls.append(("exists", collection))
            return False
        self.client.collection_exists = vanished
        with self.assertRaisesRegex(QdrantProvisionError, "disappeared"):
            provision_new_generation_collection(
                self.client, collection="physical", vector_size=4,
                specification=SPECIFICATION,
            )
        self.assertEqual(sum(call[0] == "create_collection" for call in self.client.calls), 1)

    def test_generation_changed_after_create_refuses_candidate_without_rollback(self):
        self.client.reported_generation = "d9ae70d3-d293-48f1-98a0-a6a394a4b5d3"
        with self.assertRaisesRegex(QdrantProvisionError, "generation is unconfirmed"):
            provision_new_generation_collection(
                self.client, collection="physical", vector_size=4,
                specification=SPECIFICATION,
            )
        self.assertTrue(self.client.exists)
        self.assertFalse(any(call[0] == "create_index" for call in self.client.calls))
        self.assertIn(("list",), self.client.calls)
