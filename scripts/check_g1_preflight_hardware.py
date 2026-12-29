#!/usr/bin/env python3
"""Prévol matériel G1 en lecture seule, avant installation des dépendances GPU."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

from scripts.run_g1_campaign import _check_gpu_hardware


def check_hardware(manifest_path: Path) -> dict[str, object]:
    """Exige le modèle, le nombre et la VRAM du manifeste (MiB nvidia-smi)."""
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, check=True, timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("nvidia-smi indisponible ou en échec : GPU non vérifié") from exc
    rows = result.stdout.splitlines()
    if not rows:
        raise ValueError("nvidia-smi n'a retourné aucun GPU")
    models = []
    memory_mib = []
    for row in rows:
        fields = [part.strip() for part in row.split(",")]
        if len(fields) != 2 or not fields[0] or not fields[1].isascii() or not fields[1].isdecimal():
            raise ValueError("inventaire nvidia-smi malformé")
        models.append(fields[0])
        memory_mib.append(int(fields[1]))
    expected = json.loads(manifest_path.read_text(encoding="utf-8"))["hardware"]
    # Même contrat d'égalité stricte que l'indexeur ; un second GPU est refusé.
    return _check_gpu_hardware(expected, models[0], len(rows), memory_mib[0] * 1024**2)


if __name__ == "__main__":
    try:
        observed = check_hardware(Path(sys.argv[1]))
    except (ValueError, KeyError, OSError) as exc:
        print(f"!! prévol matériel G1 refusé : {exc}", file=sys.stderr)
        sys.exit(1)
    print(f">> GPU validé : {observed['gpu_model']}, {observed['gpu_count']}, "
          f"{observed['vram_gib']:.2f} Gio")
