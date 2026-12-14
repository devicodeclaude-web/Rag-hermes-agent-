"""AttachmentStore: owner-bound, text-only, bounded; no cross-principal leak."""
from __future__ import annotations

import unittest

from rag_hermes.acl import AuthorizationContext
from rag_hermes.attachments import (
    AttachmentCapacityError, AttachmentInvalid, AttachmentNotFound, AttachmentStore,
)

ALICE = AuthorizationContext("alpha", "alice", (), 0)
BOB = AuthorizationContext("alpha", "bob", (), 0)
CAROL = AuthorizationContext("beta", "carol", (), 0)


class AttachmentStoreTests(unittest.TestCase):
    def test_owner_can_add_and_read(self) -> None:
        store = AttachmentStore()
        att = store.add("notes.txt", "contenu secret", context=ALICE)
        self.assertTrue(att.attachment_id)
        self.assertEqual(att.filename, "notes.txt")
        self.assertEqual(store.read(att.attachment_id, context=ALICE),
                         ("notes.txt", "contenu secret"))

    def test_other_user_same_tenant_cannot_read(self) -> None:
        store = AttachmentStore()
        att = store.add("notes.txt", "contenu", context=ALICE)
        with self.assertRaises(AttachmentNotFound):
            store.read(att.attachment_id, context=BOB)

    def test_other_tenant_cannot_read(self) -> None:
        store = AttachmentStore()
        att = store.add("notes.txt", "contenu", context=ALICE)
        with self.assertRaises(AttachmentNotFound):
            store.read(att.attachment_id, context=CAROL)

    def test_unknown_id_is_not_found(self) -> None:
        store = AttachmentStore()
        with self.assertRaises(AttachmentNotFound):
            store.read("nope", context=ALICE)

    def test_owner_can_delete_and_then_read_fails(self) -> None:
        store = AttachmentStore()
        att = store.add("f.txt", "x", context=ALICE)
        store.delete(att.attachment_id, context=ALICE)
        with self.assertRaises(AttachmentNotFound):
            store.read(att.attachment_id, context=ALICE)

    def test_foreign_delete_does_not_remove(self) -> None:
        store = AttachmentStore()
        att = store.add("f.txt", "x", context=ALICE)
        with self.assertRaises(AttachmentNotFound):
            store.delete(att.attachment_id, context=BOB)
        # Still readable by the real owner.
        self.assertEqual(store.read(att.attachment_id, context=ALICE)[1], "x")

    def test_binary_content_rejected(self) -> None:
        store = AttachmentStore()
        with self.assertRaises(AttachmentInvalid):
            store.add("f.bin", "ab\x00cd", context=ALICE)

    def test_non_text_and_empty_content_rejected(self) -> None:
        store = AttachmentStore()
        for bad in (123, b"bytes", "", "   "):
            with self.assertRaises(AttachmentInvalid):
                store.add("f.txt", bad, context=ALICE)  # type: ignore[arg-type]

    def test_oversized_content_rejected(self) -> None:
        store = AttachmentStore(max_content_chars=10)
        with self.assertRaises(AttachmentInvalid):
            store.add("f.txt", "x" * 11, context=ALICE)

    def test_invalid_filename_rejected(self) -> None:
        store = AttachmentStore()
        for bad in ("", "   ", 5, "n" * 300):
            with self.assertRaises(AttachmentInvalid):
                store.add(bad, "contenu", context=ALICE)  # type: ignore[arg-type]

    def test_per_owner_budget_enforced_and_isolated(self) -> None:
        store = AttachmentStore(max_per_owner=2)
        store.add("a", "1", context=ALICE)
        store.add("b", "2", context=ALICE)
        with self.assertRaises(AttachmentCapacityError):
            store.add("c", "3", context=ALICE)
        # Another principal has its own budget.
        self.assertTrue(store.add("a", "1", context=BOB).attachment_id)

    def test_global_budget_enforced(self) -> None:
        store = AttachmentStore(max_per_owner=10, max_total=1)
        store.add("a", "1", context=ALICE)
        with self.assertRaises(AttachmentCapacityError):
            store.add("b", "2", context=BOB)


if __name__ == "__main__":
    unittest.main()
