"""Qualification durable des alertes du scanner de secrets interne.

Ces tests verrouillent le passage d'un scanner « 13 alertes permanentes, lues
par personne » à un scanner dont toute alerte non qualifiée est un échec.
"""
from __future__ import annotations

import hashlib
import io
import json
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

from scripts import scan_secrets
from rag_hermes.secret_scan import (
    AllowlistEntry, ScanReport, SecretFinding,
    SKIP_PATHS,
    AllowlistError,
    load_allowlist,
    scan_repository,
    scan_text,
)

ROOT = Path(__file__).resolve().parents[1]


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def allowlist_payload(*entries: dict) -> str:
    return json.dumps({"entries": list(entries)})


class AllowlistLoadingTests(unittest.TestCase):
    def test_entry_without_justification_is_refused(self):
        payload = allowlist_payload(
            {"path": "tests/x.py", "sha256": digest("valeur-de-fixture"), "reason": ""}
        )
        with self.assertRaises(AllowlistError):
            load_allowlist(payload)

    def test_entry_with_malformed_digest_is_refused(self):
        payload = allowlist_payload(
            {"path": "tests/x.py", "sha256": "pas-un-sha", "reason": "fixture"}
        )
        with self.assertRaises(AllowlistError):
            load_allowlist(payload)

    def test_duplicate_json_object_keys_are_refused(self):
        payloads = [
            '{"entries": [], "entries": []}',
            '{"entries": [{"path": "a", "path": "b"}]}',
            '{"entries": [], "comment": {"note": "a", "note": "b"}}',
        ]
        for payload in payloads:
            with self.subTest(payload=payload):
                with self.assertRaises(AllowlistError):
                    load_allowlist(payload)

    def test_duplicate_entries_are_refused(self):
        entry = {
            "path": "tests/x.py",
            "sha256": digest("valeur-de-fixture"),
            "reason": "fixture",
        }
        with self.assertRaises(AllowlistError):
            load_allowlist(allowlist_payload(entry, dict(entry)))

    def test_unknown_entry_field_is_refused(self):
        entry = {
            "path": "tests/x.py",
            "sha256": digest("valeur-de-fixture"),
            "reason": "fixture",
            "unexpected": "sentinel",
        }
        with self.assertRaises(AllowlistError):
            load_allowlist(allowlist_payload(entry))

    def test_unknown_root_field_is_refused(self):
        payload = json.dumps({"entries": [], "unexpected": "sentinel"})
        with self.assertRaises(AllowlistError):
            load_allowlist(payload)

    def test_root_comment_is_a_list_of_strings_not_an_arbitrary_object(self):
        for comment in ({"text": "fixture"}, ["fixture", {"text": "fixture"}], "fixture"):
            with self.subTest(kind=type(comment).__name__):
                with self.assertRaises(AllowlistError):
                    load_allowlist(json.dumps({"entries": [], "comment": comment}))

    def test_documented_root_comment_remains_accepted(self):
        payload = json.dumps({"comment": ["Fixtures de test"], "entries": []})
        self.assertEqual(load_allowlist(payload).entries, ())

    def test_allowlist_never_stores_the_literal_value(self):
        # Une liste d'exemption qui recopierait la valeur en clair créerait une
        # SECONDE copie du secret dans le dépôt : on n'enregistre qu'un sha256.
        payload = allowlist_payload(
            {
                "path": "tests/x.py",
                "sha256": digest("valeur-de-fixture"),
                "reason": "fixture",
            }
        )
        self.assertNotIn("valeur-de-fixture", payload)
        allowlist = load_allowlist(payload)
        self.assertEqual(len(allowlist.entries), 1)


class AllowlistMatchingTests(unittest.TestCase):
    def setUp(self):
        self.value = "operator-admin-secret"
        self.allowlist = load_allowlist(
            allowlist_payload(
                {
                    "path": "tests/test_qdrant_identity.py",
                    "sha256": digest(self.value),
                    "reason": "Secret de fixture d'un test d'identité Qdrant.",
                }
            )
        )

    def test_qualified_finding_is_not_reported(self):
        findings = scan_text(
            "tests/test_qdrant_identity.py",
            f'SECRET = "{self.value}"',
            allowlist=self.allowlist,
        )
        self.assertEqual(findings, [])

    def test_environment_reference_in_comment_does_not_hide_literal(self):
        findings = scan_text(
            "rag_hermes/service.py",
            'api_key = "valeur-factice-assez-longue"  # getenv("OTHER")',
        )
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].rule, "assigned_secret")

    def test_same_value_in_another_file_is_still_reported(self):
        # L'exemption est liée au CHEMIN : déplacer la valeur ailleurs doit
        # relever l'alerte, sinon une exemption deviendrait un blanc-seing.
        findings = scan_text(
            "rag_hermes/service.py",
            f'SECRET = "{self.value}"',
            allowlist=self.allowlist,
        )
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].rule, "assigned_secret")

    def test_another_value_in_the_qualified_file_is_still_reported(self):
        findings = scan_text(
            "tests/test_qdrant_identity.py",
            'SECRET = "une-toute-autre-valeur-longue"',
            allowlist=self.allowlist,
        )
        self.assertEqual(len(findings), 1)

    def test_unused_entry_is_reported_as_stale(self):
        # Sans ce contrôle, la liste d'exemption pourrit : elle garderait des
        # lignes qui ne protègent plus rien et masquerait sa propre dérive.
        self.assertEqual(len(self.allowlist.unused()), 1)
        scan_text(
            "tests/test_qdrant_identity.py",
            f'SECRET = "{self.value}"',
            allowlist=self.allowlist,
        )
        self.assertEqual(self.allowlist.unused(), ())


class ScannerOutputTests(unittest.TestCase):
    def test_invalid_allowlist_error_does_not_repeat_untrusted_text(self):
        output = io.StringIO()
        with patch.object(scan_secrets, "scan_repository", side_effect=AllowlistError("SENTINEL_PATH")):
            with redirect_stderr(output):
                self.assertEqual(scan_secrets.main(), 1)
        self.assertIn("invalide", output.getvalue())
        self.assertNotIn("SENTINEL_PATH", output.getvalue())

    def test_cli_diagnostics_do_not_repeat_preview_or_reason(self):
        finding = SecretFinding("tests/x.py", 3, "assigned_secret", "SENTINEL_PREVIEW", "a" * 64)
        stale = AllowlistEntry("SENTINEL_STALE_PATH", "b" * 64, "SENTINEL_REASON")
        report = ScanReport((finding,), (stale,), 2)
        output = io.StringIO()
        with patch.object(scan_secrets, "scan_repository", return_value=report):
            with redirect_stderr(output):
                self.assertEqual(scan_secrets.main(), 1)
        message = output.getvalue()
        self.assertIn("tests/x.py:3", message)
        self.assertIn("sha256=" + "a" * 64, message)
        self.assertIn("sha256=" + "b" * 64, message)
        self.assertNotIn("SENTINEL_PREVIEW", message)
        self.assertNotIn("SENTINEL_REASON", message)
        self.assertNotIn("SENTINEL_STALE_PATH", message)


class RepositoryGateTests(unittest.TestCase):
    """Porte réelle : le dépôt suivi ne doit produire aucune alerte non qualifiée."""

    def test_tracked_files_have_no_unqualified_finding_and_no_stale_entry(self):
        report = scan_repository(ROOT)
        self.assertEqual(
            [f"{f.path}:{f.line}" for f in report.findings],
            [],
            "alertes non qualifiées : chacune doit être corrigée ou qualifiée",
        )
        self.assertEqual(
            [f"{e.path}:{e.sha256[:12]}" for e in report.unused_entries],
            [],
            "entrées d'exemption périmées : à retirer",
        )

    def test_only_the_scanner_own_fixture_files_are_skipped(self):
        # Sauter un fichier ENTIER est plus large qu'exempter une valeur : la
        # liste ne doit contenir que les fixtures du scanner lui-même, sans
        # quoi un fichier de production pourrait y être glissé discrètement.
        self.assertEqual(
            SKIP_PATHS,
            frozenset(
                {
                    "tests/test_secret_scan.py",
                    "tests/test_secret_scan_allowlist.py",
                }
            ),
        )

    def test_a_skipped_file_is_really_excluded_from_the_repository_scan(self):
        # Témoin : ce fichier-ci EST suivi par git et contient des littéraux de
        # fixture ; il doit donc être sauté, sinon la porte se mordrait la queue.
        self.assertIn("tests/test_secret_scan_allowlist.py", SKIP_PATHS)
        report = scan_repository(ROOT)
        self.assertEqual(
            [f.path for f in report.findings if f.path in SKIP_PATHS], []
        )

    def test_the_gate_really_detects_a_new_secret(self):
        # Témoin positif : sans lui, le test précédent passerait aussi sur un
        # scanner cassé qui ne détecte plus rien du tout.
        findings = scan_text(
            "rag_hermes/nouveau_module.py",
            'api_key = "valeur-inventee-pour-le-temoin-0123"',
            allowlist=load_allowlist(allowlist_payload()),
        )
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].rule, "assigned_secret")


if __name__ == "__main__":
    unittest.main()
