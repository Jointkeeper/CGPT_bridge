from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from cgpt_bridge.config import BridgeConfig
from cgpt_bridge.safety import Consent, sha256_file
from cgpt_bridge.transactions import TransactionService


class TransactionServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "project"
        self.root.mkdir()
        config = BridgeConfig.initialize(Path(self.temp.name) / "config.json")
        config.add_project("demo", self.root)
        self.consent = Consent(Path(self.temp.name) / "state")
        self.transactions = TransactionService(config, self.consent)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _write(self, name: str, content: str) -> Path:
        target = self.root / name
        target.write_text(content, encoding="utf-8")
        return target

    # -- consent ---------------------------------------------------------

    def test_apply_transaction_requires_local_write_consent(self) -> None:
        self._write("a.txt", "hello\n")
        with self.assertRaisesRegex(PermissionError, "Writes disabled"):
            self.transactions.apply_transaction("demo", operations=[{"path": "a.txt", "kind": "write", "content": "x"}])

    # -- successful multi-file, multi-operation transaction ---------------

    def test_successful_transaction_writes_and_patches_multiple_files(self) -> None:
        a = self._write("a.txt", "hello a\n")
        b = self._write("b.txt", "line1\nline2\nline3\n")
        self.consent.enable_writes()

        result = self.transactions.apply_transaction(
            "demo",
            operations=[
                {"path": "a.txt", "kind": "write", "content": "updated a\n", "expected_sha256": sha256_file(a)},
                {"path": "b.txt", "kind": "patch_lines", "start_line": 2, "end_line": 2, "replacement": "PATCHED\n", "expected_sha256": sha256_file(b)},
            ],
        )

        self.assertTrue(result["committed"])
        self.assertFalse(result["rolled_back"])
        self.assertEqual(2, len(result["operations"]))
        self.assertEqual("updated a\n", a.read_text(encoding="utf-8"))
        self.assertEqual("line1\nPATCHED\nline3\n", b.read_text(encoding="utf-8"))

    def test_write_kind_creates_a_brand_new_file_without_expected_sha256(self) -> None:
        self.consent.enable_writes()
        result = self.transactions.apply_transaction(
            "demo",
            operations=[{"path": "new.txt", "kind": "write", "content": "fresh\n"}],
        )
        self.assertEqual("fresh\n", (self.root / "new.txt").read_text(encoding="utf-8"))
        self.assertEqual("new.txt", result["operations"][0]["path"])

    # -- rollback on partial failure (core requirement) --------------------

    def test_rollback_restores_earlier_files_exactly_when_a_later_operation_fails(self) -> None:
        a = self._write("a.txt", "hello a\n")
        b = self._write("b.txt", "hello b\n")
        c = self._write("c.txt", "line1\nline2\n")
        original_a, original_b, original_c = a.read_bytes(), b.read_bytes(), c.read_bytes()
        self.consent.enable_writes()

        operations = [
            {"path": "a.txt", "kind": "write", "content": "updated a\n", "expected_sha256": sha256_file(a)},
            {"path": "b.txt", "kind": "write", "content": "updated b\n", "expected_sha256": sha256_file(b)},
            # 3rd operation: end_line is past the end of c.txt -> must raise and trigger rollback.
            {"path": "c.txt", "kind": "patch_lines", "start_line": 1, "end_line": 5, "replacement": "x\n", "expected_sha256": sha256_file(c)},
            {"path": "d.txt", "kind": "write", "content": "should never be written\n"},
        ]

        with self.assertRaisesRegex(ValueError, "outside the file"):
            self.transactions.apply_transaction("demo", operations=operations)

        # First two files must be restored byte-for-byte to their pre-transaction state.
        self.assertEqual(original_a, a.read_bytes())
        self.assertEqual(original_b, b.read_bytes())
        self.assertEqual(original_c, c.read_bytes())
        # The operation after the failing one must never have been applied.
        self.assertFalse((self.root / "d.txt").exists())

    def test_rollback_deletes_a_file_that_did_not_exist_before_the_transaction(self) -> None:
        existing = self._write("existing.txt", "keep me\n")
        original = existing.read_bytes()
        self.consent.enable_writes()

        operations = [
            {"path": "created.txt", "kind": "write", "content": "brand new\n"},
            {"path": "existing.txt", "kind": "patch_lines", "start_line": 1, "end_line": 9, "replacement": "bad\n", "expected_sha256": sha256_file(existing)},
        ]

        with self.assertRaisesRegex(ValueError, "outside the file"):
            self.transactions.apply_transaction("demo", operations=operations)

        self.assertFalse((self.root / "created.txt").exists())
        self.assertEqual(original, existing.read_bytes())

    # -- chained edits to the same file within one call --------------------

    def test_chained_edits_to_the_same_file_reuse_the_in_memory_result(self) -> None:
        target = self._write("chain.txt", "line1\nline2\nline3\nline4\nline5\nline6\n")
        self.consent.enable_writes()

        result = self.transactions.apply_transaction(
            "demo",
            operations=[
                {"path": "chain.txt", "kind": "patch_lines", "start_line": 1, "end_line": 2, "replacement": "A\nB\n", "expected_sha256": sha256_file(target)},
                # No expected_sha256 here: this is a chained edit of the same path within the call.
                {"path": "chain.txt", "kind": "patch_lines", "start_line": 5, "end_line": 6, "replacement": "Y\nZ\n"},
            ],
        )

        self.assertEqual("A\nB\nline3\nline4\nY\nZ\n", target.read_text(encoding="utf-8"))
        self.assertEqual(2, len(result["operations"]))

    # -- apply_patch kind against a real unified diff -----------------------

    def test_apply_patch_kind_applies_a_real_unified_diff(self) -> None:
        target = self._write("patchme.txt", "one\ntwo\nthree\n")
        self.consent.enable_writes()
        patch_text = "@@ -1,3 +1,3 @@\n one\n-two\n+TWO\n three\n"

        result = self.transactions.apply_transaction(
            "demo",
            operations=[{"path": "patchme.txt", "kind": "apply_patch", "patch": patch_text, "expected_sha256": sha256_file(target)}],
        )

        self.assertEqual("one\nTWO\nthree\n", target.read_text(encoding="utf-8"))
        self.assertEqual("apply_patch", result["operations"][0]["kind"])

    def test_apply_patch_kind_rolls_back_on_context_mismatch(self) -> None:
        first = self._write("first.txt", "keep\n")
        second = self._write("second.txt", "one\ntwo\nthree\n")
        original_first = first.read_bytes()
        self.consent.enable_writes()
        bad_patch = "@@ -1,3 +1,3 @@\n one\n-NOT-THERE\n+TWO\n three\n"

        with self.assertRaisesRegex(ValueError, "apply_patch failed"):
            self.transactions.apply_transaction(
                "demo",
                operations=[
                    {"path": "first.txt", "kind": "write", "content": "changed\n", "expected_sha256": sha256_file(first)},
                    {"path": "second.txt", "kind": "apply_patch", "patch": bad_patch, "expected_sha256": sha256_file(second)},
                ],
            )

        self.assertEqual(original_first, first.read_bytes())

    # -- preview_transaction: dry run, never writes -------------------------

    def test_preview_transaction_reports_diff_and_syntax_check_without_writing(self) -> None:
        target = self._write("preview.py", "value = 1\n")
        before_mtime = target.stat().st_mtime_ns
        before_content = target.read_text(encoding="utf-8")

        preview = self.transactions.preview_transaction(
            "demo",
            operations=[
                {"path": "preview.py", "kind": "write", "content": "value = 2\n", "expected_sha256": sha256_file(target)},
            ],
        )

        operation_preview = preview["operations"][0]
        self.assertIn("-value = 1", operation_preview["diff"])
        self.assertIn("+value = 2", operation_preview["diff"])
        self.assertTrue(operation_preview["syntax_ok"])
        self.assertIsNone(operation_preview["syntax_error"])
        self.assertFalse(preview["any_syntax_errors"])
        # Nothing must have actually been written.
        self.assertEqual(before_content, target.read_text(encoding="utf-8"))
        self.assertEqual(before_mtime, target.stat().st_mtime_ns)

    def test_preview_transaction_flags_python_syntax_errors_without_writing(self) -> None:
        target = self._write("broken.py", "value = 1\n")
        before_content = target.read_text(encoding="utf-8")

        preview = self.transactions.preview_transaction(
            "demo",
            operations=[
                {"path": "broken.py", "kind": "write", "content": "def broken(:\n    pass\n", "expected_sha256": sha256_file(target)},
            ],
        )

        operation_preview = preview["operations"][0]
        self.assertFalse(operation_preview["syntax_ok"])
        self.assertIsNotNone(operation_preview["syntax_error"])
        self.assertTrue(preview["any_syntax_errors"])
        self.assertEqual(before_content, target.read_text(encoding="utf-8"))

    def test_preview_transaction_does_not_require_write_consent(self) -> None:
        target = self._write("readonly.txt", "hi\n")
        # Consent is never enabled in this test - preview must still work.
        preview = self.transactions.preview_transaction(
            "demo",
            operations=[{"path": "readonly.txt", "kind": "write", "content": "bye\n", "expected_sha256": sha256_file(target)}],
        )
        self.assertEqual(1, len(preview["operations"]))
        self.assertEqual("hi\n", (self.root / "readonly.txt").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
