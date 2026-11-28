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

from rag_hermes.canonical_registry import CanonicalDocumentRegistry, CanonicalStoreError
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
        self.registry.register(self.doc)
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
        return self.registry.append_ingestion_intent(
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
        self.assertEqual(CanonicalDocumentRegistry(self.root).source("doc"), self.doc)

    def test_incomplete_supplied_manifest_refused_before_anchor_or_append(self):
        before = (self.registry.path.read_bytes(), self.registry.anchor_path.read_bytes())
        with self.assertRaises(ValueError):
            self.append(chunks=self.chunks[:1])
        self.assertEqual((self.registry.path.read_bytes(), self.registry.anchor_path.read_bytes()), before)

    def test_injected_and_unverified_chunkers_refused_before_append(self):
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
        before = self.registry.path.read_bytes()
        with self.assertRaises(ValueError):
            self.append(doc=replace(self.doc, doc_version=2))
        with self.assertRaises(ValueError):
            self.append(doc=replace(self.doc, owner_id="other"))
        self.assertEqual(self.registry.path.read_bytes(), before)

    def test_other_document_interleaving_refused_even_when_revision_matches(self):
        self.registry.register(replace(self.doc, document_id="other"))
        before = (self.registry.path.read_bytes(), self.registry.anchor_path.read_bytes())
        with self.assertRaises(ValueError):
            self.append()
        self.assertEqual((self.registry.path.read_bytes(), self.registry.anchor_path.read_bytes()), before)

    def test_invalid_generation_refused_before_anchor(self):
        before = (self.registry.path.read_bytes(), self.registry.anchor_path.read_bytes())
        with self.assertRaises(ValueError):
            self.append(generation={**self.generation, "operator_receipt_sha256": "invalid"})
        self.assertEqual((self.registry.path.read_bytes(), self.registry.anchor_path.read_bytes()), before)

    def test_reencoded_document_line_is_not_a_fresh_canonical_append(self):
        line = self.registry.path.read_text().strip()
        # A valid but noncanonical re-encoding cannot be the exact line emitted
        # by register, even if the local anchor is recomputed alongside it.
        # Keep it single-line while varying only whitespace/key separators.
        rewritten = json.dumps(json.loads(line), separators=(", ", ": ")) + "\n"
        self.registry.path.write_text(rewritten)
        anchor = json.loads(self.registry.anchor_path.read_text())
        anchor["digest"] = hashlib.sha256(rewritten.encode()).hexdigest()
        self.registry.anchor_path.write_text(json.dumps(anchor))
        with self.assertRaises(ValueError):
            self.append()

    def test_second_identical_intent_refused_not_duplicated(self):
        self.append()
        before = self.registry.path.read_bytes()
        with self.assertRaises(ValueError):
            self.append()
        self.assertEqual(self.registry.path.read_bytes(), before)

    def test_equivalent_reimport_is_a_new_line_with_its_own_intent(self):
        self.append()
        self.registry.register(self.doc)
        second = self.append()
        self.assertEqual(second.document_record_index, 3)
        self.assertEqual(len(self.registry.path.read_text().splitlines()), 4)
        self.assertEqual(CanonicalDocumentRegistry(self.root).source("doc"), self.doc)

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
