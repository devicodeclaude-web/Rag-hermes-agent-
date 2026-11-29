"""Shared, no-create document lease for the dry-run half-failure preflight.

The preflight must never create a lock file, directory, registry or anchor. If
the cooperative lock is absent, acquiring it would be a mutation, so the lease
is refused as DocumentLeaseUnavailable and the caller renders an explicitly
non-authoritative (non opposable) diagnostic instead.
"""
from __future__ import annotations

import multiprocessing
import os
import tempfile
import unittest
from pathlib import Path

from rag_hermes.qdrant_write_lock import (
    _lock_filename,
    DocumentLeaseUnavailable,
    DocumentWriteLockTimeout,
    document_read_lease,
    document_write_lock,
)


def _try_fifo_read(directory: str) -> None:
    try:
        with document_read_lease(directory, "chunks", "alpha", "doc", timeout=0):
            raise AssertionError("a FIFO cannot be a lease")
    except OSError:
        return  # rejected without blocking


class DocumentReadLeaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        # Deliberately NOT created: the lease must never create it.
        self.root = Path(self.temp.name) / "locks"
        self.collection, self.tenant, self.document = "chunks", "alpha", "doc"

    def _listing(self):
        return sorted(p.name for p in self.root.iterdir()) if self.root.exists() else None

    def test_absent_directory_is_non_authoritative_and_creates_nothing(self):
        with self.assertRaises(DocumentLeaseUnavailable):
            with document_read_lease(self.root, self.collection, self.tenant, self.document):
                self.fail("a shared lease must not acquire when the directory is absent")
        self.assertFalse(self.root.exists())

    def test_absent_lock_file_is_non_authoritative_and_creates_nothing(self):
        self.root.mkdir(mode=0o700)
        with self.assertRaises(DocumentLeaseUnavailable):
            with document_read_lease(self.root, self.collection, self.tenant, self.document):
                self.fail("a shared lease must not create the missing lock file")
        self.assertEqual(self._listing(), [])

    def test_shared_lease_reads_an_existing_lock_without_mutating_it(self):
        # The exclusive writer is what legitimately creates the lock file.
        with document_write_lock(self.root, self.collection, self.tenant, self.document, timeout=5):
            pass
        listing = self._listing()
        self.assertEqual(len(listing), 1)
        before = (self.root / listing[0]).read_bytes()
        with document_read_lease(self.root, self.collection, self.tenant, self.document, timeout=5):
            pass
        self.assertEqual(self._listing(), listing)
        self.assertEqual((self.root / listing[0]).read_bytes(), before)

    def test_existing_fifo_lock_is_rejected_without_blocking(self):
        self.root.mkdir(mode=0o700)
        path = self.root / _lock_filename(self.collection, self.tenant, self.document)
        os.mkfifo(path, mode=0o600)
        worker = multiprocessing.get_context("spawn").Process(target=_try_fifo_read, args=(str(self.root),))
        worker.start()
        try:
            worker.join(timeout=3)
            self.assertFalse(worker.is_alive(), "O_RDONLY on FIFO blocked before flock timeout")
            self.assertEqual(worker.exitcode, 0)
        finally:
            if worker.is_alive():
                worker.kill()
                worker.join(timeout=3)
        self.assertTrue(path.is_fifo())

    def test_two_shared_leases_are_compatible(self):
        with document_write_lock(self.root, self.collection, self.tenant, self.document, timeout=5):
            pass
        with document_read_lease(self.root, self.collection, self.tenant, self.document, timeout=0):
            with document_read_lease(self.root, self.collection, self.tenant, self.document, timeout=0):
                pass

    def test_exclusive_writer_excludes_a_shared_reader(self):
        with document_write_lock(self.root, self.collection, self.tenant, self.document, timeout=5):
            with self.assertRaises(DocumentWriteLockTimeout):
                with document_read_lease(self.root, self.collection, self.tenant, self.document, timeout=0):
                    self.fail("a shared reader must not acquire under an exclusive writer")

    def test_a_held_shared_reader_excludes_an_exclusive_writer(self):
        with document_write_lock(self.root, self.collection, self.tenant, self.document, timeout=5):
            pass
        with document_read_lease(self.root, self.collection, self.tenant, self.document, timeout=5):
            with self.assertRaises(DocumentWriteLockTimeout):
                with document_write_lock(self.root, self.collection, self.tenant, self.document, timeout=0):
                    self.fail("an exclusive writer must not acquire under a shared reader")


if __name__ == "__main__":
    unittest.main()
