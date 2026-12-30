"""CPU replay contracts use only synthetic documents; no historical claim."""
import unittest
import tempfile
from pathlib import Path
from rag_hermes.ingestion import Document
from scripts.g1_reconstruct_cpu import replay_chunks, write_private_manifest, check_code_revision, main, validate_document_count

class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.document = Document("doc", "One two three", "tenant", "private", "owner", (), (), 0, 1, "source")
        class TinyTokenizer:
            def __call__(self, text, **kwargs):
                return {"input_ids": [1, 2, 3], "offset_mapping": [(0, 3), (4, 7), (8, 13)]}
        self.tokenizer = TinyTokenizer()

    def test_two_independent_chunker_calls_agree(self):
        chunks, digest = replay_chunks([self.document], self.tokenizer, self.tokenizer,
                                       max_tokens=2, overlap=1, tokenizer_name="test", revision="abc")
        self.assertEqual(len(chunks), 2)
        self.assertEqual(len(digest), 64)

    def test_disagreeing_tokenizer_refuses_candidate(self):
        class Altered:
            def __call__(self, text, **kwargs):
                return {"input_ids": [1, 2, 3], "offset_mapping": [(0, 3), (5, 7), (8, 13)]}
        with self.assertRaisesRegex(ValueError, "tokenizer replay diverges"):
            replay_chunks([self.document], self.tokenizer, Altered(),
                          max_tokens=2, overlap=1, tokenizer_name="test", revision="abc")

    def test_manifest_writes_private_once_outside_repository(self):
        chunks, digest = replay_chunks([self.document], self.tokenizer, self.tokenizer,
                                       max_tokens=2, overlap=1, tokenizer_name="test", revision="abc")
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "repo"
            repo.mkdir()
            destination = Path(td) / "producer-chunks.json"
            write_private_manifest(chunks, destination, repo_root=repo)
            self.assertTrue(destination.is_file())
            self.assertEqual(destination.stat().st_mode & 0o777, 0o600)
            self.assertEqual(len(__import__('json').loads(destination.read_text())), 2)
            with self.assertRaises((FileExistsError, ValueError)):
                write_private_manifest(chunks, destination, repo_root=repo)
            with self.assertRaises(ValueError):
                write_private_manifest(chunks, repo / "leak.json", repo_root=repo)

    def test_revision_and_dirty_worktree_fail_closed(self):
        root = Path(__file__).resolve().parents[1]
        with self.assertRaises(ValueError):
            check_code_revision(root, "0" * 40)
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError):
                check_code_revision(Path(td), "0" * 40)

    def test_cli_fails_before_output_for_wrong_code_sha(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "producer-chunks.json"
            with self.assertRaisesRegex(ValueError, "code SHA differs"):
                main(["--root", str(root), "--tokenizer-dir", td, "--code-sha", "0" * 40,
                      "--manifest-out", str(path)])
            self.assertFalse(path.exists())

    def test_document_count_requires_461_unique(self):
        documents = [self.document] * 461
        with self.assertRaises(ValueError):
            validate_document_count(documents)
        with self.assertRaises(ValueError):
            validate_document_count([self.document])

if __name__ == "__main__":
    unittest.main()
