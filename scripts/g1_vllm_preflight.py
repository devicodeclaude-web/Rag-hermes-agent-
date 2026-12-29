"""CPU-only G1 vLLM launch *plan*, not a server launch or GPU attestation.

This preflight deliberately cannot start vLLM, download weights, or produce a
campaign receipt. A model-list alias does not attest the loaded checkpoint.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Mapping

_G1_GENERATOR = {
    "repo_id": "Qwen/Qwen2.5-7B-Instruct",
    "revision": "a09a35458c702b33eeacc393d103063234e8bc28",
    "engine": "vllm",
    "quantization": "none",
    "served_model_name": "qwen2.5-7b-instruct",
}


def _require_exact_keys(section: Mapping[str, Any], expected: set[str], label: str) -> None:
    """Nomme les clés fautives : « unexpected keys » seul force un diff manuel.

    Une clé nouvelle est refusée tant que son sens n'est pas pris en charge.
    Une option de lancement exige une extension d'argv ; une clé de preuve
    (`checkpoint_sha256` ou mémoire mesurée) exige au contraire des contrôles
    indépendants. Déclarer une valeur ne vérifie ni des octets ni une mesure.
    """
    extra = sorted(set(section) - expected)
    missing = sorted(expected - set(section))
    if extra or missing:
        raise ValueError(
            f"G1 {label} section key set is not exact: "
            f"unexpected={extra or 'none'} missing={missing or 'none'}"
        )


def build_plan(
    manifest: Mapping[str, Any], *, gpu_memory_utilization: str | None,
) -> dict[str, Any]:
    """Fail closed on G1 identity and client limits; return non-executed argv.

    GPU memory utilization is an operator-requested fraction, NOT a manifest
    budget nor an observed/applied GPU limit. The hardware minimum is only a
    documentary requirement until checked on the actual pod.
    """
    if (type(gpu_memory_utilization) is not str
            or re.fullmatch(r"0\.[0-9]+", gpu_memory_utilization) is None):
        raise ValueError("gpu memory utilization must be an explicit decimal fraction")
    # La forme garantit déjà un flottant fini et positif ; seules les bornes
    # restent à trancher (0.0, 0.00, et 0.999…9 qui arrondit à 1.0).
    fraction = float(gpu_memory_utilization)
    if not 0 < fraction < 1:
        raise ValueError("gpu memory utilization must be strictly between 0 and 1")
    if not isinstance(manifest, Mapping):
        raise ValueError("G1 manifest must be a JSON object")
    if (manifest.get("job_id") != "g1-rag-human-154-intermediate-v2"
            or not isinstance(manifest.get("protocol"), Mapping)
            or manifest["protocol"].get("configuration") != "G1"):
        raise ValueError("G1 manifest identity is not the expected campaign")
    generator = manifest.get("generator")
    if not isinstance(generator, Mapping):
        raise ValueError("G1 manifest generator section must be a JSON object")
    _require_exact_keys(generator, set(_G1_GENERATOR) | {"decoding"}, "generator")
    if any(generator.get(key) != value for key, value in _G1_GENERATOR.items()):
        raise ValueError("G1 generator identity does not match the pinned manifest")
    decoding = generator.get("decoding")
    if not isinstance(decoding, Mapping):
        raise ValueError("G1 generator decoding must be a JSON object")
    if (type(decoding.get("temperature")) is not int
            or type(decoding.get("max_tokens")) is not int
            or dict(decoding) != {"temperature": 0, "max_tokens": 512}):
        raise ValueError("G1 client decoding disagrees with effective generator")
    hardware = manifest.get("hardware")
    if not isinstance(hardware, Mapping):
        raise ValueError("G1 manifest hardware section must be a JSON object")
    _require_exact_keys(hardware, {"gpu_model", "gpu_count", "minimum_vram_gib"}, "hardware")
    if (hardware.get("gpu_model") != "NVIDIA A40"
            or type(hardware.get("gpu_count")) is not int or hardware["gpu_count"] != 1
            or type(hardware.get("minimum_vram_gib")) is not int
            or hardware["minimum_vram_gib"] != 40):
        raise ValueError("G1 documentary GPU requirement disagrees with manifest")
    return {
        "argv": [
            "vllm", "serve", generator["repo_id"],
            "--revision", generator["revision"],
            # Le tokenizer vient du même dépôt Qwen au même commit ;
            # --revision seul laisse vLLM choisir la révision du tokenizer.
            "--tokenizer-revision", generator["revision"],
            "--served-model-name", generator["served_model_name"],
            "--host", "127.0.0.1", "--port", "8000",
            "--gpu-memory-utilization", gpu_memory_utilization,
        ],
        "expected_models_id": generator["served_model_name"],
        "minimum_vram_gib_documentary": hardware["minimum_vram_gib"],
        "gpu_memory_utilization_requested": gpu_memory_utilization,
        "gpu_memory_utilization_approved": False,
        "client_max_tokens": 512,
        "client_timeout_seconds": 60.0,
        "checkpoint_verified": False,
        "gpu_budget_applied_verified": False,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CPU-only G1 vLLM plan; never launches a server")
    parser.add_argument("--gpu-memory-utilization", required=True)
    args = parser.parse_args(argv)
    manifest_path = Path(__file__).resolve().parents[1] / "manifests/gpu/g1-human-154.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        plan = build_plan(manifest, gpu_memory_utilization=args.gpu_memory_utilization)
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as exc:
        # RecursionError (⊂ RuntimeError, hors de la famille ValueError) vient
        # d'un JSON trop imbriqué : sans elle, le contrat « aucune trace
        # d'exception » que la suite affirme serait faux.
        print(f"!! prevol vLLM G1 refuse : {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(plan, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
