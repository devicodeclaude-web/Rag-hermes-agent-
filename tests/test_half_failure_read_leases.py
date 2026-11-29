"""Read-only, no-create dual lease for issue #71 preflight."""
from __future__ import annotations

import fcntl
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from rag_hermes.canonical_registry import (
    CanonicalDocumentRegistry, CanonicalReadLeaseUnavailable,
)
from rag_hermes.half_failure_preflight import half_failure_read_leases
from rag_hermes.qdrant_write_lock import DocumentLeaseUnavailable, document_write_lock
from rag_hermes.ingestion import Document


class HalfFailureReadLeasesTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = self.root / "canonical"
        self.store.mkdir(mode=0o700)
        self.locks = self.root / "document-locks"
        self.tenant, self.doc, self.collection = "alpha", "doc", "physical"

    def prepare(self):
        registry = CanonicalDocumentRegistry(self.store)
        registry.register(Document("doc", "secret", "alpha", "private", "alice",
                                   (), (), 1, 1, "local://doc"))
        with document_write_lock(self.locks, self.collection, self.tenant, self.doc):
            pass
        return registry

    def test_both_existing_shared_leases_are_held_together_without_mutation(self):
        registry = self.prepare()
        before = {p: p.read_bytes() for d in (self.store, self.locks) for p in d.iterdir()}
        with half_failure_read_leases(self.store, self.locks, self.collection, self.tenant, self.doc):
            self.assertEqual(registry.documents()[self.doc].state, "active")
            for lock in (self.store / "canonical_transaction.lock", *self.locks.iterdir()):
                fd = os.open(lock, os.O_RDONLY)
                try:
                    with self.assertRaises(BlockingIOError):
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                finally:
                    os.close(fd)
        after = {p: p.read_bytes() for d in (self.store, self.locks) for p in d.iterdir()}
        self.assertEqual(before, after)

    def test_document_acquisition_starts_only_after_canonical_lease(self):
        self.prepare()
        from rag_hermes import half_failure_preflight as module
        actual_document_lease = module.document_read_lease

        def check_order(*args, **kwargs):
            fd = os.open(self.store / "canonical_transaction.lock", os.O_RDONLY)
            try:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            finally:
                os.close(fd)
            return actual_document_lease(*args, **kwargs)

        with patch("rag_hermes.half_failure_preflight.document_read_lease", side_effect=check_order):
            with half_failure_read_leases(self.store, self.locks, self.collection, self.tenant, self.doc):
                pass

    def test_contended_document_lock_is_non_opposable_and_releases_canonical(self):
        self.prepare()
        path = next(self.locks.iterdir())
        holder = os.open(path, os.O_RDONLY)
        try:
            fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(DocumentLeaseUnavailable):
                with half_failure_read_leases(self.store, self.locks, self.collection, self.tenant, self.doc):
                    self.fail("document lock is contended")
        finally:
            os.close(holder)
        fd = os.open(self.store / "canonical_transaction.lock", os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(fd)

    def test_missing_canonical_lock_never_creates_document_lock(self):
        with self.assertRaises(CanonicalReadLeaseUnavailable):
            with half_failure_read_leases(self.store, self.locks, self.collection, self.tenant, self.doc):
                self.fail("missing canonical lock must be refused first")
        self.assertEqual(tuple(self.store.iterdir()), ())
        self.assertFalse(self.locks.exists())

    def test_missing_document_lock_releases_canonical_lease(self):
        registry = CanonicalDocumentRegistry(self.store)
        registry.register(Document("doc", "secret", "alpha", "private", "alice",
                                   (), (), 1, 1, "local://doc"))
        with self.assertRaises(DocumentLeaseUnavailable):
            with half_failure_read_leases(self.store, self.locks, self.collection, self.tenant, self.doc):
                self.fail("missing document lock must be refused")
        self.assertFalse(self.locks.exists())
        fd = os.open(self.store / "canonical_transaction.lock", os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(fd)
