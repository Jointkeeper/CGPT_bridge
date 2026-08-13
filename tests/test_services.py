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


if __name__ == "__main__":
    unittest.main()
