"""Third independent CPU-only minimal-contract boundary counter-review at ee91ffb."""
import errno
import fcntl
import json
import os
import stat
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.run_g1_micro_diagnostic import (
    IDS, PrivateJournal, read_private_journal, run_micro_to_private,
)
from tests.test_g1_micro_diagnostic import _BoundFixture, _micro_cases


class BoundJournalCloseCommitBoundary(unittest.TestCase):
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

    def test_writer_close_error_after_report_commit_does_not_turn_success_into_failure(self):
        """Linux close EIO after fd release cannot retract an already committed report."""
        close = os.close
        injected = []
        before = set(os.listdir("/proc/self/fd"))

        def fail_journal_writer_close(fd):
            if (self.report.exists() and not injected
                    and stat.S_ISREG(os.fstat(fd).st_mode)
                    and os.path.samefile(f"/proc/self/fd/{fd}", self.journal)):
                injected.append(fd)
                close(fd)  # Simulate Linux close returning EIO after fd release.
                raise OSError(errno.EIO, "injected journal writer close EIO")
            return close(fd)

        with patch("scripts.run_g1_micro_diagnostic.os.close", fail_journal_writer_close):
            try:
                result = self.run_bound()
            except OSError as exc:
                self.assertEqual(len(injected), 1)
                self.assertTrue(self.report.exists(), "failure occurred before commit")
                self.assertEqual(json.loads(self.report.read_text())["integrity_state"], "verified")
                self.assertEqual(self.report.stat().st_mode & 0o777, 0o600)
                self.assertEqual(read_private_journal(self.journal)["call_case_ids"], list(IDS))
                self.assertEqual(set(os.listdir("/proc/self/fd")) - before, set())
                self.fail(f"post-commit writer close raised with verified final report visible: {exc}")
        # Closing the writer before publication is also correct: do not require
        # a post-commit cleanup callback that a better design can avoid entirely.
        self.assertEqual(result["integrity_state"], "verified")
        self.assertEqual(json.loads(self.report.read_text())["integrity_state"], "verified")
        self.assertEqual(set(os.listdir("/proc/self/fd")) - before, set())

    def test_writer_close_error_before_report_commit_leaves_no_final_report(self):
        """An error closing the writer must be resolved before final publication."""
        close = os.close
        injected = []

        def fail_writer_close(fd):
            if (not injected and stat.S_ISREG(os.fstat(fd).st_mode)
                    and fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE == os.O_WRONLY
                    and os.path.samefile(f"/proc/self/fd/{fd}", self.journal)):
                injected.append(fd)
                close(fd)
                raise OSError(errno.EIO, "injected writer close before publication")
            return close(fd)

        with patch("scripts.run_g1_micro_diagnostic.os.close", fail_writer_close):
            with self.assertRaisesRegex(OSError, "injected writer close before publication"):
                self.run_bound()
        self.assertEqual(len(injected), 1)
        self.assertFalse(self.report.exists())
        self.assertEqual(read_private_journal(self.journal)["call_case_ids"], list(IDS))

    def test_report_parent_fsync_error_rolls_back_final_without_losing_journal(self):
        fsync = os.fsync
        injected = []
        before = set(os.listdir("/proc/self/fd"))

        def fail_report_parent_fsync(fd):
            if (self.report.exists() and not injected
                    and stat.S_ISDIR(os.fstat(fd).st_mode)
                    and os.path.samefile(f"/proc/self/fd/{fd}", self.base)):
                injected.append(fd)
                raise OSError(errno.EIO, "injected report parent fsync EIO")
            return fsync(fd)

        with patch("scripts.run_g1_micro_diagnostic.os.fsync", fail_report_parent_fsync):
            with self.assertRaisesRegex(OSError, "injected report parent fsync EIO"):
                self.run_bound()
        self.assertEqual(len(injected), 1)
        self.assertFalse(self.report.exists())
        self.assertEqual(read_private_journal(self.journal)["call_case_ids"], list(IDS))
        self.assertFalse(list(self.base.glob("*.partial")))
        self.assertEqual(set(os.listdir("/proc/self/fd")) - before, set())

    def test_report_link_error_does_not_publish_or_abandon_journal(self):
        link = os.link
        injected = []

        def fail_report_link(src, dst, *args, **kwargs):
            if dst == self.report.name:
                injected.append(dst)
                raise OSError(errno.EIO, "injected report link EIO")
            return link(src, dst, *args, **kwargs)

        with patch("scripts.run_g1_micro_diagnostic.os.link", fail_report_link):
            with self.assertRaisesRegex(OSError, "injected report link EIO"):
                self.run_bound()
        self.assertEqual(injected, [self.report.name])
        self.assertFalse(self.report.exists())
        self.assertEqual(read_private_journal(self.journal)["call_case_ids"], list(IDS))
        self.assertFalse(list(self.base.glob("*.partial")))

    def test_journal_write_failure_preserves_prior_acknowledged_record(self):
        write = os.write
        seen = []

        def fail_on_second_journal_write(fd, data):
            if (stat.S_ISREG(os.fstat(fd).st_mode)
                    and os.path.samefile(f"/proc/self/fd/{fd}", self.journal)):
                seen.append(1)
                if len(seen) == 2:
                    raise OSError(errno.EIO, "injected journal write EIO")
            return write(fd, data)

        with patch("scripts.run_g1_micro_diagnostic.os.write", fail_on_second_journal_write):
            with self.assertRaisesRegex(OSError, "injected journal write EIO"):
                self.run_bound()
        self.assertEqual(len(seen), 2)
        self.assertFalse(self.report.exists())
        state = read_private_journal(self.journal)
        self.assertEqual(len(state["records"]), 1)
        self.assertEqual(state["records"][0]["stage"], "retrieval")
        self.assertEqual(state["execution_state"], "interrupted")


if __name__ == "__main__":
    unittest.main()
