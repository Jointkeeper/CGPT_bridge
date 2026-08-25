from __future__ import annotations

import tempfile
import unittest
import os
from pathlib import Path

from cgpt_bridge.safety import Consent, apply_unified_hunks, atomic_write_text, move_to_trash, resolve_project_path, sha256_file


class SafetyTests(unittest.TestCase):
    def test_resolve_project_path_rejects_traversal_and_secret_names(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "project"
            root.mkdir()
            (root / "safe.txt").write_text("safe", encoding="utf-8")
            (root / ".env").write_text("not-for-bridge", encoding="utf-8")

            self.assertEqual(root / "safe.txt", resolve_project_path(root, "safe.txt"))
            with self.assertRaisesRegex(ValueError, "escapes"):
                resolve_project_path(root, "../outside.txt")
            with self.assertRaisesRegex(ValueError, "(?i)secret"):
                resolve_project_path(root, ".env")

    def test_only_write_consent_exists_in_the_non_ui_core_release(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            consent = Consent(Path(temp))

            with self.assertRaisesRegex(PermissionError, "Writes disabled"):
                consent.require_writes()
            consent.enable_writes()
            consent.require_writes()
            self.assertFalse(hasattr(consent, "enable_ui"))

    def test_move_to_trash_requires_the_current_sha(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "project"
            trash = Path(temp) / "trash"
            root.mkdir()
            asset = root / "asset.png"
            asset.write_bytes(b"example-image")

            with self.assertRaisesRegex(ValueError, "SHA-256"):
                move_to_trash(root, trash, asset, "not-current")
            result = move_to_trash(root, trash, asset, sha256_file(asset))

            self.assertFalse(asset.exists())
            self.assertTrue((trash / result).is_file())

    def test_apply_unified_hunks_applies_context_add_and_remove_lines(self) -> None:
        original = "one\ntwo\nthree\nfour\n"
        patch = "@@ -2,2 +2,2 @@\n two\n-three\n+THREE\n"

        self.assertEqual("one\ntwo\nTHREE\nfour\n", apply_unified_hunks(original, patch))

    def test_apply_unified_hunks_rejects_a_context_mismatch(self) -> None:
        with self.assertRaisesRegex(ValueError, "mismatch"):
            apply_unified_hunks("one\ntwo\n", "@@ -1,1 +1,1 @@\n-not-one\n+ONE\n")

    def test_apply_unified_hunks_preserves_a_missing_trailing_newline(self) -> None:
        original = "one\ntwo"
        patch = "@@ -2 +2 @@\n-two\n+TWO\n"

        self.assertEqual("one\nTWO", apply_unified_hunks(original, patch))

    def test_atomic_write_text_never_leaves_a_partial_file_on_the_target_path(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "nested" / "file.txt"
            atomic_write_text(target, "content")

            self.assertEqual("content", target.read_text(encoding="utf-8"))
            self.assertEqual([], [entry.name for entry in target.parent.iterdir() if entry.name != "file.txt"])

    def test_resolve_project_path_rejects_an_internal_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "project"
            root.mkdir()
            target = root / "target"
            target.mkdir()
            link = root / "linked"
            try:
                os.symlink(target, link, target_is_directory=True)
            except OSError as exc:
                self.skipTest(f"Symlinks are unavailable in this test environment: {exc}")

            with self.assertRaisesRegex(ValueError, "Symlinks"):
                resolve_project_path(root, "linked/file.txt")


if __name__ == "__main__":
    unittest.main()
