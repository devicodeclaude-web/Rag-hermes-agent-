"""Synthetic REST acquisition/restore tests; never load the user's snapshot."""
import copy
from collections import Counter
from dataclasses import asdict
import hashlib
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from rag_hermes.index_integrity import verify_index_snapshot
from rag_hermes.qdrant_store import chunk_to_point
from test_g1_qdrant_restore import FakeQdrant, producer
from scripts.g1_exploratory_restore import (collect_inventory, exploratory_upload_and_verify,
                                            run_session, main, verify_historical_source_hashes,
                                            verify_model_file_hashes)
from scripts.g1_reconstruct_cpu import ORIGINAL_CODE_SHA, SOURCE_PATHS
from scripts.g1_qdrant_session import Ports


class HistoricalSourceTests(unittest.TestCase):
    def test_missing_model_files_fail_closed_without_local_bundle(self):
        repo = Path(__file__).resolve().parents[1]
        from scripts.g1_reconstruct_cpu import MODEL_FILES
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError):
                verify_model_file_hashes(dict.fromkeys(MODEL_FILES, "0" * 64), Path(td), repo)

    def test_model_file_hashes_must_match_actual_local_bytes(self):
        from scripts.g1_reconstruct_cpu import MODEL_FILES
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "repo"
            lock = repo / "manifests/locks/bge-reranker-v2-m3.lock.json"
            lock.parent.mkdir(parents=True)
            model_dir = Path(td) / "model"
            model_dir.mkdir()
            expected = {}
            entries = []
            for name in MODEL_FILES:
                data = ("synthetic-model-file:" + name).encode()
                (model_dir / name).write_bytes(data)
                expected[name] = hashlib.sha256(data).hexdigest()
                if name in {"config.json", "tokenizer_config.json"}:
                    blob = b"blob " + str(len(data)).encode() + b"\x00" + data
                    entries.append({"path": name, "sha256": None,
                                    "git_oid": hashlib.sha1(blob).hexdigest()})
                else:
                    entries.append({"path": name, "sha256": expected[name]})
            lock.write_text(json.dumps({"files": entries}))
            lock_sha = hashlib.sha256(lock.read_bytes()).hexdigest()
            with patch("scripts.g1_reconstruct_cpu.LOCK_SHA", lock_sha):
                self.assertEqual(verify_model_file_hashes(expected, model_dir, repo), expected)
                forged = dict(expected)
                forged["config.json"] = "0" * 64
                with self.assertRaises(ValueError):
                    verify_model_file_hashes(forged, model_dir, repo)
        model_dir_setting = os.environ.get("G1_TEST_TOKENIZER_DIR")
        if model_dir_setting:
            repo = Path(__file__).resolve().parents[1]
            model_dir = Path(model_dir_setting)
            real_hashes = {name: hashlib.sha256((model_dir / name).read_bytes()).hexdigest()
                           for name in MODEL_FILES}
            self.assertEqual(verify_model_file_hashes(real_hashes, model_dir, repo), real_hashes)

    def test_requires_exact_historical_source_bytes_not_hex_shapes(self):
        repo = Path(__file__).resolve().parents[1]
        expected = {}
        for path in SOURCE_PATHS:
            raw = subprocess.run(["git", "show", f"{ORIGINAL_CODE_SHA}:{path}"],
                                 cwd=repo, check=True, capture_output=True).stdout
            expected[path] = hashlib.sha256(raw).hexdigest()
        self.assertEqual(verify_historical_source_hashes(expected, repo), expected)
        with patch("scripts.g1_exploratory_restore._sha256_file", return_value="0" * 64):
            with self.assertRaises(ValueError):
                verify_historical_source_hashes(expected, repo)
        forged = dict.fromkeys(SOURCE_PATHS, "0" * 64)
        with self.assertRaises(ValueError):
            verify_historical_source_hashes(forged, repo)
        self.assertNotEqual(expected["scripts/index_g1_runpod.py"], "0" * 64)

class AcquisitionTests(unittest.TestCase):
    def setUp(self):
        self.chunks = producer()
        self.client = FakeQdrant(self.chunks)
        self.target = "exploratory_new"

    def test_paginates_to_terminal_cursor_and_reads_every_vector(self):
        data = [{"id": p["id"], "payload": p["payload"]} for p in self.client.points]
        self.client.pages = {None: (data[:1], 17), 17: (data[1:3], 18), 18: (data[3:], None)}
        result = collect_inventory(self.client, self.target, expected_count=4)
        self.assertEqual(len(result["points"]), 4)
        self.assertEqual(len(result["vectors"]), 4)
        self.assertEqual(result["metadata"], self.client.metadata)
        self.assertEqual([x for x in self.client.calls if isinstance(x, tuple) and x[0] == "scroll"],
                         [("scroll", None), ("scroll", 17), ("scroll", 18)])
        self.assertEqual([x for x in self.client.calls if x == "count_exact"], ["count_exact", "count_exact"])

    def test_missing_extra_duplicate_or_cyclic_pages_refused(self):
        data = [{"id": p["id"], "payload": p["payload"]} for p in self.client.points]
        bad_pages = (
            {None: (data[:-1], None)},
            {None: (data + data[:1], None)},
            {None: (data[:1], 17), 17: (data[1:2], 17)},
            {None: ([], 17)},
            {None: (data[:1], 17), 17: (data[:1] + data[1:], None)},
        )
        for pages in bad_pages:
            self.client.pages = pages
            self.client.calls.clear()
            with self.subTest(pages=list(pages)), self.assertRaises(ValueError):
                collect_inventory(self.client, self.target, expected_count=4)

    def test_count_change_and_malformed_vector_inventory_refused(self):
        self.client.count = 0
        with self.assertRaises(ValueError):
            collect_inventory(self.client, self.target, expected_count=4)
        self.client.count = 4
        self.client.read_vectors = lambda name, ids: self.client.points[:-1]
        with self.assertRaises(ValueError):
            collect_inventory(self.client, self.target, expected_count=4)

class UploadTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.snapshot = Path(tmp.name) / "synthetic.snapshot"
        self.snapshot.write_bytes(b"synthetic snapshot: fake client only")
        self.sha = hashlib.sha256(self.snapshot.read_bytes()).hexdigest()
        self.chunks = producer()
        self.client = FakeQdrant(self.chunks)
        self.derived = verify_index_snapshot(self.chunks,
            [chunk_to_point(c, [1.0]) for c in self.chunks]).payload_sha256
        self.args = dict(client=self.client, snapshot=self.snapshot, checksum=self.sha,
                         target="exploratory_new", original="synthetic_origin",
                         chunks=self.chunks, derived_sha256=self.derived,
                         expected_count=4, expected_documents=2)

    def upload(self, **changes):
        return exploratory_upload_and_verify(**(self.args | changes))

    def test_explicit_upload_and_machine_verdict_not_historical(self):
        result = self.upload()
        self.assertIn(("upload", "exploratory_new", self.sha, "snapshot"), self.client.calls)
        self.assertEqual(result["verdict"], "EXPLORATORY_ONLY")
        self.assertEqual(result["historical_g_r11"], "BLOCKED")
        self.assertEqual(result["reconstructed_payload_sha256"], self.derived)
        self.assertEqual(result["point_count_by_document"],
                         dict(sorted(Counter(c.document_id for c in self.chunks).items())))
        self.assertFalse(result["vector_identity_verified"])
        self.assertFalse(result["g1_quality_verified"])

    def test_no_upload_without_derived_or_if_target_exists(self):
        for changes in ({"derived_sha256": "0" * 64},
                        {"target": "synthetic_origin"},
                        {"checksum": "0" * 64}):
            self.client.calls.clear()
            with self.subTest(changes=changes), self.assertRaises((ValueError, RuntimeError)):
                self.upload(**changes)
            self.assertFalse(any(isinstance(c, tuple) and c[0] == "upload" for c in self.client.calls))
        self.client.names = ("exploratory_new",)
        with self.assertRaises((ValueError, RuntimeError)):
            self.upload()
        self.assertFalse(any(isinstance(c, tuple) and c[0] == "upload" for c in self.client.calls))
        self.client.names = ()
        self.client.alias = True
        with self.assertRaises((ValueError, RuntimeError)):
            self.upload()
        self.assertFalse(any(isinstance(c, tuple) and c[0] == "upload" for c in self.client.calls))

    def test_uncertain_upload_fails_and_is_never_retried(self):
        self.client.upload_error = RuntimeError("network uncertainty")
        with self.assertRaises((ValueError, RuntimeError)):
            self.upload()
        self.assertEqual(sum(isinstance(c, tuple) and c[0] == "upload" for c in self.client.calls), 1)

class SessionTests(unittest.TestCase):
    def test_isolated_ports_and_owned_stop_even_after_failure(self):
        with tempfile.TemporaryDirectory() as td:
            workdir = Path(td) / "new-private-session"
            binary = Path(td) / "verified-qdrant"
            with patch("scripts.g1_exploratory_restore.session.start_server") as start, \
                 patch("scripts.g1_exploratory_restore.session.verify_server") as verify, \
                 patch("scripts.g1_exploratory_restore.session.stop_server") as stop, \
                 patch("scripts.g1_exploratory_restore.restore.LiveClient") as live:
                live.return_value = object()
                verify.return_value = {"pid": 1234, "ports": [17333, 17334, 17335]}
                result = run_session(workdir, binary, lambda client: {"verdict": "EXPLORATORY_ONLY"})
                self.assertEqual(result["verdict"], "EXPLORATORY_ONLY")
                self.assertEqual(result["session_identity"]["pid"], 1234)
                self.assertEqual(start.call_args.kwargs["ports"], (17333, 17334, 17335))
                self.assertEqual(stop.call_args.kwargs["ports"], (17333, 17334, 17335))
                start.reset_mock(); stop.reset_mock()
                with self.assertRaisesRegex(RuntimeError, "uncertain"):
                    run_session(workdir, binary, lambda client: (_ for _ in ()).throw(RuntimeError("uncertain")))
                self.assertEqual(start.call_count, 1)
                self.assertEqual(stop.call_count, 1)
                start.reset_mock(); stop.reset_mock()
                stop.side_effect = RuntimeError("stop uncertain")
                with self.assertRaisesRegex(RuntimeError, "stop uncertain"):
                    run_session(workdir, binary, lambda client: {"verdict": "EXPLORATORY_ONLY"})

    def test_preexisting_workdir_is_refused_before_any_start(self):
        with tempfile.TemporaryDirectory() as td:
            workdir = Path(td)
            with patch("scripts.g1_exploratory_restore.session.start_server") as start:
                with self.assertRaises(ValueError):
                    run_session(workdir, workdir / "qdrant", lambda client: {})
                start.assert_not_called()

    def test_main_and_audit_ports_cannot_be_substituted(self):
        with tempfile.TemporaryDirectory() as td:
            workdir = Path(td) / "fresh"
            with patch("scripts.g1_exploratory_restore.session.start_server") as start:
                for ports in (Ports(6333, 6334, 6335), Ports(16333, 16334, 16335)):
                    with self.subTest(ports=ports), self.assertRaises(ValueError):
                        run_session(workdir, Path(td) / "qdrant", lambda client: {}, ports=ports)
                    start.assert_not_called()

class CommandTests(unittest.TestCase):
    def test_bad_revision_refused_before_any_server_or_receipt(self):
        with tempfile.TemporaryDirectory() as td:
            private = Path(td)
            snapshot = private / "fake.snapshot"
            snapshot.write_bytes(b"not a real snapshot")
            args = ["--snapshot", str(snapshot), "--sha256", hashlib.sha256(snapshot.read_bytes()).hexdigest(),
                    "--size", str(snapshot.stat().st_size), "--archive", str(private / "qdrant.tar.gz"),
                    "--workdir", str(private / "unused"), "--target", "synthetic_restored",
                    "--original", "synthetic_source", "--producer-chunks", str(private / "chunks.json"),
                    "--producer-file-sha256", "0" * 64, "--derived-sha256", "0" * 64,
                    "--producer-provenance", str(private / "provenance.json"),
                    "--code-sha", "0" * 40, "--receipt", str(private / "receipt.json"),
                    "--synthetic", "--expected-count", "4", "--expected-documents", "2"]
            with patch("scripts.g1_exploratory_restore.run_session") as run:
                with self.assertRaises((ValueError, RuntimeError)):
                    main(args)
                run.assert_not_called()
            self.assertFalse((private / "receipt.json").exists())

    def test_bad_manifest_or_derived_digest_refused_before_server(self):
        with tempfile.TemporaryDirectory() as td:
            private = Path(td)
            snapshot = private / "fake.snapshot"
            snapshot.write_bytes(b"not a real snapshot")
            chunks = producer()
            manifest = private / "chunks.json"
            manifest.write_text(json.dumps([asdict(c) for c in chunks]))
            manifest.chmod(0o600)
            manifest_sha = hashlib.sha256(manifest.read_bytes()).hexdigest()
            derived = verify_index_snapshot(chunks,
                [chunk_to_point(c, [1.0]) for c in chunks]).payload_sha256
            base = ["--snapshot", str(snapshot), "--sha256", hashlib.sha256(snapshot.read_bytes()).hexdigest(),
                    "--size", str(snapshot.stat().st_size), "--archive", str(private / "qdrant.tar.gz"),
                    "--workdir", str(private / "unused"), "--target", "synthetic_restored",
                    "--original", "synthetic_source", "--producer-chunks", str(manifest),
                    "--producer-file-sha256", manifest_sha, "--derived-sha256", derived,
                    "--producer-provenance", str(private / "provenance.json"),
                    "--code-sha", "0" * 40, "--receipt", str(private / "receipt.json"),
                    "--synthetic", "--expected-count", "4", "--expected-documents", "2"]
            with patch("scripts.g1_exploratory_restore.check_code_revision", return_value="0" * 40), \
                 patch("scripts.g1_exploratory_restore.run_session") as run:
                for flag in ("--derived-sha256", "--producer-file-sha256"):
                    args = base.copy()
                    args[args.index(flag) + 1] = "0" * 64
                    with self.subTest(flag=flag), self.assertRaises((ValueError, RuntimeError)):
                        main(args)
                    run.assert_not_called()
            self.assertFalse((private / "receipt.json").exists())

    def test_cli_writes_private_receipt_only_after_owned_stop(self):
        with tempfile.TemporaryDirectory() as td:
            private = Path(td)
            snapshot = private / "fake.snapshot"
            snapshot.write_bytes(b"not a real snapshot")
            archive = private / "archive.tar.gz"
            archive.write_bytes(b"synthetic archive")
            binary = private / "qdrant"
            binary.write_bytes(b"synthetic verified binary")
            chunks = producer()
            manifest = private / "chunks.json"
            manifest.write_text(json.dumps([asdict(c) for c in chunks]))
            manifest.chmod(0o600)
            manifest_sha = hashlib.sha256(manifest.read_bytes()).hexdigest()
            derived = verify_index_snapshot(chunks,
                [chunk_to_point(c, [1.0]) for c in chunks]).payload_sha256
            receipt = private / "receipt.json"
            provenance = private / "provenance.json"
            provenance.write_text(json.dumps({
                "verdict": "DERIVED_SYNTHETIC_ONLY", "code_sha": "0" * 40,
                "historical_g_r11": "BLOCKED", "g1_quality_verified": False,
                "vector_identity_verified": False,
                "manifest_file_sha256": manifest_sha,
                "reconstructed_payload_sha256": derived,
                "original_ingestion_code_sha": "SYNTHETIC",
                "input_sha256": {"synthetic_snapshot": hashlib.sha256(snapshot.read_bytes()).hexdigest()}}))
            original_provenance = provenance.read_text()
            provenance.chmod(0o600)
            args = ["--snapshot", str(snapshot), "--sha256", hashlib.sha256(snapshot.read_bytes()).hexdigest(),
                    "--size", str(snapshot.stat().st_size), "--archive", str(archive),
                    "--workdir", str(private / "unused"), "--target", "synthetic_restored",
                    "--original", "synthetic_source", "--producer-chunks", str(manifest),
                    "--producer-file-sha256", manifest_sha, "--derived-sha256", derived,
                    "--producer-provenance", str(private / "provenance.json"),
                    "--code-sha", "0" * 40, "--receipt", str(receipt),
                    "--synthetic", "--expected-count", "4", "--expected-documents", "2"]
            complete = {"verdict": "EXPLORATORY_ONLY", "historical_g_r11": "BLOCKED",
                        "g1_quality_verified": False, "vector_identity_verified": False,
                        "points": 4, "documents": 2, "reconstructed_payload_sha256": derived,
                        "snapshot_file_sha256": hashlib.sha256(snapshot.read_bytes()).hexdigest(),
                        "session_identity": {"pid": 1234}, "qdrant_version": "1.19.0"}
            with patch("scripts.g1_exploratory_restore.check_code_revision", return_value="0" * 40), \
                 patch("scripts.g1_exploratory_restore.restore.verify_archive", return_value=binary) as verify_archive, \
                 patch("scripts.g1_exploratory_restore.run_session", return_value=complete) as run:
                result = main(args)
            self.assertEqual(verify_archive.call_args.args[1].name, "runtime.lock.json")
            self.assertEqual(verify_archive.call_args.args[2], "x86_64-unknown-linux-musl")
            self.assertEqual(result["schema"], "g1_exploratory_receipt.v1")
            self.assertEqual(result["historical_g_r11"], "BLOCKED")
            self.assertEqual(result["producer_manifest_file_sha256"], manifest_sha)
            self.assertEqual(result["producer_provenance_file_sha256"],
                             hashlib.sha256(provenance.read_bytes()).hexdigest())
            self.assertEqual(result["code_sha"], "0" * 40)
            self.assertEqual(json.loads(receipt.read_text()), result)
            self.assertEqual(receipt.stat().st_mode & 0o777, 0o600)
            with patch("scripts.g1_exploratory_restore.check_code_revision", return_value="0" * 40), \
                 patch("scripts.g1_exploratory_restore.run_session") as run_again:
                with self.assertRaises((FileExistsError, ValueError)):
                    main(args)
                run_again.assert_not_called()
                altered = json.loads(provenance.read_text())
                altered["reconstructed_payload_sha256"] = "0" * 64
                provenance.write_text(json.dumps(altered))
                fresh_args = args.copy()
                fresh_args[fresh_args.index("--receipt") + 1] = str(private / "fresh.json")
                with self.assertRaises(ValueError):
                    main(fresh_args)
                run_again.assert_not_called()
            forged = json.loads(provenance.read_text())
            forged["reconstructed_payload_sha256"] = derived
            forged["g1_quality_verified"] = True
            provenance.write_text(json.dumps(forged))
            another_args = args.copy()
            another_args[another_args.index("--receipt") + 1] = str(private / "another.json")
            with patch("scripts.g1_exploratory_restore.check_code_revision", return_value="0" * 40), \
                 patch("scripts.g1_exploratory_restore.restore.verify_archive", return_value=binary), \
                 patch("scripts.g1_exploratory_restore.run_session", return_value=complete) as run_forged:
                with self.assertRaises(ValueError):
                    main(another_args)
                run_forged.assert_not_called()
            provenance.write_text(original_provenance)
            with patch("scripts.g1_exploratory_restore.check_code_revision", return_value="0" * 40), \
                 patch("scripts.g1_exploratory_restore.restore.verify_archive", return_value=binary), \
                 patch("scripts.g1_exploratory_restore.run_session", return_value=complete) as run_public:
                for private_input in (manifest, provenance):
                    private_input.chmod(0o644)
                    fresh_args = args.copy()
                    fresh_args[fresh_args.index("--receipt") + 1] = str(private / "public.json")
                    with self.subTest(path=private_input), self.assertRaises(ValueError):
                        main(fresh_args)
                    run_public.assert_not_called()
                    private_input.chmod(0o600)
                public = private / "public-dir"
                public.mkdir(mode=0o755)
                public_manifest = public / "chunks.json"
                public_manifest.write_bytes(manifest.read_bytes())
                public_manifest.chmod(0o600)
                fresh_args[fresh_args.index("--producer-chunks") + 1] = str(public_manifest)
                with self.assertRaises(ValueError):
                    main(fresh_args)
                run_public.assert_not_called()
            provenance.write_text(original_provenance)
            race_args = args.copy()
            race_receipt = private / "race.json"
            race_args[race_args.index("--receipt") + 1] = str(race_receipt)
            def mutate_during_session(*_args, **_kwargs):
                provenance.write_text(original_provenance + "\n")
                return complete
            with patch("scripts.g1_exploratory_restore.check_code_revision", return_value="0" * 40), \
                 patch("scripts.g1_exploratory_restore.restore.verify_archive", return_value=binary), \
                 patch("scripts.g1_exploratory_restore.run_session", side_effect=mutate_during_session) as run_race:
                with self.assertRaises(ValueError):
                    main(race_args)
                run_race.assert_called_once()
                self.assertFalse(race_receipt.exists())
            provenance.write_text(original_provenance)
            manifest.chmod(0o600)
            chmod_args = args.copy()
            chmod_receipt = private / "chmod-after-session.json"
            chmod_args[chmod_args.index("--receipt") + 1] = str(chmod_receipt)
            def expose_manifest(*_args, **_kwargs):
                manifest.chmod(0o644)
                return complete
            with patch("scripts.g1_exploratory_restore.check_code_revision", return_value="0" * 40), \
                 patch("scripts.g1_exploratory_restore.restore.verify_archive", return_value=binary), \
                 patch("scripts.g1_exploratory_restore.run_session", side_effect=expose_manifest):
                with self.assertRaisesRegex(ValueError, "private producer input permissions/ownership invalid"):
                    main(chmod_args)
            self.assertFalse(chmod_receipt.exists())
            manifest.chmod(0o600)
            nested = json.loads(original_provenance)
            nested["report"] = {"g1_quality_verified": True}
            provenance.write_text(json.dumps(nested))
            nested_args = args.copy()
            nested_receipt = private / "nested-provenance-flag.json"
            nested_args[nested_args.index("--receipt") + 1] = str(nested_receipt)
            with patch("scripts.g1_exploratory_restore.check_code_revision", return_value="0" * 40), \
                 patch("scripts.g1_exploratory_restore.restore.verify_archive", return_value=binary), \
                 patch("scripts.g1_exploratory_restore.run_session", return_value=complete) as run_nested:
                with self.assertRaisesRegex(ValueError, "unexpected producer provenance fields"):
                    main(nested_args)
                run_nested.assert_not_called()
            self.assertFalse(nested_receipt.exists())
            provenance.write_text(original_provenance)
            extra_input = json.loads(original_provenance)
            extra_input["input_sha256"]["historical_g_r11"] = "PASS"
            provenance.write_text(json.dumps(extra_input))
            extra_args = args.copy()
            extra_receipt = private / "nested-input-claim.json"
            extra_args[extra_args.index("--receipt") + 1] = str(extra_receipt)
            with patch("scripts.g1_exploratory_restore.check_code_revision", return_value="0" * 40), \
                 patch("scripts.g1_exploratory_restore.restore.verify_archive", return_value=binary), \
                 patch("scripts.g1_exploratory_restore.run_session", return_value=complete) as run_extra:
                with self.assertRaisesRegex(ValueError, "synthetic provenance incomplete"):
                    main(extra_args)
                run_extra.assert_not_called()
            self.assertFalse(extra_receipt.exists())
            provenance.write_text(original_provenance)
            for variant in ("provenance_0644", "parent_0755", "provenance_symlink"):
                with self.subTest(variant=variant):
                    variant_args = args.copy()
                    variant_receipt = private / (variant + "-after-session.json")
                    variant_args[variant_args.index("--receipt") + 1] = str(variant_receipt)
                    replacement = private / "same-bytes.json"
                    def mutate_private_inputs(*_args, **_kwargs):
                        if variant == "provenance_0644":
                            provenance.chmod(0o644)
                        elif variant == "parent_0755":
                            private.chmod(0o755)
                        else:
                            replacement.write_text(original_provenance)
                            replacement.chmod(0o600)
                            provenance.unlink()
                            provenance.symlink_to(replacement)
                        return complete
                    try:
                        with patch("scripts.g1_exploratory_restore.check_code_revision", return_value="0" * 40), \
                             patch("scripts.g1_exploratory_restore.restore.verify_archive", return_value=binary), \
                             patch("scripts.g1_exploratory_restore.run_session", side_effect=mutate_private_inputs):
                            with self.assertRaisesRegex(ValueError, "private producer input (path|permissions)"):
                                main(variant_args)
                        self.assertFalse(variant_receipt.exists())
                    finally:
                        if provenance.is_symlink():
                            provenance.unlink()
                        provenance.write_text(original_provenance)
                        provenance.chmod(0o600)
                        private.chmod(0o700)

if __name__ == "__main__":
    unittest.main()
