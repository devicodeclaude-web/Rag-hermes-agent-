"""Scanner de secrets local, sans dependance externe (complete gitleaks).

Detecte : cles privees, secrets assignes a une chaine litterale suffisamment
longue. Les references d'environnement dynamiques ne correspondent pas au motif
des valeurs litterales ; valeurs courtes/placeholders ignores. Une mention de
getenv dans un commentaire ne neutralise pas une affectation litterale.

Une alerte peut etre QUALIFIEE par une liste d'exemption auditable :

- l'exemption est liee au couple (chemin, sha256 de la valeur), jamais a la
  seule valeur : deplacer un litteral dans un autre fichier releve l'alerte ;
- le schema rejette champs inconnus, cles dupliquees et comment structure en
  objet ; reason/comment restent du texte libre a relire, sans garantie
  d'absence de valeur sensible dans ces champs ;
- chaque entree porte une justification non vide, relue par un humain ;
- une entree qui ne correspond plus a rien est signalee comme PERIMEE, sinon
  la liste pourrit et masque sa propre derive.

Qualifier n'est legitime que pour une fixture ou un temoin de test. La seule
reponse correcte a un VRAI identifiant est sa rotation et son retrait de
l'historique, jamais une exemption.
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

_PRIVATE_KEY = re.compile(r"BEGIN (?:OPENSSH|RSA|EC|DSA|PGP) PRIVATE KEY")
_ASSIGNED_SECRET = re.compile(
    r"(?i)\b(api[_-]?key|secret|password|passwd|token)\b\s*[=:]\s*"
    r"['\"]([^'\"]{12,})['\"]"
)
_PLACEHOLDER = re.compile(
    r"(?i)(your[_-]?key|xxx+|placeholder|example|changeme|<[^>]+>)"
)
_SHA256 = re.compile(r"^[0-9a-f]{64}$")

#: Nom du fichier de qualification, a la racine du depot.
ALLOWLIST_FILENAME = ".secret-scan-allowlist.json"

# Extensions binaires / donnees a ignorer.
SKIP_SUFFIXES = frozenset({".pyc", ".mmap", ".dat", ".pack", ".idx", ".jsonl"})
# Fichiers qui contiennent LEGITIMEMENT de faux secrets (fixtures du scanner
# lui-meme) : les scanner produirait un faux positif circulaire. Cette liste
# doit rester minuscule — elle exempte un FICHIER ENTIER, ce qui est plus
# large qu'une entree de .secret-scan-allowlist.json, qui elle vise une seule
# valeur. N'y ajouter que les fichiers de fixtures du scanner.
SKIP_PATHS = frozenset(
    {
        "tests/test_secret_scan.py",
        "tests/test_secret_scan_allowlist.py",
    }
)


class AllowlistError(ValueError):
    """Liste d'exemption invalide : on refuse de scanner sur une base douteuse."""


def value_digest(value: str) -> str:
    """Empreinte stable d'une valeur detectee (jamais la valeur elle-meme)."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class SecretFinding:
    path: str
    line: int
    rule: str
    preview: str
    sha256: str = ""


@dataclass(frozen=True)
class AllowlistEntry:
    path: str
    sha256: str
    reason: str


@dataclass
class Allowlist:
    entries: tuple[AllowlistEntry, ...] = ()
    _used: set[tuple[str, str]] = field(default_factory=set, repr=False)

    def qualifies(self, path: str, value: str) -> bool:
        """Vrai si (chemin, valeur) est explicitement qualifie ; note l'usage."""
        key = (path, value_digest(value))
        if any((e.path, e.sha256) == key for e in self.entries):
            self._used.add(key)
            return True
        return False

    def unused(self) -> tuple[AllowlistEntry, ...]:
        """Entrees qui ne correspondent plus a aucune alerte observee."""
        return tuple(e for e in self.entries if (e.path, e.sha256) not in self._used)


def _unique_json_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise AllowlistError("liste d'exemption : cle JSON dupliquee")
        result[key] = value
    return result


def load_allowlist(payload: str) -> Allowlist:
    """Charge une liste d'exemption JSON, en refusant toute entree douteuse."""
    try:
        data = json.loads(payload, object_pairs_hook=_unique_json_object)
    except json.JSONDecodeError as exc:
        raise AllowlistError(f"liste d'exemption illisible : {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("entries", []), list):
        raise AllowlistError(
            "liste d'exemption : objet avec une liste 'entries' attendu"
        )
    if set(data) - {"entries", "comment"}:
        raise AllowlistError("liste d'exemption : champ non autorise")
    if "comment" in data and (
        not isinstance(data["comment"], list)
        or any(type(item) is not str for item in data["comment"])
    ):
        raise AllowlistError("liste d'exemption : 'comment' doit etre une liste de textes")

    entries: list[AllowlistEntry] = []
    seen: set[tuple[str, str]] = set()
    for raw in data.get("entries", []):
        if not isinstance(raw, dict):
            raise AllowlistError("liste d'exemption : entree non objet")
        if set(raw) - {"path", "sha256", "reason"}:
            raise AllowlistError("liste d'exemption : champ d'entree non autorise")
        path = raw.get("path", "")
        sha256 = raw.get("sha256", "")
        reason = raw.get("reason", "")
        if not isinstance(path, str) or not path.strip():
            raise AllowlistError("liste d'exemption : 'path' manquant")
        if not isinstance(sha256, str) or not _SHA256.match(sha256):
            raise AllowlistError(f"liste d'exemption : 'sha256' invalide pour {path}")
        if not isinstance(reason, str) or not reason.strip():
            # Une exemption sans justification est indefendable en revue.
            raise AllowlistError(f"liste d'exemption : justification vide pour {path}")
        key = (path, sha256)
        if key in seen:
            raise AllowlistError(f"liste d'exemption : entree dupliquee pour {path}")
        seen.add(key)
        entries.append(AllowlistEntry(path=path, sha256=sha256, reason=reason.strip()))
    return Allowlist(entries=tuple(entries))


def read_allowlist(root: Path) -> Allowlist:
    """Lit la liste d'exemption du depot ; son absence vaut liste vide."""
    path = Path(root) / ALLOWLIST_FILENAME
    if not path.is_file():
        return Allowlist()
    return load_allowlist(path.read_text(encoding="utf-8"))


def scan_text(
    path: str, text: str, allowlist: Allowlist | None = None
) -> list[SecretFinding]:
    findings: list[SecretFinding] = []
    for line_number, line in enumerate(text.splitlines(), 1):
        if _PRIVATE_KEY.search(line):
            findings.append(
                SecretFinding(path, line_number, "private_key", line[:40])
            )
            continue
        match = _ASSIGNED_SECRET.search(line)
        if match:
            value = match.group(2)
            if _PLACEHOLDER.search(value):
                continue
            if allowlist is not None and allowlist.qualifies(path, value):
                continue
            findings.append(
                SecretFinding(
                    path,
                    line_number,
                    "assigned_secret",
                    value[:8] + "...",
                    value_digest(value),
                )
            )
    return findings


@dataclass(frozen=True)
class ScanReport:
    findings: tuple[SecretFinding, ...]
    unused_entries: tuple[AllowlistEntry, ...]
    scanned_files: int

    @property
    def ok(self) -> bool:
        return not self.findings and not self.unused_entries


def tracked_files(root: Path) -> list[str]:
    out = subprocess.run(
        ["git", "ls-files"], cwd=root, capture_output=True, text=True, check=True
    )
    return [line for line in out.stdout.splitlines() if line]


def scan_repository(root: Path, allowlist: Allowlist | None = None) -> ScanReport:
    """Scanne les fichiers SUIVIS par git et confronte le resultat a la qualification."""
    root = Path(root)
    if allowlist is None:
        allowlist = read_allowlist(root)
    findings: list[SecretFinding] = []
    scanned = 0
    for relative in tracked_files(root):
        if relative in SKIP_PATHS:
            continue
        path = root / relative
        if path.suffix in SKIP_SUFFIXES or not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        scanned += 1
        findings.extend(scan_text(relative, text, allowlist=allowlist))
    return ScanReport(
        findings=tuple(findings),
        unused_entries=allowlist.unused(),
        scanned_files=scanned,
    )
