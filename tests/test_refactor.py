from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from cgpt_bridge.config import BridgeConfig
from cgpt_bridge.refactor import RefactorService
from cgpt_bridge.safety import Consent, sha256_file


class RefactorServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "project"
        self.root.mkdir()
        config = BridgeConfig.initialize(Path(self.temp.name) / "config.json")
        config.add_project("demo", self.root)
        self.consent = Consent(Path(self.temp.name) / "state")
        self.refactor = RefactorService(config, self.consent)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _write(self, relative: str, content: str) -> Path:
        target = self.root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return target

    # -- find_duplicate_blocks ------------------------------------------------

    def test_find_duplicate_blocks_reports_correct_end_line_for_a_block_starting_partway_through_a_file(self) -> None:
        # The duplicated block has blank lines *inside* it (between statements), which are
        # stripped out before the sliding-line-window hashing runs. A naive end_line computed as
        # `start_line + min_lines - 1` would therefore land short: the 6 surviving (non-blank)
        # lines of the window actually span 8 *original* lines once the internal blanks are put
        # back. The correct approach re-reads the absolute line number of the window's last
        # surviving line directly from the original line list, rather than doing index arithmetic.
        # A preamble of blank lines before the block (in a.py only) additionally verifies that
        # start_line itself is unaffected by leading filtered-out lines.
        #
        # A one-line matching tail ("pass") is appended after the block in both files: the
        # union-find clustering only links a window to its counterpart in the other file once their
        # *next* sliding window also matches, so a duplicate exactly min_lines long never gets
        # linked across files. The tail line itself is not part of the asserted span.
        duplicate_block = (
            "def compute_totals(rows):\n"
            "\n"
            "    total = 0\n"
            "    for row in rows:\n"
            "\n"
            "        total += row.amount\n"
            "        total += row.tax\n"
            "    return total\n"
        )
        tail = "    pass\n"
        preamble = "\n\n\n\n\nimport os\n\n\n"
        self._write("a.py", preamble + duplicate_block + tail)
        self._write("b.py", duplicate_block + tail)

        result = self.refactor.find_duplicate_blocks("demo", min_lines=6, min_chars=20)

        self.assertEqual(1, result["total_clusters"])
        cluster = result["clusters"][0]
        occurrence_a = next(item for item in cluster["occurrences"] if item["path"] == "a.py")
        occurrence_b = next(item for item in cluster["occurrences"] if item["path"] == "b.py")

        # a.py: preamble is 8 lines (5 blank + "import os" + 2 blank), block starts at line 9;
        # the 6 non-blank lines of the block run through line 16 once the 2 internal blanks
        # (lines 10 and 13) are accounted for. A naive start_line + min_lines - 1 would give 14.
        self.assertEqual(9, occurrence_a["start_line"])
        self.assertEqual(16, occurrence_a["end_line"])

        # b.py: block starts at line 1 with no preamble; same internal-blank-line span applies,
        # so the correct end_line is 8, not the naively-offset 6.
        self.assertEqual(1, occurrence_b["start_line"])
        self.assertEqual(8, occurrence_b["end_line"])

    def test_find_duplicate_blocks_ignores_short_or_unique_windows(self) -> None:
        self._write("only.py", "def unique():\n    return 1\n")

        result = self.refactor.find_duplicate_blocks("demo", min_lines=6, min_chars=20)

        self.assertEqual(0, result["total_clusters"])

    # -- project_replace -------------------------------------------------------

    def test_project_replace_dry_run_previews_without_touching_disk(self) -> None:
        self._write("one.txt", "hello world\nhello again\n")
        self._write("two.txt", "nothing here\n")

        result = self.refactor.project_replace("demo", "hello", "goodbye")

        self.assertFalse(result["applied"])
        self.assertEqual(1, result["total_matched_files"])
        self.assertEqual("hello world\nhello again\n", (self.root / "one.txt").read_text(encoding="utf-8"))

    def test_project_replace_apply_requires_consent_then_writes_and_backs_up(self) -> None:
        self._write("one.txt", "hello world\nhello again\n")

        with self.assertRaisesRegex(PermissionError, "Writes disabled"):
            self.refactor.project_replace("demo", "hello", "goodbye", apply=True)

        self.consent.enable_writes()
        result = self.refactor.project_replace("demo", "hello", "goodbye", apply=True)

        self.assertTrue(result["applied"])
        self.assertEqual("goodbye world\ngoodbye again\n", (self.root / "one.txt").read_text(encoding="utf-8"))
        applied = result["applied_files"][0]
        self.assertTrue(Path(applied["backup_path"]).is_file())

    def test_project_replace_apply_rejects_when_nothing_matched(self) -> None:
        self._write("one.txt", "no match here\n")
        self.consent.enable_writes()

        with self.assertRaisesRegex(ValueError, "No files matched"):
            self.refactor.project_replace("demo", "absent", "x", apply=True)

    # -- find_python_references -------------------------------------------------

    def test_find_python_references_distinguishes_definition_from_call_sites_across_files(self) -> None:
        self._write("lib.py", "def compute(value):\n    return value + 1\n")
        self._write("main.py", "from lib import compute\n\nresult = compute(41)\n")

        result = self.refactor.find_python_references("demo", "compute")

        kinds_by_path = {(item["path"], item["kind"]) for item in result["references"]}
        self.assertIn(("lib.py", "definition"), kinds_by_path)
        self.assertIn(("main.py", "import"), kinds_by_path)
        self.assertIn(("main.py", "read"), kinds_by_path)
        self.assertEqual(1, result["counts_by_kind"]["definition"])

    def test_find_python_references_rejects_malformed_symbol(self) -> None:
        with self.assertRaisesRegex(ValueError, "identifier"):
            self.refactor.find_python_references("demo", "not a symbol!")

    # -- find_related_tests -------------------------------------------------------

    def test_find_related_tests_maps_a_source_file_to_a_test_file_that_references_its_symbol(self) -> None:
        self._write("pkg/lib.py", "def compute(value):\n    return value + 1\n")
        self._write("pkg/test_lib.py", "from pkg.lib import compute\n\ndef test_compute():\n    assert compute(1) == 2\n")
        self._write("pkg/unrelated.py", "def other():\n    return None\n")

        result = self.refactor.find_related_tests("demo", symbols=["compute"])

        self.assertEqual(["pkg/test_lib.py"], [item["path"] for item in result["tests"]])
        self.assertEqual(["compute"], result["tests"][0]["matched_symbols"])
        self.assertIn("references_symbol", result["tests"][0]["reasons"])

    def test_find_related_tests_requires_symbols_or_changed_files(self) -> None:
        with self.assertRaisesRegex(ValueError, "Provide at least one"):
            self.refactor.find_related_tests("demo")

    # -- split_file -------------------------------------------------------------

    def test_split_file_requires_consent_and_moves_segment_lines_into_new_files(self) -> None:
        source = self._write(
            "combined.py",
            "def keep_me():\n    return 0\n\ndef moved_out():\n    return 1\n",
        )
        digest = sha256_file(source)

        with self.assertRaisesRegex(PermissionError, "Writes disabled"):
            self.refactor.split_file("demo", "combined.py", digest, [{"start_line": 4, "end_line": 5, "new_path": "moved.py"}])

        self.consent.enable_writes()
        result = self.refactor.split_file("demo", "combined.py", digest, [{"start_line": 4, "end_line": 5, "new_path": "moved.py"}])

        self.assertEqual("def moved_out():\n    return 1\n", (self.root / "moved.py").read_text(encoding="utf-8"))
        self.assertEqual("def keep_me():\n    return 0\n\n", (self.root / "combined.py").read_text(encoding="utf-8"))
        self.assertEqual(1, len(result["segments"]))
        self.assertTrue(Path(result["source_backup_path"]).is_file())

    def test_split_file_rejects_stale_sha_and_existing_destination(self) -> None:
        source = self._write("combined.py", "def a():\n    return 0\n")
        self._write("already_there.py", "x = 1\n")
        self.consent.enable_writes()

        with self.assertRaisesRegex(ValueError, "expected_sha256"):
            self.refactor.split_file("demo", "combined.py", "stale", [{"start_line": 1, "end_line": 2, "new_path": "moved.py"}])

        digest = sha256_file(source)
        with self.assertRaises(FileExistsError):
            self.refactor.split_file("demo", "combined.py", digest, [{"start_line": 1, "end_line": 2, "new_path": "already_there.py"}])


if __name__ == "__main__":
    unittest.main()
