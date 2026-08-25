from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from cgpt_bridge.config import BridgeConfig
from cgpt_bridge.safety import Consent, sha256_file
from cgpt_bridge.services import MAX_TEXT_BYTES, BridgeServices


class BridgeServicesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "project"
        self.root.mkdir()
        (self.root / "hello.txt").write_text("hello bridge\n", encoding="utf-8")
        subprocess.run(["git", "init", "--quiet"], cwd=self.root, check=True)
        config = BridgeConfig.initialize(Path(self.temp.name) / "config.json")
        config.add_project("demo", self.root)
        config.projects["demo"]["validation"] = {"python_version": ["C:/Python311/python.exe", "--version"]}
        self.services = BridgeServices(config, Consent(Path(self.temp.name) / "state"))

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_read_git_status_and_named_validation_are_bound_to_the_registered_project(self) -> None:
        read = self.services.read("demo", "hello.txt")
        status = self.services.git_status("demo")
        validation = self.services.validate("demo", "python_version")

        self.assertEqual("hello bridge\n", read["content"])
        self.assertEqual("demo", status["project"])
        self.assertEqual(0, validation["exit_code"])
        self.assertIn("Python", validation["output"])

    def test_write_requires_local_consent_and_does_not_accept_unconfigured_validation(self) -> None:
        with self.assertRaisesRegex(PermissionError, "Writes disabled"):
            self.services.write("demo", "new.txt", "new content")
        self.services.consent.enable_writes()
        result = self.services.write("demo", "new.txt", "new content")

        self.assertEqual("new content", (self.root / "new.txt").read_text(encoding="utf-8"))
        self.assertEqual("new.txt", result["path"])
        with self.assertRaisesRegex(ValueError, "not configured"):
            self.services.validate("demo", "arbitrary shell")

    def test_write_rejects_content_over_the_public_api_limit(self) -> None:
        self.services.consent.enable_writes()

        with self.assertRaisesRegex(ValueError, "too large"):
            self.services.write("demo", "too-large.txt", "x" * (MAX_TEXT_BYTES + 1))

    def test_write_replaces_atomically_and_preserves_a_backup_of_existing_text(self) -> None:
        self.services.consent.enable_writes()
        result = self.services.write("demo", "hello.txt", "updated", expected_sha256=sha256_file(self.root / "hello.txt"))

        self.assertEqual("updated", (self.root / "hello.txt").read_text(encoding="utf-8"))
        self.assertTrue(Path(result["backup_path"]).is_file())

    def test_tree_and_search_are_bounded_to_the_registered_project(self) -> None:
        source = self.root / "src"
        source.mkdir()
        (source / "app.py").write_text("needle = True\n", encoding="utf-8")

        tree = self.services.tree("demo", "src", max_depth=2, limit=10)
        search = self.services.search("demo", "needle", "src")

        self.assertEqual(["src/app.py"], tree["paths"])
        self.assertEqual(["src/app.py"], search["paths"])

    def test_search_modes_support_content_files_count_and_pagination(self) -> None:
        source = self.root / "src"
        source.mkdir()
        (source / "a.py").write_text("needle one\n" + ("padding line\n" * 20) + "needle two\n", encoding="utf-8")
        (source / "b.py").write_text("needle three\n", encoding="utf-8")

        content = self.services.search("demo", "needle", "src", mode="content", max_matches_per_file=5)
        files = self.services.search("demo", "needle", "src", mode="files")
        count = self.services.search("demo", "needle", "src", mode="count")
        first_page = self.services.search("demo", "needle", "src", mode="files", limit=1)

        self.assertEqual(2, content["matched_files"])
        self.assertEqual("src/a.py", content["results"][0]["path"])
        self.assertEqual(2, content["results"][0]["match_count"])
        self.assertEqual("src/b.py", content["results"][1]["path"])
        self.assertEqual(1, content["results"][1]["match_count"])
        self.assertEqual({"src/a.py", "src/b.py"}, set(files["paths"]))
        self.assertNotIn("results", count)
        self.assertEqual(2, count["matched_files"])
        self.assertEqual(1, first_page["returned"])
        self.assertTrue(first_page["has_more"])
        self.assertIsNotNone(first_page["next_cursor"])

    def test_read_many_and_batch_metadata_report_per_item_errors_without_failing_the_batch(self) -> None:
        (self.root / "second.txt").write_text("second file\n", encoding="utf-8")

        read_batch = self.services.read_many("demo", [{"path": "hello.txt"}, {"path": "missing.txt"}])
        metadata_batch = self.services.batch_metadata("demo", ["hello.txt", "second.txt", "missing.txt"])

        self.assertEqual(1, len(read_batch["results"]))
        self.assertEqual(1, len(read_batch["errors"]))
        self.assertEqual("missing.txt", read_batch["errors"][0]["path"])
        self.assertEqual(2, len(metadata_batch["results"]))
        self.assertEqual(1, len(metadata_batch["errors"]))

    def test_apply_unified_patch_requires_current_sha_and_applies_hunks(self) -> None:
        self.services.consent.enable_writes()
        current = sha256_file(self.root / "hello.txt")
        patch = "@@ -1 +1 @@\n-hello bridge\n+hello patched\n"

        with self.assertRaisesRegex(ValueError, "expected_sha256"):
            self.services.apply_unified_patch("demo", "hello.txt", patch, expected_sha256="stale")

        result = self.services.apply_unified_patch("demo", "hello.txt", patch, expected_sha256=current)
        self.assertEqual("hello patched\n", (self.root / "hello.txt").read_text(encoding="utf-8"))
        self.assertEqual(result["sha256"], sha256_file(self.root / "hello.txt"))

    def test_trash_tree_refuses_project_root_and_git_tracked_directories_by_default(self) -> None:
        self.services.consent.enable_writes()
        tracked = self.root / "tracked"
        tracked.mkdir()
        (tracked / "keep.txt").write_text("keep\n", encoding="utf-8")
        subprocess.run(["git", "add", "tracked/keep.txt"], cwd=self.root, check=True)

        untracked = self.root / "scratch"
        untracked.mkdir()
        (untracked / "throwaway.txt").write_text("throwaway\n", encoding="utf-8")

        with self.assertRaisesRegex(ValueError, "project root"):
            self.services.trash_tree("demo", ".")
        with self.assertRaisesRegex(PermissionError, "Git-tracked"):
            self.services.trash_tree("demo", "tracked")

        result = self.services.trash_tree("demo", "scratch")
        self.assertFalse(untracked.exists())
        self.assertEqual(1, result["file_count"])

    def test_replace_patch_and_delete_require_current_sha(self) -> None:
        current = sha256_file(self.root / "hello.txt")
        self.services.consent.enable_writes()
        with self.assertRaisesRegex(ValueError, "expected_sha256"):
            self.services.replace("demo", "hello.txt", "hello", "updated", expected_sha256="stale")

        replaced = self.services.replace("demo", "hello.txt", "hello", "updated", expected_sha256=current)
        patched = self.services.patch("demo", "hello.txt", 1, 1, "patched\n", expected_sha256=replaced["sha256"])
        self.assertEqual("patched\n", (self.root / "hello.txt").read_text(encoding="utf-8"))
        deleted = self.services.delete("demo", "hello.txt", expected_sha256=patched["sha256"])
        self.assertIn("trash_path", deleted)
        self.assertFalse((self.root / "hello.txt").exists())


if __name__ == "__main__":
    unittest.main()
