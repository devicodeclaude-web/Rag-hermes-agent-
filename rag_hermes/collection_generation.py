"""Read-only observation of an operator-provisioned Qdrant generation.

An observation is NOT an original-ingestion receipt, a server-immutable UUID,
or authorization to mutate. It must later match contemporaneous canonical and
external operator evidence under the documented lifecycle exclusion.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import hmac
import json
from typing import Any
from uuid import UUID
from .qdrant_rest import _validate_qdrant_endpoint


@dataclass(frozen=True)
class CollectionGenerationObservation:
    endpoint: str
    collection: str
    generation: str


class CollectionHealthUnavailable(ValueError):
    """A provision-time identity read did not also confirm collection health."""


def observe_collection_generation(
    client: Any, collection: str, *, require_healthy: bool = False,
) -> CollectionGenerationObservation:
    """Refuse aliases and missing/ill-typed metadata before any indexed write."""
    if type(require_healthy) is not bool:
        raise ValueError("require_healthy must be a boolean")
    if type(collection) is not str or not collection:
        raise ValueError("physical collection name required")
    endpoint = getattr(client, "base_url", None)
    if type(endpoint) is not str or not endpoint:
        raise ValueError("Qdrant endpoint is not attested")
    names = client.list_collections()
    if type(names) is not tuple or collection not in names:
        raise ValueError("physical collection is not in Qdrant's collection list")
    info = client.get_collection(collection)
    if require_healthy and (type(info) is not dict or info.get("status") != "green"
                            or info.get("optimizer_status") != "ok"):
        raise CollectionHealthUnavailable("collection health is unconfirmed")
    config = info.get("config") if type(info) is dict else None
    metadata = config.get("metadata") if type(config) is dict else None
    generation = metadata.get("hermes_generation_uuid") if type(metadata) is dict else None
    try:
        valid = (type(generation) is str and str(UUID(generation)) == generation
                 and UUID(generation).version == 4)
    except (ValueError, TypeError, AttributeError):
        valid = False
    if not valid:
        raise ValueError("original collection generation metadata is missing or invalid")
    return CollectionGenerationObservation(endpoint, collection, generation)


def require_matching_generation(
    client: Any, original: CollectionGenerationObservation,
) -> CollectionGenerationObservation:
    """Compare with an externally and historically approved original record.

    This function does not approve that record, its timestamp or lifecycle
    exclusion; callers must obtain that evidence independently of Qdrant.
    """
    if type(original) is not CollectionGenerationObservation:
        raise ValueError("original collection generation receipt is required")
    if getattr(client, "base_url", None) != original.endpoint:
        raise ValueError("collection generation mismatch")
    observed = observe_collection_generation(client, original.collection)
    if observed != original:
        raise ValueError("collection generation mismatch")
    return observed


def match_operator_generation_receipt(
    client: Any, receipt_bytes: bytes, *, approved_sha256: str,
    intent_generation: dict[str, Any],
) -> CollectionGenerationObservation:
    """Match a separately approved provision-time receipt to intent and Qdrant.

    The caller MUST obtain ``approved_sha256`` from operator custody independent
    of the canonical JSONL and Qdrant. This function cannot establish when or
    by whom either input was produced, nor freeze the collection lifecycle.
    It does no writes and never promotes an intent into confirmed ingestion.
    """
    if type(receipt_bytes) is not bytes or type(approved_sha256) is not str:
        raise ValueError("independently approved collection receipt is required")
    if not 0 < len(receipt_bytes) <= 4096:
        raise ValueError("invalid operator collection receipt")
    digest = hashlib.sha256(receipt_bytes).hexdigest()
    if not hmac.compare_digest(digest, approved_sha256):
        raise ValueError("independently approved collection receipt differs")
    def unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate receipt key")
            result[key] = value
        return result
    try:
        receipt = json.loads(receipt_bytes, object_pairs_hook=unique_pairs)
    except (UnicodeDecodeError, ValueError, TypeError):
        raise ValueError("invalid operator collection receipt") from None
    if (type(receipt) is not dict or set(receipt) != {
        "receipt_version", "qdrant_origin", "collection", "generation_uuid",
    } or type(receipt["receipt_version"]) is not int or receipt["receipt_version"] != 1):
        raise ValueError("invalid operator collection receipt")
    expected = {"qdrant_origin": "endpoint", "collection": "collection",
                "generation_uuid": "generation"}
    if (type(intent_generation) is not dict
            or set(intent_generation) != set(expected) | {"operator_receipt_sha256"}
            or intent_generation["operator_receipt_sha256"] != approved_sha256
            or any(type(receipt[key]) is not str or type(intent_generation[key]) is not str
                   or receipt[key] != intent_generation[key] for key in expected)):
        raise ValueError("operator collection receipt differs from original intent")
    try:
        if _validate_qdrant_endpoint(receipt["qdrant_origin"], "") != receipt["qdrant_origin"]:
            raise ValueError("origin normalization")
        collection = receipt["collection"]
        if not collection or any(ord(c) < 32 or 127 <= ord(c) <= 159 for c in collection):
            raise ValueError("invalid collection")
        generation = receipt["generation_uuid"]
        if str(UUID(generation)) != generation or UUID(generation).version != 4:
            raise ValueError("noncanonical generation")
    except (ValueError, AttributeError, TypeError):
        raise ValueError("invalid operator collection receipt") from None
    return require_matching_generation(client, CollectionGenerationObservation(
        receipt["qdrant_origin"], receipt["collection"], receipt["generation_uuid"],
    ))
