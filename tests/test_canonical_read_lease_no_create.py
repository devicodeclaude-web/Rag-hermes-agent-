"""Shared canonical dry-run lease: same inode as writers, never creates state."""
from __future__ import annotations

import fcntl
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from rag_hermes.canonical_registry import (
    CanonicalDocumentRegistry, CanonicalReadLeaseUnavailable,
    canonical_read_lease_no_create,
)
from rag_hermes.ingestion import Document


class CanonicalReadLeaseNoCreateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_existing_transaction_lock_is_shared_readonly_and_excludes_writer(self):
        registry = CanonicalDocumentRegistry(self.root)
        doc = Document("doc", "private text", "alpha", "private", "alice", (), (), 1, 1, "local://doc")
        registry.register(doc)  # Test fixture only: creates canonical lock + journal + anchor.
        before = {p.name: p.read_bytes() for p in self.root.iterdir() if p.is_file()}
        real_open = os.open
        flags_seen = []
        def record_open(path, flags, *args, **kwargs):
            flags_seen.append((str(path), flags))
            return real_open(path, flags, *args, **kwargs)
        with patch("rag_hermes.canonical_registry.os.open", side_effect=record_open):
            with canonical_read_lease_no_create(self.root):
                self.assertEqual(CanonicalDocumentRegistry(self.root).documents()["doc"], doc)
                other = real_open(self.root / "canonical_transaction.lock", os.O_RDONLY)
                try:
                    with self.assertRaises(BlockingIOError):
                        fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
                finally:
                    os.close(other)
        self.assertTrue(flags_seen)
        self.assertTrue(all(not flags & os.O_CREAT and flags & os.O_ACCMODE == os.O_RDONLY
                            for _, flags in flags_seen))
        self.assertEqual({p.name: p.read_bytes() for p in self.root.iterdir() if p.is_file()}, before)

    def test_missing_transaction_lock_is_non_opposable_and_does_not_create_it(self):
        before = tuple(self.root.iterdir())
        with self.assertRaises(CanonicalReadLeaseUnavailable):
            with canonical_read_lease_no_create(self.root):
                self.fail("a missing lock cannot be held")
        self.assertEqual(tuple(self.root.iterdir()), before)

    def test_contended_transaction_lock_fails_closed_without_waiting(self):
        registry = CanonicalDocumentRegistry(self.root)
        registry.register(Document("doc", "text", "alpha", "private", "alice", (), (),
                                   1, 1, "local://doc"))
        lock = self.root / "canonical_transaction.lock"
        holder = os.open(lock, os.O_RDONLY)
        try:
            fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(CanonicalReadLeaseUnavailable):
                with canonical_read_lease_no_create(self.root):
                    self.fail("canonical writer exclusion was ignored")
        finally:
            os.close(holder)

    def test_lock_fstat_failure_is_unavailable_not_raw_os_error(self):
        registry = CanonicalDocumentRegistry(self.root)
        registry.register(Document("doc", "text", "alpha", "private", "alice", (), (),
                                   1, 1, "local://doc"))
        real_fstat = os.fstat
        lock_checks = 0
        def failing_lock_stat(fd):
            nonlocal lock_checks
            if os.readlink(f"/proc/self/fd/{fd}").endswith("/canonical_transaction.lock"):
                lock_checks += 1
                if lock_checks == 2:  # after the ordinary private-file validation
                    raise OSError("injected lock inode failure")
            return real_fstat(fd)
        with patch("rag_hermes.canonical_registry.os.fstat", side_effect=failing_lock_stat):
            with self.assertRaises(CanonicalReadLeaseUnavailable):
                with canonical_read_lease_no_create(self.root):
                    self.fail("unverified inode cannot carry an authoritative lease")
        self.assertEqual(lock_checks, 2)

    def test_hardlinked_transaction_lock_is_ambiguous(self):
        registry = CanonicalDocumentRegistry(self.root)
        registry.register(Document("doc", "text", "alpha", "private", "alice", (), (),
                                   1, 1, "local://doc"))
        os.link(self.root / "canonical_transaction.lock", self.root / "other-link")
        with self.assertRaises(CanonicalReadLeaseUnavailable):
            with canonical_read_lease_no_create(self.root):
                self.fail("hardlinked lock must not produce an authoritative observation")

    def test_untrusted_lock_inode_is_rejected_without_mutation(self):
        lock = self.root / "canonical_transaction.lock"
        lock.symlink_to("missing")
        with self.assertRaises(CanonicalReadLeaseUnavailable):
            with canonical_read_lease_no_create(self.root):
                self.fail("symlink lock cannot be trusted")
        self.assertTrue(lock.is_symlink())
        self.assertFalse((self.root / "missing").exists())
