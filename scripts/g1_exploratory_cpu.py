"""CPU-only, pure exploratory comparison. Never restores or mutates Qdrant.

This path deliberately has no historical digest argument and NEVER emits G-R11
PASS, a G1 verdict, or vector-identity claims. Callers must acquire a complete,
paginated, stable inventory separately and record its provenance.
"""
from __future__ import annotations

from collections import Counter
import math
import struct
from typing import Any, Sequence

from rag_hermes.acl import Chunk
from rag_hermes.index_integrity import verify_index_snapshot
from rag_hermes.qdrant_preflight import REQUIRED_PAYLOAD_INDEXES
from rag_hermes.qdrant_store import chunk_to_point
from scripts.g1_qdrant_restore import RestoreBlocked, _schema, _acl


def _float32(value: object, *, positive: bool = False) -> float:
    if type(value) not in (int, float):
        raise ValueError("vector coordinate must be numeric, not bool/string")
    try:
        number = float(value)
        rounded = struct.unpack("f", struct.pack("f", number))[0]
    except (OverflowError, ValueError) as exc:
        raise ValueError("vector coordinate outside float32 range") from exc
    if not math.isfinite(number) or not math.isfinite(rounded):
        raise ValueError("non-finite vector coordinate")
    if positive and rounded <= 0.0:
        raise ValueError("sparse coordinate not positive in float32")
    return rounded


def _vector(vector: object) -> bool:
    if type(vector) is not dict or set(vector) not in ({"dense"}, {"dense", "sparse"}):
        raise ValueError("unexpected named vector")
    dense = vector["dense"]
    if type(dense) is not list or len(dense) != 1024:
        raise ValueError("dense dimension is not 1024")
    nonzero = False
    for value in dense:
        coordinate = _float32(value)
        if coordinate != 0.0:
            nonzero = True
    if not nonzero:
        raise ValueError("zero dense vector")
    if "sparse" not in vector:
        return False
    sparse = vector["sparse"]
    if type(sparse) is not dict or set(sparse) != {"indices", "values"}:
        raise ValueError("invalid sparse vector")
    indices, values = sparse["indices"], sparse["values"]
    if (type(indices) is not list or type(values) is not list or not indices
            or len(indices) != len(values)
            or any(type(idx) is not int or not 0 <= idx < 2**32 for idx in indices)
            or len(set(indices)) != len(indices)):
        raise ValueError("invalid sparse indices/values")
    for value in values:
        _float32(value, positive=True)
    return True


def qualify_observed(*, chunks: Sequence[Chunk], observed_points: list[dict],
                     vectors: list[dict], metadata: dict, exact_count: int,
                     expected_count: int, expected_documents: int) -> dict[str, Any]:
    """Exhaustive in-memory comparison of independently acquired inventories.

    This cannot establish that the producer actually wrote the alleged index,
    that a scroll was exhaustive, that the index did not mutate during audit,
    or that vector values equal the original encoder output.
    """
    if (type(expected_count) is not int or type(expected_documents) is not int
            or expected_count < 1 or expected_documents < 1
            or type(exact_count) is not int or exact_count != expected_count
            or type(chunks) not in (list, tuple) or len(chunks) != expected_count
            or len(Counter(chunk.document_id for chunk in chunks)) != expected_documents
            or type(observed_points) is not list or len(observed_points) != expected_count
            or type(vectors) is not list or len(vectors) != expected_count):
        raise ValueError("incomplete independent inventory or exact count mismatch")
    # Reject missing/extra/duplicate point IDs and compare all expected payload
    # fields including ACL, text, provenance and chunk positions, not just hashes.
    reconstructed = verify_index_snapshot(chunks,
        [chunk_to_point(chunk, [1.0]) for chunk in chunks]).payload_sha256
    observed = verify_index_snapshot(chunks, observed_points).payload_sha256
    if observed != reconstructed:
        raise ValueError("reconstructed payload digest mismatch")
    try:
        _acl(observed_points)
    except RestoreBlocked as exc:
        raise ValueError("exploratory ACL mismatch") from exc
    if type(metadata) is not dict:
        raise ValueError("collection metadata missing")
    try:
        _schema(metadata)
        params = metadata["config"]["params"]
        if set(params["vectors"]) != {"dense"} or set(params["sparse_vectors"]) != {"sparse"}:
            raise ValueError("unexpected vector names")
        if set(metadata["payload_schema"]) != set(REQUIRED_PAYLOAD_INDEXES):
            raise ValueError("unexpected payload index names")
    except RestoreBlocked as exc:
        raise ValueError("exploratory schema mismatch") from exc
    except (KeyError, TypeError) as exc:
        raise ValueError("invalid vector schema") from exc
    expected_ids = {point["id"] for point in observed_points}
    seen: set[str] = set()
    sparse_count = 0
    for point in vectors:
        if type(point) is not dict or type(point.get("id")) is not str:
            raise ValueError("invalid vector point")
        identity = point["id"]
        if identity not in expected_ids or identity in seen:
            raise ValueError("duplicate or foreign vector point")
        seen.add(identity)
        sparse_count += _vector(point.get("vector"))
    if seen != expected_ids or sparse_count == 0:
        raise ValueError("missing vectors or no sparse vectors at all")
    return {"verdict": "EXPLORATORY_ONLY", "historical_g_r11": "BLOCKED",
            "points": exact_count, "documents": expected_documents,
            "sparse_points": sparse_count, "dense_only_points": exact_count - sparse_count,
            "reconstructed_payload_sha256": reconstructed,
            "vector_identity_verified": False, "g1_quality_verified": False}
