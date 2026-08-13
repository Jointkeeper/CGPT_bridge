from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from cgpt_bridge.config import BridgeConfig
from cgpt_bridge.git_ops import GitService
from cgpt_bridge.safety import Consent


class GitServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "project"
        self.root.mkdir()
        (self.root / "readme.txt").write_text("first\n", encoding="utf-8")
        subprocess.run(["git", "init", "--quiet"], cwd=self.root, check=True)
        subprocess.run(["git", "config", "user.name", "CGPT Bridge Test"], cwd=self.root, check=True)
        subprocess.run(["git", "config", "user.email", "test@example.invalid"], cwd=self.root, check=True)
        subprocess.run(["git", "add", "readme.txt"], cwd=self.root, check=True)
        subprocess.run(["git", "commit", "--quiet", "-m", "initial"], cwd=self.root, check=True)
        config = BridgeConfig.initialize(Path(self.temp.name) / "config.json")
        config.add_project("demo", self.root)
        self.consent = Consent(Path(self.temp.name) / "state")
        self.git = GitService(config, self.consent)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_read_operations_return_status_diff_branches_log_and_worktrees(self) -> None:
        (self.root / "readme.txt").write_text("changed\n", encoding="utf-8")

        self.assertIn("##", self.git.status("demo")["status"])
        self.assertIn("-first", self.git.diff("demo")["diff"])
        self.assertTrue(self.git.branches("demo")["branches"])
        self.assertTrue(self.git.log("demo")["commits"])
        self.assertEqual(1, len(self.git.worktrees("demo")["worktrees"]))

    def test_stage_and_commit_require_consent_and_explicit_project_paths(self) -> None:
        (self.root / "new.txt").write_text("new\n", encoding="utf-8")
        with self.assertRaisesRegex(PermissionError, "Writes disabled"):
            self.git.stage("demo", ["new.txt"])
        self.consent.enable_writes()
        with self.assertRaisesRegex(ValueError, "escapes"):
            self.git.stage("demo", ["../outside.txt"])

        self.git.stage("demo", ["new.txt"])
        committed = self.git.commit("demo", "add new file")
        self.assertTrue(committed["commit"])


if __name__ == "__main__":
    unittest.main()
