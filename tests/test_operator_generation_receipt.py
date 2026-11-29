"""A separately approved receipt can bind a provisioned collection, not prove its custody."""
import hashlib
import json
import unittest

from rag_hermes.collection_generation import match_operator_generation_receipt

GENERATION = "a8dd7c86-e3e5-48d8-94e2-e27e86d84886"
ORIGIN = "https://qdrant.example"
COLLECTION = "physical"
# Fixed fixture pin: simulates a separately retained operator digest. This
# test cannot prove custody or that any real receipt existed at provisioning.
APPROVED_FIXTURE_SHA256 = "0886905a00392a8c51abf47d577d87d8d945dd1ae84c421f3597d1080071416e"


class ReadOnlyClient:
    base_url = ORIGIN

    def __init__(self):
        self.calls = []
        self.generation = GENERATION

    def list_collections(self):
        self.calls.append("list")
        return (COLLECTION,)

    def get_collection(self, collection):
        self.calls.append(("get", collection))
        return {"config": {"metadata": {"hermes_generation_uuid": self.generation}}}


class OperatorGenerationReceiptTests(unittest.TestCase):
    def setUp(self):
        self.client = ReadOnlyClient()
        self.receipt = json.dumps({
            "receipt_version": 1, "qdrant_origin": ORIGIN,
            "collection": COLLECTION, "generation_uuid": GENERATION,
        }, sort_keys=True, separators=(",", ":")).encode("utf-8")
        self.approved = APPROVED_FIXTURE_SHA256
        self.intent = {
            "qdrant_origin": ORIGIN, "collection": COLLECTION,
            "generation_uuid": GENERATION, "operator_receipt_sha256": self.approved,
        }

    def test_pinned_fixture_bytes_match_intent_and_live_physical_collection(self):
        observed = match_operator_generation_receipt(
            self.client, self.receipt, approved_sha256=self.approved,
            intent_generation=self.intent,
        )
        self.assertEqual((observed.endpoint, observed.collection, observed.generation),
                         (ORIGIN, COLLECTION, GENERATION))
        self.assertEqual(self.client.calls, ["list", ("get", COLLECTION)])

    def test_ambiguous_duplicate_keys_fail_before_any_qdrant_read(self):
        # A parser that keeps the last value would hide the earlier identity.
        receipt = (b'{"receipt_version":1,"qdrant_origin":"https://other.example",'
                   b'"qdrant_origin":"https://qdrant.example","collection":"physical",'
                   b'"generation_uuid":"' + GENERATION.encode() + b'"}')
        approved = hashlib.sha256(receipt).hexdigest()
        with self.assertRaisesRegex(ValueError, "invalid operator collection receipt"):
            match_operator_generation_receipt(
                self.client, receipt, approved_sha256=approved,
                intent_generation={**self.intent, "operator_receipt_sha256": approved},
            )
        self.assertEqual(self.client.calls, [])

    def test_untrusted_remote_http_origin_is_rejected_before_qdrant_read(self):
        origin = "http://remote.example"
        receipt = self.receipt.replace(ORIGIN.encode(), origin.encode())
        approved = hashlib.sha256(receipt).hexdigest()
        self.client.base_url = origin
        with self.assertRaisesRegex(ValueError, "invalid operator collection receipt"):
            match_operator_generation_receipt(
                self.client, receipt, approved_sha256=approved,
                intent_generation={**self.intent, "qdrant_origin": origin,
                                   "operator_receipt_sha256": approved},
            )
        self.assertEqual(self.client.calls, [])

    def test_invalid_generation_uuid_is_rejected_before_qdrant_read(self):
        invalid = "not-a-generation-uuid"
        receipt = self.receipt.replace(GENERATION.encode(), invalid.encode())
        approved = hashlib.sha256(receipt).hexdigest()
        with self.assertRaisesRegex(ValueError, "invalid operator collection receipt"):
            match_operator_generation_receipt(
                self.client, receipt, approved_sha256=approved,
                intent_generation={**self.intent, "generation_uuid": invalid,
                                   "operator_receipt_sha256": approved},
            )
        self.assertEqual(self.client.calls, [])

    def test_oversized_receipt_is_rejected_even_when_digest_matches(self):
        receipt = self.receipt + b" " * 10000
        approved = hashlib.sha256(receipt).hexdigest()
        with self.assertRaisesRegex(ValueError, "invalid operator collection receipt"):
            match_operator_generation_receipt(
                self.client, receipt, approved_sha256=approved,
                intent_generation={**self.intent, "operator_receipt_sha256": approved},
            )
        self.assertEqual(self.client.calls, [])

    def test_control_character_in_collection_name_is_rejected_without_network(self):
        invalid = "physical\nother"
        receipt = self.receipt.replace(COLLECTION.encode(), json.dumps(invalid)[1:-1].encode())
        approved = hashlib.sha256(receipt).hexdigest()
        self.client.list_collections = lambda: (invalid,)
        with self.assertRaisesRegex(ValueError, "invalid operator collection receipt"):
            match_operator_generation_receipt(
                self.client, receipt, approved_sha256=approved,
                intent_generation={**self.intent, "collection": invalid,
                                   "operator_receipt_sha256": approved},
            )
        self.assertEqual(self.client.calls, [])

    def test_changed_receipt_bytes_are_rejected_against_pinned_digest_without_network(self):
        changed = self.receipt.replace(COLLECTION.encode(), b"substituted")
        with self.assertRaisesRegex(ValueError, "approved collection receipt differs"):
            match_operator_generation_receipt(
                self.client, changed, approved_sha256=self.approved,
                intent_generation=self.intent,
            )
        self.assertEqual(self.client.calls, [])

    def test_intent_digest_must_match_external_pin_before_network(self):
        with self.assertRaisesRegex(ValueError, "differs from original intent"):
            match_operator_generation_receipt(
                self.client, self.receipt, approved_sha256=self.approved,
                intent_generation={**self.intent, "operator_receipt_sha256": "d" * 64},
            )
        self.assertEqual(self.client.calls, [])

    def test_alias_named_in_receipt_is_rejected_as_nonphysical(self):
        alias = "alias"
        receipt = self.receipt.replace(COLLECTION.encode(), alias.encode())
        approved = hashlib.sha256(receipt).hexdigest()
        with self.assertRaisesRegex(ValueError, "physical collection"):
            match_operator_generation_receipt(
                self.client, receipt, approved_sha256=approved,
                intent_generation={**self.intent, "collection": alias,
                                   "operator_receipt_sha256": approved},
            )
        self.assertEqual(self.client.calls, ["list"])

    def test_missing_live_generation_metadata_is_rejected(self):
        self.client.generation = None
        with self.assertRaisesRegex(ValueError, "generation metadata"):
            match_operator_generation_receipt(
                self.client, self.receipt, approved_sha256=self.approved,
                intent_generation=self.intent,
            )
        self.assertEqual(self.client.calls, ["list", ("get", COLLECTION)])

    def test_changed_live_generation_is_rejected(self):
        self.client.generation = "d9ae70d3-d293-48f1-98a0-a6a394a4b5d3"
        with self.assertRaisesRegex(ValueError, "generation mismatch"):
            match_operator_generation_receipt(
                self.client, self.receipt, approved_sha256=self.approved,
                intent_generation=self.intent,
            )
        self.assertEqual(self.client.calls, ["list", ("get", COLLECTION)])
