"""Independent RED counter-review at 1725ef2: real bound G1 path, CPU doubles only.

A successful hard-link and parent fsync must not coexist with a raised
publication error and a final report claiming verified integrity.  We inject
close(2) errors only at the publication boundary, not into the G1 fixture.
"""
import errno
import json
import os
import stat
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.run_g1_micro_diagnostic import run_micro_to_private
from tests.test_g1_micro_diagnostic import _BoundFixture, _micro_cases


class BoundPublicationCloseFaults(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(dir=Path.home())
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.fixture = _BoundFixture(self.base)
        self.addCleanup(self.fixture.stop)
        self.report = self.base / "report.json"
        self.journal = self.base / "journal.jsonl"

    def run_bound(self):
        return run_micro_to_private(
            _micro_cases(), self.fixture.executor(),
            lambda question, evidence: "réponse [S1]",
            self.report, 1200, journal_path=self.journal,
        )

    def test_journal_parent_fsync_error_does_not_leak_writer_fd(self):
        """The constructor creates its file before fsyncing the parent directory."""
        fsync = os.fsync
        injected = []
        before = set(os.listdir("/proc/self/fd"))

        def fail_journal_parent_fsync(fd):
            if self.journal.exists() and not injected and stat.S_ISDIR(os.fstat(fd).st_mode):
                injected.append(fd)
                raise OSError(errno.EIO, "injected journal parent fsync EIO")
            return fsync(fd)

        with patch("scripts.run_g1_micro_diagnostic.os.fsync", fail_journal_parent_fsync):
            with self.assertRaisesRegex(OSError, "injected journal parent fsync EIO"):
                self.run_bound()
        self.assertEqual(len(injected), 1)
        self.assertTrue(self.journal.exists())
        self.assertFalse(self.report.exists())
        leaked = set(os.listdir("/proc/self/fd")) - before
        try:
            self.assertFalse(leaked, "journal writer fd leaked when parent fsync failed")
        finally:
            for fd in leaked:
                if Path(f"/proc/self/fd/{fd}").resolve() == self.journal:
                    os.close(int(fd))

    def test_parent_close_error_after_publication_does_not_leave_final_report(self):
        """Closing the private parent after commit may fail, and raises to caller."""
        close = os.close
        injected = []

        def fail_publication_close(fd):
            if self.report.exists() and not injected and os.path.samefile(
                f"/proc/self/fd/{fd}", self.base
            ):
                injected.append(fd)
                close(fd)  # kernel closed it, then reports an I/O failure
                raise OSError(errno.EIO, "injected private parent close EIO")
            return close(fd)

        with patch("scripts.run_g1_micro_diagnostic.os.close", fail_publication_close):
            with self.assertRaisesRegex(OSError, "injected private parent close EIO"):
                self.run_bound()
        self.assertEqual(len(injected), 1)
        self.assertTrue(self.journal.exists())
        self.assertFalse(
            self.report.exists(),
            "a failed publishing call left a verified final report: "
            + (json.loads(self.report.read_text()).get("integrity_state", "missing")
               if self.report.exists() else "absent"),
        )

    def test_postcommit_cleanup_error_does_not_turn_success_into_failure(self):
        """A second unlink of the already removed staging file is fallible."""
        unlink = os.unlink
        injected = []

        def fail_redundant_cleanup(path, *args, **kwargs):
            if str(path).endswith(".partial") and self.report.exists():
                try:
                    os.stat(path, dir_fd=kwargs.get("dir_fd"), follow_symlinks=False)
                except FileNotFoundError:
                    injected.append(str(path))
                    raise OSError(errno.EIO, "injected redundant cleanup EIO")
            return unlink(path, *args, **kwargs)

        with patch("scripts.run_g1_micro_diagnostic.os.unlink", fail_redundant_cleanup):
            try:
                result = self.run_bound()
            except OSError as exc:
                self.assertEqual(len(injected), 1)
                self.assertEqual(json.loads(self.report.read_text())["integrity_state"], "verified")
                self.fail(f"post-commit cleanup raised despite a verified final report: {exc}")
        self.assertEqual(len(injected), 1)
        self.assertEqual(result["integrity_state"], "verified")
        self.assertEqual(json.loads(self.report.read_text())["integrity_state"], "verified")


if __name__ == "__main__":
    unittest.main()
