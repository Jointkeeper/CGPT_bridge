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

    def _git_current_branch(self) -> str:
        result = subprocess.run(["git", "branch", "--show-current"], cwd=self.root, text=True, capture_output=True, check=True)
        return result.stdout.strip()

    def test_create_switch_delete_branch_with_protected_rejection(self) -> None:
        self.consent.enable_writes()
        main_branch = self._git_current_branch()

        self.git.create_branch("demo", "feature-a")
        self.assertIn("feature-a", self.git.branches("demo")["branches"])
        self.assertEqual(main_branch, self._git_current_branch())  # create without switch=True must not move HEAD

        self.git.switch_branch("demo", "feature-a")
        self.assertEqual("feature-a", self._git_current_branch())

        self.git.switch_branch("demo", main_branch)
        self.git.delete_branch("demo", "feature-a")
        self.assertNotIn("feature-a", self.git.branches("demo")["branches"])

        # Delete-current-branch guard fires before the protected-branch guard, so switch away first.
        self.git.create_branch("demo", "bystander", switch=True)
        with self.assertRaisesRegex(PermissionError, "Protected branch"):
            self.git.delete_branch("demo", main_branch)

    def test_merge_with_conflict_returns_structured_response_not_exception(self) -> None:
        self.consent.enable_writes()
        main_branch = self._git_current_branch()
        self.git.create_branch("demo", "feature-conflict", switch=True)
        (self.root / "readme.txt").write_text("feature change\n", encoding="utf-8")
        self.git.stage("demo", ["readme.txt"])
        self.git.commit("demo", "feature change")

        self.git.switch_branch("demo", main_branch)
        (self.root / "readme.txt").write_text("main change\n", encoding="utf-8")
        self.git.stage("demo", ["readme.txt"])
        self.git.commit("demo", "main change")

        result = self.git.merge_branch("demo", "feature-conflict")
        self.assertFalse(result["success"])
        self.assertTrue(result["conflict"])
        self.assertIn("readme.txt", result["conflicts"])
        self.assertTrue(result["merge_in_progress"])

        abort = self.git.abort_merge("demo")
        self.assertEqual(main_branch, abort["current_branch"])

    def test_cherry_pick_conflict_abort_and_continue(self) -> None:
        self.consent.enable_writes()
        main_branch = self._git_current_branch()
        self.git.create_branch("demo", "feature-cp", switch=True)
        (self.root / "readme.txt").write_text("feature cp change\n", encoding="utf-8")
        self.git.stage("demo", ["readme.txt"])
        cp_commit = self.git.commit("demo", "feature cp change")["commit"]

        self.git.switch_branch("demo", main_branch)
        (self.root / "readme.txt").write_text("main conflicting change\n", encoding="utf-8")
        self.git.stage("demo", ["readme.txt"])
        self.git.commit("demo", "main conflicting change")

        result = self.git.cherry_pick("demo", cp_commit)
        self.assertFalse(result["success"])
        self.assertTrue(result["conflict"])
        self.assertTrue(result["cherry_pick_in_progress"])

        self.git.cherry_pick_abort("demo")
        with self.assertRaisesRegex(ValueError, "No cherry-pick"):
            self.git.cherry_pick_abort("demo")

        # Retry the cherry-pick, resolve the conflict by hand, then continue.
        result2 = self.git.cherry_pick("demo", cp_commit)
        self.assertTrue(result2["conflict"])
        (self.root / "readme.txt").write_text("resolved content\n", encoding="utf-8")
        self.git.stage("demo", ["readme.txt"])
        continued = self.git.cherry_pick_continue("demo")
        self.assertTrue(continued["commit"])
        self.assertFalse(continued["cherry_pick_in_progress"])

    def test_stash_push_list_apply_drop(self) -> None:
        self.consent.enable_writes()
        (self.root / "readme.txt").write_text("stash me\n", encoding="utf-8")

        self.git.stash_push("demo", message="wip")
        self.assertEqual("first\n", (self.root / "readme.txt").read_text(encoding="utf-8"))
        self.assertEqual(1, len(self.git.stash_list("demo")["stashes"]))

        applied = self.git.stash_apply("demo")
        self.assertTrue(applied["success"])
        self.assertEqual("stash me\n", (self.root / "readme.txt").read_text(encoding="utf-8"))

        dropped = self.git.stash_drop("demo")
        self.assertEqual(0, len(dropped["remaining_stashes"]))

    def test_worktree_add_and_remove(self) -> None:
        self.consent.enable_writes()
        self.git.create_branch("demo", "wt-branch")

        added = self.git.worktree_add("demo", "wt-dir", branch="wt-branch")
        self.assertEqual("wt-dir", added["path"])
        self.assertTrue((self.root / "wt-dir").is_dir())
        self.assertEqual(2, len(self.git.worktrees("demo")["worktrees"]))

        self.git.worktree_remove("demo", "wt-dir", force=True)
        self.assertEqual(1, len(self.git.worktrees("demo")["worktrees"]))

    def test_fast_forward_and_non_fast_forward_refusal(self) -> None:
        self.consent.enable_writes()
        main_branch = self._git_current_branch()
        self.git.create_branch("demo", "ff-branch")
        (self.root / "readme.txt").write_text("advance main\n", encoding="utf-8")
        self.git.stage("demo", ["readme.txt"])
        self.git.commit("demo", "advance main")

        result = self.git.fast_forward_branch("demo", "ff-branch", main_branch)
        self.assertTrue(result["after"])

        # Diverge ff-branch so it can no longer fast-forward to main_branch.
        self.git.switch_branch("demo", "ff-branch")
        (self.root / "other.txt").write_text("diverge\n", encoding="utf-8")
        self.git.stage("demo", ["other.txt"])
        self.git.commit("demo", "diverge ff-branch")
        self.git.switch_branch("demo", main_branch)

        with self.assertRaisesRegex(PermissionError, "non-fast-forward"):
            self.git.fast_forward_branch("demo", "ff-branch", main_branch)

    def test_is_ancestor_and_ahead_behind(self) -> None:
        self.consent.enable_writes()
        main_branch = self._git_current_branch()
        self.git.create_branch("demo", "ahead-branch", switch=True)
        (self.root / "readme.txt").write_text("ahead change\n", encoding="utf-8")
        self.git.stage("demo", ["readme.txt"])
        self.git.commit("demo", "ahead change")
        self.git.switch_branch("demo", main_branch)

        is_anc = self.git.is_ancestor("demo", main_branch, "ahead-branch")
        self.assertTrue(is_anc["is_ancestor"])

        not_anc = self.git.is_ancestor("demo", "ahead-branch", main_branch)
        self.assertFalse(not_anc["is_ancestor"])

        counts = self.git.ahead_behind("demo", main_branch, "ahead-branch")
        self.assertEqual(0, counts["ahead"])
        self.assertEqual(1, counts["behind"])

    def test_expected_branch_guard_rejects_stale_caller(self) -> None:
        self.consent.enable_writes()
        main_branch = self._git_current_branch()
        self.git.create_branch("demo", "guard-branch")

        with self.assertRaisesRegex(ValueError, "Branch changed"):
            self.git.switch_branch("demo", "guard-branch", expected_branch="some-other-branch")
        self.assertEqual(main_branch, self._git_current_branch())  # rejected before mutating

        self.git.switch_branch("demo", "guard-branch", expected_branch=main_branch)
        self.assertEqual("guard-branch", self._git_current_branch())


if __name__ == "__main__":
    unittest.main()
