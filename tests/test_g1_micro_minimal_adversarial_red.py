"""Independent CPU counter-review: RED at a2e82f8, preserved as regressions."""
import errno
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.run_g1_micro_diagnostic import (
    PrivateJournal, _publish_private_report, run_micro_to_private,
)
from tests.test_g1_micro_diagnostic import _BoundFixture, _micro_cases


class BoundPublicationFaults(unittest.TestCase):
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

    def test_cleanup_failure_after_hard_link_does_not_leave_final_report(self):
        """An EIO unlinking the staging name must not leave a final report."""
        unlink = os.unlink
        def fail_only_staging_cleanup(path, *args, **kwargs):
            if str(path).endswith(".partial"):
                raise OSError(errno.EIO, "injected staging cleanup EIO")
            return unlink(path, *args, **kwargs)

        with patch("scripts.run_g1_micro_diagnostic.os.unlink", fail_only_staging_cleanup):
            with self.assertRaisesRegex(OSError, "injected staging cleanup EIO"):
                self.run_bound()
        # The call failed: no completed report may be visible under its final name.
        if self.report.exists():
            self.assertEqual(json.loads(self.report.read_text())["integrity_state"], "verified")
        self.assertFalse(self.report.exists(), "a final report survived a publication failure")
        self.assertTrue(self.journal.exists())

    def test_cleanup_failure_releases_the_private_parent_descriptor(self):
        """An unlink EIO must not leak the parent dirfd on the error path."""
        unlink = os.unlink
        def fail_only_staging_cleanup(path, *args, **kwargs):
            if str(path).endswith(".partial"):
                raise OSError(errno.EIO, "injected staging cleanup EIO")
            return unlink(path, *args, **kwargs)

        before = len(os.listdir("/proc/self/fd"))
        with patch("scripts.run_g1_micro_diagnostic.os.unlink", fail_only_staging_cleanup):
            with self.assertRaises(OSError):
                _publish_private_report(self.report, b'{}\n')
        self.assertEqual(len(os.listdir("/proc/self/fd")), before)
        self.assertFalse(self.report.exists())

    def test_false_count_in_written_marker_is_not_structurally_verified(self):
        """A 0->false mutation on the SAME writer inode is invalid structure."""
        self.fixture.query.points = []  # Real audited path: eight terminal errors, zero generator calls.
        read_written = PrivateJournal.read_written
        def alter_marker_on_same_inode(writer):
            before = self.journal.stat()
            lines = self.journal.read_bytes().splitlines()
            marker = json.loads(lines[-1])
            self.assertEqual(marker["generator_call_count"], 0)
            marker["generator_call_count"] = False  # JSON bool != required integer.
            lines[-1] = json.dumps(marker, sort_keys=True).encode("utf-8")
            self.journal.write_bytes(b"\n".join(lines) + b"\n")
            after = self.journal.stat()
            self.assertEqual((before.st_dev, before.st_ino), (after.st_dev, after.st_ino))
            return read_written(writer)

        with patch.object(PrivateJournal, "read_written", alter_marker_on_same_inode):
            with self.assertRaises(ValueError, msg="malformed marker must block final publication"):
                self.run_bound()
        self.assertFalse(self.report.exists())
