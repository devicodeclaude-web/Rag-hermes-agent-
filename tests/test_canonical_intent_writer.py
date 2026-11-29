"""Intent-only canonical append: no Qdrant or confirmation writer."""
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import tempfile
import types
import sys
import unittest
from unittest.mock import patch

from rag_hermes.canonical_registry import (
    CanonicalDocumentRegistry, CanonicalStoreError,
    verify_anchor_recovery_candidate,
)
from rag_hermes.ingestion import Document
from rag_hermes.token_chunking_profile import LockedTokenChunker


class Core:
    def encode(self, text, **kwargs):
        class Encoding:
            pass
        result = Encoding()
        words = text.split()
        result.ids = list(range(len(words)))
        pos = 0
        result.offsets = []
        for word in words:
            start = text.index(word, pos)
            result.offsets.append((start, start + len(word)))
            pos = start + len(word)
        return result


class IntentWriterTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.registry = CanonicalDocumentRegistry(self.root)
        self.doc = Document("doc", "one two three four", "alpha", "private", "alice",
                            (), (), 1, 1, "file:///doc", 1)
        tokenizer_path = self.root / "tokenizer.json"
        tokenizer_path.write_bytes(b"unit-test-tokenizer")
        digest = hashlib.sha256(tokenizer_path.read_bytes()).hexdigest()
        lock_path = self.root / "lock.json"
        lock_path.write_text(json.dumps({"repo_id": "BAAI/bge-reranker-v2-m3",
                                         "revision": "a" * 40,
                                         "files": [{"path": "tokenizer.json", "sha256": digest}]}))
        self.generation = {"qdrant_origin": "https://qdrant.example", "collection": "physical-1",
                           "generation_uuid": "12345678-1234-4234-8234-123456789abc",
                           "operator_receipt_sha256": "c" * 64}
        self.lock_path = lock_path
        self.tokenizer_path = tokenizer_path
        with (patch("rag_hermes.token_chunking_profile._APPROVED_REVISION", "a" * 40),
              patch("rag_hermes.token_chunking_profile._APPROVED_TOKENIZER_SHA256", digest),
              patch("rag_hermes.token_chunking_profile.metadata.version", return_value="0.22.2"),
              patch.dict(sys.modules, {"tokenizers": types.SimpleNamespace(Tokenizer=types.SimpleNamespace(from_str=lambda raw: Core()))})):
            self.chunker = LockedTokenChunker(lock_path=lock_path, tokenizer_path=tokenizer_path,
                                              max_passage_tokens=2, overlap_tokens=0)
        self.chunks = self.chunker(self.doc)

    def append(self, *, doc=None, chunks=None, chunker=None, generation=None):
        return self.registry.register_with_ingestion_intent(
            self.doc if doc is None else doc, self.chunks if chunks is None else chunks,
            chunker=self.chunker if chunker is None else chunker,
            generation=self.generation if generation is None else generation,
        )

    def test_intent_writer_does_not_return_document_text_or_acl_in_a_loggable_value(self):
        result = self.append()
        self.assertNotIn(self.doc.content, repr(result))
        self.assertNotIn(self.doc.source_uri, repr(result))
        self.assertNotIn(self.generation["operator_receipt_sha256"], repr(result))
        self.assertEqual(result.document_record_index, 1)
        self.assertEqual(result.intent_record_index, 2)

    def test_v2_historical_line_cannot_later_be_given_an_intent(self):
        self.registry.register(self.doc)
        anchor = json.loads(self.registry.anchor_path.read_text())
        anchor["schema_version"] = 2
        self.registry.anchor_path.write_text(json.dumps(anchor))
        before = self.registry.path.read_bytes()
        self.assertFalse(hasattr(self.registry, "append_ingestion_intent"))
        result = self.append()
        lines = self.registry.path.read_bytes().splitlines(keepends=True)
        self.assertEqual(lines[0], before)
        self.assertEqual(result.document_record_index, 2)
        self.assertEqual(result.intent_record_index, 3)
        self.assertEqual(json.loads(lines[2])["document_line_sha256"], hashlib.sha256(lines[1]).hexdigest())
        # The new line is pending_ingestion, so its anchor is bumped to v4.
        self.assertEqual(json.loads(self.registry.anchor_path.read_text())["schema_version"], 4)

    def test_appends_exact_fresh_document_and_complete_manifest(self):
        self.append()
        lines = self.registry.path.read_text().splitlines()
        self.assertEqual(len(lines), 2)
        event = json.loads(lines[1])
        self.assertEqual(event["kind"], "ingestion_intent")
        self.assertEqual(event["document_record_index"], 1)
        self.assertEqual(event["document_line_sha256"], hashlib.sha256((lines[0] + "\n").encode()).hexdigest())
        self.assertEqual(len(event["points"]), len(self.chunks))
        self.assertEqual(json.loads(self.registry.anchor_path.read_text())["records"], 2)
        # An intent-only write (no confirmation) persists the document line as
        # pending_ingestion: it is quarantined/invisible until confirmed.
        self.assertIsNone(CanonicalDocumentRegistry(self.root).source("doc"))

    def test_incomplete_supplied_manifest_refused_before_anchor_or_append(self):
        self.registry.register(self.doc)
        before = (self.registry.path.read_bytes(), self.registry.anchor_path.read_bytes())
        with self.assertRaises(ValueError):
            self.append(chunks=self.chunks[:1])
        self.assertEqual((self.registry.path.read_bytes(), self.registry.anchor_path.read_bytes()), before)

    def test_injected_and_unverified_chunkers_refused_before_append(self):
        self.registry.register(self.doc)
        before = self.registry.path.read_bytes()
        with self.assertRaises(ValueError):
            self.append(chunker=lambda document: self.chunks)
        with self.assertRaises(ValueError):
            self.append(chunker=object())
        injected = LockedTokenChunker(lock_path=self.lock_path, tokenizer_path=self.tokenizer_path,
                                      tokenizer=lambda text, **kwargs: {},
                                      max_passage_tokens=2, overlap_tokens=0)
        with self.assertRaises(ValueError):
            self.append(chunker=injected)
        self.assertEqual(self.registry.path.read_bytes(), before)

    def test_stale_revision_and_wrong_owner_refused(self):
        self.registry.register(self.doc)
        before = self.registry.path.read_bytes()
        with self.assertRaises(ValueError):
            self.append(doc=replace(self.doc, doc_version=0))
        with self.assertRaises(PermissionError):
            self.append(doc=replace(self.doc, owner_id="other"))
        self.assertEqual(self.registry.path.read_bytes(), before)

    def test_other_document_already_registered_does_not_block_new_ingestion(self):
        self.registry.register(replace(self.doc, document_id="other"))
        result = self.append()
        self.assertEqual((result.document_record_index, result.intent_record_index), (2, 3))
        self.assertIsNotNone(self.registry.source("other"))

    def test_invalid_generation_refused_before_anchor(self):
        self.registry.register(self.doc)
        before = (self.registry.path.read_bytes(), self.registry.anchor_path.read_bytes())
        with self.assertRaises(ValueError):
            self.append(generation={**self.generation, "operator_receipt_sha256": "invalid"})
        self.assertEqual((self.registry.path.read_bytes(), self.registry.anchor_path.read_bytes()), before)

    def test_preexisting_reencoded_document_line_cannot_be_used_as_original_intent_line(self):
        self.registry.register(self.doc)
        line = self.registry.path.read_text().strip()
        # A valid but noncanonical re-encoding cannot be the exact line emitted
        # by register, even if the local anchor is recomputed alongside it.
        # Keep it single-line while varying only whitespace/key separators.
        rewritten = json.dumps(json.loads(line), separators=(", ", ": ")) + "\n"
        self.registry.path.write_text(rewritten)
        anchor = json.loads(self.registry.anchor_path.read_text())
        anchor["digest"] = hashlib.sha256(rewritten.encode()).hexdigest()
        self.registry.anchor_path.write_text(json.dumps(anchor))
        result = self.append()
        self.assertEqual(result.document_record_index, 2)
        self.assertEqual(json.loads(self.registry.path.read_text().splitlines()[2])["document_line_sha256"],
                         hashlib.sha256(self.registry.path.read_bytes().splitlines(keepends=True)[1]).hexdigest())

    def test_no_separate_append_callable_after_original_ingest(self):
        self.registry.register(self.doc)
        self.assertFalse(hasattr(self.registry, "append_ingestion_intent"))
        self.assertEqual(len(self.registry.path.read_text().splitlines()), 1)

    def test_equivalent_reimport_is_a_new_line_with_its_own_intent(self):
        self.append()
        second = self.append()
        self.assertEqual(second.document_record_index, 3)
        self.assertEqual(len(self.registry.path.read_text().splitlines()), 4)
        # Both reimports are intent-only (unconfirmed): the latest line is
        # pending, so the document stays quarantined/invisible.
        self.assertIsNone(CanonicalDocumentRegistry(self.root).source("doc"))

    def test_error_after_anchor_before_append_refuses_restart(self):
        real_fdopen = __import__("os").fdopen
        def failed_write(fd, mode, **kwargs):
            if mode == "ab":
                raise OSError("injected after anchor before append")
            return real_fdopen(fd, mode, **kwargs)
        with patch("rag_hermes.canonical_registry.os.fdopen", side_effect=failed_write):
            with self.assertRaises(CanonicalStoreError):
                self.append()
        with self.assertRaises(CanonicalStoreError):
            CanonicalDocumentRegistry(self.root)
        with self.assertRaises(CanonicalStoreError):
            self.registry.source("doc")

    # --- Quarantaine durable d'ingestion originale (issue #71) ---

    def test_intent_only_writer_quarantines_until_confirmed(self):
        result = self.append()
        self.assertEqual(result.intent_record_index, 2)
        # No confirmation: the line stays pending and invisible, including a
        # pre-opened reader and a fresh process (durable, replayed quarantine).
        for registry in (self.registry, CanonicalDocumentRegistry(self.root)):
            self.assertIsNone(registry.source("doc"))
            self.assertIsNone(registry.authority.policy_for("doc"))
        first = json.loads(self.registry.path.read_text().splitlines()[0])
        self.assertEqual(first["state"], "pending_ingestion")

    def test_crash_after_pending_line_before_intent_leaves_invisible_orphan(self):
        real = self.registry._append_anchored_line
        calls = {"n": 0}

        def crash_before_intent(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 2:
                raise RuntimeError("simulated crash before the intent line")
            return real(*args, **kwargs)

        with patch.object(self.registry, "_append_anchored_line", crash_before_intent):
            with self.assertRaises(RuntimeError):
                self.append()
        # Only the pending document line reached disk, with its own anchor.
        self.assertEqual(len(self.registry.path.read_text().splitlines()), 1)
        fresh = CanonicalDocumentRegistry(self.root)
        self.assertIsNone(fresh.source("doc"))
        self.assertIsNone(fresh.authority.policy_for("doc"))

    def test_identical_reimport_quarantines_a_previously_active_document(self):
        self.registry.register(self.doc)
        self.assertEqual(self.registry.source("doc"), self.doc)
        # A byte-identical reimport through the original-ingestion path writes
        # a fresh pending line: the previously active document is re-quarantined
        # until its OWN confirmation.
        self.append()
        self.assertIsNone(CanonicalDocumentRegistry(self.root).source("doc"))

    def test_register_cannot_unquarantine_a_pending_document(self):
        self.append()  # pending orphan
        self.assertIsNone(self.registry.source("doc"))
        with self.assertRaises(ValueError):
            self.registry.register(self.doc)
        # The store is unchanged and the document stays quarantined.
        self.assertEqual(len(self.registry.path.read_text().splitlines()), 2)
        self.assertIsNone(CanonicalDocumentRegistry(self.root).source("doc"))

    def test_pending_document_makes_last_active_manifest_fail_closed(self):
        self.append()  # pending orphan
        # The audit/reconciliation gate must fail closed on a pending document:
        # never declare concordance, never treat its points as tombstoned.
        with self.assertRaises(CanonicalStoreError):
            self.registry.last_active_manifest()
        with self.assertRaises(CanonicalStoreError):
            CanonicalDocumentRegistry(self.root).last_active_manifest()

    def test_pending_history_requires_v4_anchor_and_refuses_v3(self):
        self.append()  # [pending-doc, intent]
        anchor = json.loads(self.registry.anchor_path.read_text())
        self.assertEqual(anchor["schema_version"], 4)
        # Downgrading the anchor to v3 over a pending prefix is refused.
        anchor["schema_version"] = 3
        self.registry.anchor_path.write_text(json.dumps(anchor))
        with self.assertRaises(CanonicalStoreError):
            CanonicalDocumentRegistry(self.root)

    def test_ahead_anchor_recovery_accepts_a_pending_candidate_line(self):
        self.append()  # [pending-doc, intent]
        pending_line = self.registry.path.read_bytes().splitlines(keepends=True)[0]
        record = json.loads(pending_line)
        self.assertEqual(record["state"], "pending_ingestion")
        # Simulate a crash that published the anchor for the pending document
        # line (records=1) but lost the line itself: the anchor is one record
        # ahead and the pending candidate must fill it under a v4 anchor.
        running = hashlib.sha256()
        running.update(pending_line)
        anchor = {
            "schema_version": 4, "records": 1, "digest": running.hexdigest(),
            "documents": {record["document_id"]: {
                "doc_version": record["doc_version"],
                "acl_version": record["acl_version"], "state": record["state"],
            }},
        }
        self.registry.path.write_bytes(b"")
        self.registry.anchor_path.write_text(json.dumps(anchor))
        verify_anchor_recovery_candidate(self.root, pending_line)
        # A v3 anchor cannot attest a pending candidate (v3-on-v4-prefix).
        anchor["schema_version"] = 3
        anchor["documents"][record["document_id"]]["state"] = "active"
        self.registry.anchor_path.write_text(json.dumps(anchor))
        with self.assertRaises(CanonicalStoreError):
            verify_anchor_recovery_candidate(self.root, pending_line)

    def test_inactive_document_cannot_be_reingested_into_pending(self):
        # Garde porteuse : ré-ingérer un document RÉVOQUÉ (inactive) le ferait
        # renaître `active` via la confirmation (inactive → pending → active),
        # contournant l'interdit de réactivation. L'acl_version non régressant
        # (2 == 2 après mark_inactive) isole bien la transition inactive→pending
        # au lieu de buter sur le contrôle de version.
        self.registry.register(self.doc)
        self.registry.mark_inactive("doc", owner_id="alice")
        self.assertIsNone(self.registry.source("doc"))
        before = self.registry.path.read_bytes()
        with self.assertRaises(ValueError):
            self.append(doc=replace(self.doc, state="active", acl_version=2))
        # Aucune ligne pending écrite ; le document reste révoqué et invisible.
        self.assertEqual(self.registry.path.read_bytes(), before)
        self.assertIsNone(CanonicalDocumentRegistry(self.root).source("doc"))

