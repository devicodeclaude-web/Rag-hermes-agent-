from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
from typing import Any, Protocol
import uuid

from .collection_generation import CollectionHealthUnavailable, observe_collection_generation
from .qdrant_preflight import REQUIRED_PAYLOAD_INDEXES, verify_collection_ready
from .qdrant_rest import _validate_qdrant_endpoint


class QdrantProvisionError(RuntimeError):
    """Existing Qdrant infrastructure is incompatible with the requested spec."""


class ProvisioningClient(Protocol):
    def collection_exists(self, collection: str) -> bool: ...

    def create_collection(
        self, collection: str, *, vector_size: int, distance: str = "Cosine",
        sparse: bool = False, generation_uuid: str | None = None,
    ) -> dict[str, Any]: ...

    def create_payload_index(
        self,
        collection: str,
        field_name: str,
        field_schema: str | dict[str, Any],
    ) -> dict[str, Any]: ...

    def get_collection(self, collection: str) -> dict[str, Any]: ...


@dataclass(frozen=True)
class ProvisionedGenerationCandidate:
    """Bytes to archive and approve OUTSIDE Qdrant and the canonical store.

    A returned candidate is not a receipt in independent operator custody.
    A caller that loses these bytes must not recreate them from today's Qdrant.
    """
    receipt_bytes: bytes = field(repr=False)
    receipt_sha256: str = field(repr=False)


def _validated_indexes(specification: dict[str, Any]) -> list[dict[str, Any]]:
    if not isinstance(specification, dict):
        raise QdrantProvisionError("index specification must be an object")

    required_top_level = {
        "collection",
        "payload_indexes",
        "verified_against",
        "minimum_version_for_is_tenant",
    }
    if set(specification) != required_top_level:
        raise QdrantProvisionError(
            "index specification has missing or unknown top-level properties"
        )
    for field in (
        "collection",
        "verified_against",
        "minimum_version_for_is_tenant",
    ):
        value = specification[field]
        if type(value) is not str or not value.strip():
            raise QdrantProvisionError(
                f"index specification field {field!r} must be a non-empty string"
            )

    indexes = specification["payload_indexes"]
    if not isinstance(indexes, list):
        raise QdrantProvisionError("index specification must contain payload_indexes")

    declared: dict[str, tuple[str, bool, str]] = {}
    for item in indexes:
        if not isinstance(item, dict) or set(item) != {"field_name", "field_schema"}:
            raise QdrantProvisionError(
                "index specification contains a malformed entry or unknown property"
            )
        field_name = item["field_name"]
        if type(field_name) is not str or not field_name or field_name in declared:
            raise QdrantProvisionError(
                "index specification contains an empty, non-string, or duplicate field name"
            )
        field_schema = item["field_schema"]
        if type(field_schema) is str and field_schema:
            data_type, is_tenant, shape = field_schema, False, "string"
        elif isinstance(field_schema, dict):
            if set(field_schema) != {"type", "is_tenant"}:
                raise QdrantProvisionError(
                    f"index specification has invalid properties for {field_name!r}"
                )
            data_type = field_schema["type"]
            is_tenant = field_schema["is_tenant"]
            if type(data_type) is not str or not data_type or type(is_tenant) is not bool:
                raise QdrantProvisionError(
                    f"index specification has invalid schema types for {field_name!r}"
                )
            shape = "object"
        else:
            raise QdrantProvisionError(
                f"index specification has invalid schema for {field_name!r}"
            )
        declared[field_name] = (data_type, is_tenant, shape)

    required = {
        name: (
            definition.data_type,
            definition.is_tenant,
            "object" if definition.is_tenant else "string",
        )
        for name, definition in REQUIRED_PAYLOAD_INDEXES.items()
    }
    if declared != required:
        raise QdrantProvisionError(
            "index specification does not exactly match the required ACL contract"
        )
    return indexes


def provision_collection(
    client: ProvisioningClient,
    *,
    collection: str,
    vector_size: int,
    specification: dict[str, Any],
    sparse: bool = False,
    _require_existing: bool = False,
    _require_index_completion: bool = False,
    _require_absent: bool = False,
) -> dict[str, Any]:
    """Create an absent Qdrant collection and its declared payload indexes."""
    collection = collection.strip()
    if not collection:
        raise ValueError("collection must not be empty")
    if not isinstance(vector_size, int) or isinstance(vector_size, bool) or vector_size < 1:
        raise ValueError("vector_size must be a positive integer")
    if type(sparse) is not bool:
        raise ValueError("sparse must be a boolean")

    indexes = _validated_indexes(specification)

    existing = client.collection_exists(collection)
    if _require_absent and existing:
        raise QdrantProvisionError("existing collection cannot be mutated by one-shot provisioning")
    if _require_existing and not existing:
        raise QdrantProvisionError("collection disappeared after generation creation")
    created_collection = not existing
    if created_collection:
        if sparse:
            creation = client.create_collection(collection, vector_size=vector_size, sparse=True)
        else:
            creation = client.create_collection(collection, vector_size=vector_size)
        if _require_absent and (type(creation) is not dict or creation.get("status") != "ok"
                                or creation.get("result") is not True):
            raise QdrantProvisionError("collection creation unconfirmed; inspect manually before retry")
        existing_schema: dict[str, Any] = {}
    else:
        metadata = client.get_collection(collection)
        try:
            dense = metadata["config"]["params"]["vectors"]["dense"]
            actual_size = dense["size"]
            actual_distance = dense["distance"]
        except (KeyError, TypeError) as exc:
            raise QdrantProvisionError(
                f"existing collection {collection!r} has no valid named dense vector"
            ) from exc
        if type(actual_size) is not int or actual_size != vector_size:
            raise QdrantProvisionError(
                f"existing collection {collection!r} has dense vector size "
                f"{actual_size!r}; requested {vector_size}"
            )
        if actual_distance != "Cosine":
            raise QdrantProvisionError(
                f"existing collection {collection!r} has dense distance "
                f"{actual_distance!r}; required 'Cosine'"
            )
        if sparse and dense.get("datatype") not in (None, "float32"):
            raise QdrantProvisionError(
                f"existing collection {collection!r} has incompatible dense datatype"
            )
        if sparse:
            sparse_config = metadata.get("config", {}).get("params", {}).get("sparse_vectors")
            if not isinstance(sparse_config, dict) or not isinstance(sparse_config.get("sparse"), dict):
                raise QdrantProvisionError(
                    f"existing collection {collection!r} has no named sparse vector"
                )
            if sparse_config["sparse"].get("modifier") not in (None, "none"):
                raise QdrantProvisionError(
                    f"existing collection {collection!r} has incompatible sparse modifier"
                )
            sparse_index = sparse_config["sparse"].get("index")
            if sparse_index is not None and (
                not isinstance(sparse_index, dict)
                or sparse_index.get("datatype") not in (None, "float32")
            ):
                raise QdrantProvisionError(
                    f"existing collection {collection!r} has incompatible sparse index datatype"
                )
        schema = metadata.get("payload_schema")
        if not isinstance(schema, dict):
            raise QdrantProvisionError(
                f"existing collection {collection!r} has malformed payload_schema"
            )
        existing_schema = schema

    for index in indexes:
        field_name = index["field_name"]
        if field_name not in existing_schema:
            continue
        entry = existing_schema[field_name]
        expected_schema = index["field_schema"]
        expected_type = (
            expected_schema if isinstance(expected_schema, str) else expected_schema["type"]
        )
        if not isinstance(entry, dict) or entry.get("data_type") != expected_type:
            raise QdrantProvisionError(
                f"existing payload index {field_name!r} is incompatible with "
                f"required type {expected_type!r}"
            )
        if isinstance(expected_schema, dict) and expected_schema.get("is_tenant") is True:
            params = entry.get("params")
            if not isinstance(params, dict) or params.get("is_tenant") is not True:
                raise QdrantProvisionError(
                    f"existing payload index {field_name!r} must declare is_tenant=true"
                )
        else:
            params = entry.get("params")
            if isinstance(params, dict) and params.get("is_tenant") is True:
                raise QdrantProvisionError(
                    f"existing payload index {field_name!r} must not declare "
                    "is_tenant=true"
                )

    created_indexes: list[str] = []
    for index in indexes:
        field_name = index["field_name"]
        if field_name in existing_schema:
            continue
        reply = client.create_payload_index(collection, field_name, index["field_schema"])
        if _require_index_completion:
            result = reply.get("result") if type(reply) is dict else None
            if (type(reply) is not dict or reply.get("status") != "ok"
                    or type(result) is not dict or result.get("status") != "completed"):
                raise QdrantProvisionError("payload index completion is unconfirmed")
        created_indexes.append(field_name)

    verify_collection_ready(client, collection, require_sparse=sparse)
    return {
        "collection": collection,
        "collection_created": created_collection,
        "indexes_created": created_indexes,
        "ready": True,
    }


def provision_new_generation_collection(
    client: ProvisioningClient, *, collection: str, vector_size: int,
    specification: dict[str, Any], sparse: bool = False,
) -> ProvisionedGenerationCandidate:
    """Opt-in NEW collection creation; return a provision-time receipt candidate.

    Never retrofit a legacy/existing collection. Creation/indexing may have
    happened even if the call fails: no rollback, no candidate, manual review.
    A separate operator must durably retain and approve the returned bytes/hash
    outside both Qdrant and the canonical registry before any later use.
    """
    if (type(collection) is not str or not collection or len(collection) > 256
            or collection != collection.strip()
            or any(ord(c) < 32 or 127 <= ord(c) <= 159 for c in collection)):
        raise ValueError("physical collection name is required")
    if type(vector_size) is not int or vector_size < 1 or type(sparse) is not bool:
        raise ValueError("valid vector size and sparse flag are required")
    _validated_indexes(specification)
    origin = getattr(client, "base_url", None)
    try:
        if type(origin) is not str or _validate_qdrant_endpoint(origin, "") != origin:
            raise ValueError("invalid endpoint")
    except ValueError:
        raise QdrantProvisionError("operator Qdrant origin is not validated") from None
    generation = str(uuid.uuid4())
    receipt_bytes = json.dumps({
        "receipt_version": 1, "qdrant_origin": origin,
        "collection": collection, "generation_uuid": generation,
    }, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    if len(receipt_bytes) > 4096:
        raise QdrantProvisionError("operator receipt exceeds verifier limit")
    if client.collection_exists(collection):
        raise QdrantProvisionError("existing collection cannot receive a new generation receipt")
    response = client.create_collection(
        collection, vector_size=vector_size, sparse=sparse, generation_uuid=generation,
    )
    if type(response) is not dict or response.get("status") != "ok" or response.get("result") is not True:
        raise QdrantProvisionError("collection creation outcome is unconfirmed; inspect before retry")
    before_index = observe_collection_generation(client, collection)
    if (before_index.endpoint, before_index.collection, before_index.generation) != (
        origin, collection, generation,
    ):
        raise QdrantProvisionError("provisioned collection generation is unconfirmed")
    provision_collection(
        client, collection=collection, vector_size=vector_size,
        specification=specification, sparse=sparse, _require_existing=True,
        _require_index_completion=True,
    )
    health = client.get_collection(collection)
    if (type(health) is not dict or health.get("status") != "green"
            or health.get("optimizer_status") != "ok"):
        raise QdrantProvisionError("provisioned collection health is unconfirmed")
    try:
        observed = observe_collection_generation(client, collection, require_healthy=True)
    except CollectionHealthUnavailable:
        raise QdrantProvisionError("provisioned collection health is unconfirmed") from None
    if (observed.endpoint, observed.collection, observed.generation) != (origin, collection, generation):
        raise QdrantProvisionError("provisioned collection generation is unconfirmed")
    return ProvisionedGenerationCandidate(
        receipt_bytes=receipt_bytes,
        receipt_sha256=hashlib.sha256(receipt_bytes).hexdigest(),
    )
