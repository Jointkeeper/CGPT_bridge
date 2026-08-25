from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

from cgpt_bridge.config import BridgeConfig, ProjectConfig
from cgpt_bridge.safety import Consent, resolve_project_path

MAX_GIT_OUTPUT = 120_000
MAX_BRANCH_NAME_LENGTH = 240
MAX_STASH_MESSAGE_LENGTH = 300
MAX_STASH_INDEX = 1000

_REF_SPEC_RE = re.compile(r"^[A-Za-z0-9_./^~:{}@\-]{1,200}$")
_EMAIL_RE = re.compile(r"[^\s@]+@[^\s@]+")


class GitService:
    def __init__(self, config: BridgeConfig, consent: Consent) -> None:
        self.config = config
        self.consent = consent

    def _root(self, project_id: str) -> tuple[str, Path]:
        project = self.config.project(project_id)
        result = self._run(project.root, ["rev-parse", "--show-toplevel"])
        root = Path(result["output"].strip()).resolve()
        try:
            root.relative_to(project.root)
        except ValueError as exc:
            raise ValueError("Git repository root escapes the configured project.") from exc
        return project.project_id, root

    @staticmethod
    def _run(root: Path, arguments: list[str], *, check: bool = True, timeout: int = 60) -> dict[str, Any]:
        result = subprocess.run(["git", *arguments], cwd=root, text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=timeout, check=False, shell=False)
        output = (result.stdout + result.stderr)[-MAX_GIT_OUTPUT:]
        if check and result.returncode != 0:
            raise ValueError(output.strip() or "Git command failed.")
        return {"output": output, "exit_code": result.returncode}

    def status(self, project_id: str) -> dict[str, Any]:
        project_id, root = self._root(project_id)
        return {"project": project_id, "repo": str(root), "status": self._run(root, ["status", "--short", "--branch"])["output"]}

    def diff(self, project_id: str) -> dict[str, Any]:
        project_id, root = self._root(project_id)
        return {"project": project_id, "repo": str(root), "diff": self._run(root, ["diff", "--no-ext-diff"])["output"]}

    def branches(self, project_id: str) -> dict[str, Any]:
        project_id, root = self._root(project_id)
        lines = self._run(root, ["branch", "--format=%(refname:short)"])["output"].splitlines()
        return {"project": project_id, "branches": [line for line in lines if line]}

    def log(self, project_id: str, limit: int = 20) -> dict[str, Any]:
        if not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValueError("Git log limit must be from 1 to 100.")
        project_id, root = self._root(project_id)
        lines = self._run(root, ["log", f"--max-count={limit}", "--format=%H%x1f%s%x1f%an%x1f%aI"])["output"].splitlines()
        commits = [{"sha": parts[0], "subject": parts[1], "author": parts[2], "timestamp": parts[3]} for line in lines if (parts := line.split("\x1f")) and len(parts) == 4]
        return {"project": project_id, "commits": commits}

    def worktrees(self, project_id: str) -> dict[str, Any]:
        project_id, root = self._root(project_id)
        entries: list[dict[str, str]] = []
        current: dict[str, str] = {}
        for line in self._run(root, ["worktree", "list", "--porcelain"])["output"].splitlines() + [""]:
            if not line:
                if current:
                    entries.append(current); current = {}
            elif " " in line:
                key, value = line.split(" ", 1); current[key] = value
            else:
                current[line] = "true"
        return {"project": project_id, "worktrees": entries}

    def stage(self, project_id: str, paths: list[str]) -> dict[str, Any]:
        self.consent.require_writes()
        if not isinstance(paths, list) or not 1 <= len(paths) <= 100 or not all(isinstance(path, str) for path in paths):
            raise ValueError("Stage requires from 1 to 100 explicit paths.")
        project = self.config.project(project_id)
        _, root = self._root(project_id)
        relative_paths: list[str] = []
        for path in paths:
            target = resolve_project_path(project.root, path)
            if not target.exists() or ".git" in target.relative_to(project.root).parts:
                raise ValueError("Stage path is unavailable.")
            relative_paths.append(target.relative_to(root).as_posix())
        self._run(root, ["add", "--", *relative_paths])
        return {"project": project.project_id, "paths": relative_paths}

    def commit(self, project_id: str, message: str) -> dict[str, Any]:
        self.consent.require_writes()
        if not isinstance(message, str) or not 1 <= len(message.strip()) <= 200 or "\x00" in message:
            raise ValueError("Commit message must contain from 1 to 200 characters.")
        project_id, root = self._root(project_id)
        self._run(root, ["commit", "-m", message.strip()])
        commit = self._run(root, ["rev-parse", "HEAD"])["output"].strip()
        return {"project": project_id, "commit": commit}

    # ------------------------------------------------------------------
    # Internal helpers shared by the operations below.
    # ------------------------------------------------------------------

    def _current_branch(self, root: Path) -> str:
        result = self._run(root, ["branch", "--show-current"], check=False)
        return result["output"].strip() if result["exit_code"] == 0 else ""

    def _local_branches(self, root: Path) -> list[str]:
        lines = self._run(root, ["for-each-ref", "--format=%(refname:short)", "refs/heads"])["output"].splitlines()
        return [line.strip() for line in lines if line.strip()]

    def _validate_branch_name(self, root: Path, branch: str) -> str:
        branch = str(branch).strip()
        if not branch or len(branch) > MAX_BRANCH_NAME_LENGTH:
            raise ValueError(f"Invalid Git branch name: {branch!r}")
        result = self._run(root, ["check-ref-format", "--branch", branch], check=False)
        if result["exit_code"] != 0:
            detail = result["output"].strip() or "rejected by git check-ref-format"
            raise ValueError(f"Invalid Git branch name {branch!r}: {detail}")
        return branch

    def _require_existing_local_branch(self, root: Path, branch: str) -> str:
        branch = self._validate_branch_name(root, branch)
        if branch not in self._local_branches(root):
            raise ValueError(f"Local Git branch does not exist: {branch!r}.")
        return branch

    @staticmethod
    def _validate_ref_spec(spec: str) -> str:
        spec = str(spec).strip()
        if not spec or not _REF_SPEC_RE.match(spec):
            raise ValueError(f"Invalid Git ref/commit spec: {spec!r}")
        return spec

    @staticmethod
    def _validate_stash_index(stash_index: int) -> int:
        stash_index = int(stash_index)
        if not 0 <= stash_index <= MAX_STASH_INDEX:
            raise ValueError(f"stash_index must be between 0 and {MAX_STASH_INDEX}.")
        return stash_index

    def _assert_expected_branch(self, root: Path, expected_branch: str | None) -> None:
        """Race-condition guard: reject a mutation if the caller's last-observed branch is stale."""
        if not expected_branch:
            return
        current = self._current_branch(root)
        if current != str(expected_branch).strip():
            raise ValueError(
                f"Branch changed since it was last observed: expected {expected_branch!r}, current is {current!r}. "
                "Re-check status before retrying."
            )

    def _worktree_dirty(self, root: Path) -> bool:
        return bool(self._run(root, ["status", "--porcelain=v1", "-uall"])["output"].strip())

    def _git_path_exists(self, root: Path, name: str) -> bool:
        result = self._run(root, ["rev-parse", "--git-path", name], check=False)
        if result["exit_code"] != 0:
            return False
        candidate = Path(result["output"].strip())
        if not candidate.is_absolute():
            candidate = (root / candidate).resolve()
        return candidate.exists()

    def _conflicted_paths(self, root: Path) -> list[str]:
        result = self._run(root, ["diff", "--name-only", "--diff-filter=U", "-z"], check=False)
        return [item for item in result["output"].split("\0") if item]

    @staticmethod
    def _repo_path(project: ProjectConfig, root: Path, path: str) -> str:
        """Resolve a user-supplied path against the project sandbox (blocks secrets/escapes) and
        return it relative to the Git repository root, rejecting anything under .git/."""
        target = resolve_project_path(project.root, path)
        try:
            relative_to_project = target.relative_to(project.root)
        except ValueError as exc:
            raise ValueError("Path escapes the configured project root.") from exc
        if ".git" in relative_to_project.parts:
            raise ValueError("Git metadata paths are not available through CGPT Bridge.")
        try:
            return target.relative_to(root).as_posix()
        except ValueError as exc:
            raise ValueError("Path is outside the Git repository root.") from exc

    # ------------------------------------------------------------------
    # Staging / worktree state
    # ------------------------------------------------------------------

    def unstage(
        self,
        project_id: str,
        paths: list[str] | None = None,
        *,
        all_changes: bool = False,
        expected_branch: str | None = None,
    ) -> dict[str, Any]:
        self.consent.require_writes()
        project = self.config.project(project_id)
        project_id, root = self._root(project_id)
        self._assert_expected_branch(root, expected_branch)
        has_head = self._run(root, ["rev-parse", "--verify", "HEAD"], check=False)["exit_code"] == 0

        if all_changes:
            selected = ["."]
        else:
            if not isinstance(paths, list) or not 1 <= len(paths) <= 100 or not all(isinstance(item, str) for item in paths):
                raise ValueError("Unstage requires from 1 to 100 explicit paths, or all_changes=True.")
            selected = [self._repo_path(project, root, item) for item in paths]

        if has_head:
            command = ["restore", "--staged", "--", *selected]
        else:
            command = ["rm", "--cached", "-r", "--ignore-unmatch", "--", *selected]
        self._run(root, command)
        remaining = [item for item in self._run(root, ["diff", "--cached", "--name-only", "-z"])["output"].split("\0") if item]
        return {"project": project_id, "repo": str(root), "remaining_staged_paths": remaining}

    # ------------------------------------------------------------------
    # Branches
    # ------------------------------------------------------------------

    def create_branch(
        self,
        project_id: str,
        branch: str,
        *,
        start_point: str | None = None,
        switch: bool = False,
    ) -> dict[str, Any]:
        self.consent.require_writes()
        project_id, root = self._root(project_id)
        branch = self._validate_branch_name(root, branch)
        if branch in self._local_branches(root):
            raise FileExistsError(f"Local branch already exists: {branch}")

        resolved_start: str | None = None
        if start_point:
            resolved_start = str(start_point).strip()
            if resolved_start != "HEAD":
                resolved_start = self._require_existing_local_branch(root, resolved_start)

        if switch:
            if self._worktree_dirty(root):
                raise PermissionError("Refusing to create/switch branch with a dirty worktree. Commit or stash changes first.")
            command = ["switch", "-c", branch]
        else:
            command = ["branch", branch]
        if resolved_start:
            command.append(resolved_start)

        self._run(root, command)
        return {"project": project_id, "repo": str(root), "branch": branch, "current_branch": self._current_branch(root)}

    def switch_branch(self, project_id: str, branch: str, *, expected_branch: str | None = None) -> dict[str, Any]:
        self.consent.require_writes()
        project_id, root = self._root(project_id)
        self._assert_expected_branch(root, expected_branch)
        branch = self._require_existing_local_branch(root, branch)
        if self._worktree_dirty(root):
            raise PermissionError("Refusing to switch branches with a dirty worktree. Commit or stash changes first.")
        self._run(root, ["switch", branch])
        return {"project": project_id, "repo": str(root), "current_branch": self._current_branch(root)}

    def delete_branch(
        self,
        project_id: str,
        branch: str,
        *,
        force: bool = False,
        expected_branch: str | None = None,
    ) -> dict[str, Any]:
        self.consent.require_writes()
        project = self.config.project(project_id)
        project_id, root = self._root(project_id)
        self._assert_expected_branch(root, expected_branch)
        branch = self._require_existing_local_branch(root, branch)
        current = self._current_branch(root)
        if branch == current:
            raise PermissionError("Cannot delete the current branch.")
        if branch in project.protected_branches:
            raise PermissionError(f"Protected branch cannot be deleted through CGPT Bridge: {branch}")
        self._run(root, ["branch", "-D" if force else "-d", branch])
        return {"project": project_id, "repo": str(root), "deleted_branch": branch}

    def delete_merged_branches(
        self,
        project_id: str,
        *,
        base: str = "main",
        exclude: list[str] | None = None,
        dry_run: bool = True,
    ) -> dict[str, Any]:
        project = self.config.project(project_id)
        project_id, root = self._root(project_id)
        base = self._require_existing_local_branch(root, base)
        exclude_set = {str(item).strip() for item in (exclude or []) if str(item).strip()}
        protected = set(project.protected_branches)
        current = self._current_branch(root)

        merged_lines = self._run(root, ["branch", "--merged", base, "--format=%(refname:short)"])["output"].splitlines()
        candidates: list[str] = []
        for name in merged_lines:
            name = name.strip()
            if not name or name in {base, current} or name in protected or name in exclude_set:
                continue
            ancestor_check = self._run(root, ["merge-base", "--is-ancestor", name, base], check=False)
            if ancestor_check["exit_code"] == 0:
                candidates.append(name)

        deleted: list[str] = []
        failed: list[str] = []
        if not dry_run:
            self.consent.require_writes()
            for name in candidates:
                result = self._run(root, ["branch", "-d", name], check=False)
                (deleted if result["exit_code"] == 0 else failed).append(name)

        return {
            "project": project_id,
            "repo": str(root),
            "base": base,
            "dry_run": bool(dry_run),
            "candidates": candidates,
            "deleted": deleted,
            "failed": failed,
        }

    # ------------------------------------------------------------------
    # Merge
    # ------------------------------------------------------------------

    def merge_branch(
        self,
        project_id: str,
        source_branch: str,
        *,
        mode: str = "default",
        expected_branch: str | None = None,
    ) -> dict[str, Any]:
        self.consent.require_writes()
        project_id, root = self._root(project_id)
        self._assert_expected_branch(root, expected_branch)
        source_branch = self._require_existing_local_branch(root, source_branch)
        target_branch = self._current_branch(root)
        if not target_branch:
            raise ValueError("Cannot merge while HEAD is detached or the repository has no current branch. Switch to a branch first.")
        if source_branch == target_branch:
            raise ValueError("Source branch is already the current branch.")
        if self._worktree_dirty(root):
            raise PermissionError("Refusing to merge with a dirty worktree. Commit or stash changes first.")

        mode = str(mode or "default").lower()
        if mode not in {"default", "ff-only", "no-ff"}:
            raise ValueError("mode must be one of: default, ff-only, no-ff")
        command = ["merge", "--no-edit"]
        if mode == "ff-only":
            command.append("--ff-only")
        elif mode == "no-ff":
            command.append("--no-ff")
        command.append(source_branch)

        # A conflicting merge exits non-zero; that is a meaningful outcome, not a bridge error,
        # so check=False lets us build a structured conflict response instead of raising.
        result = self._run(root, command, check=False)
        conflicts = self._conflicted_paths(root)
        return {
            "project": project_id,
            "repo": str(root),
            "source_branch": source_branch,
            "target_branch": target_branch,
            "mode": mode,
            "success": result["exit_code"] == 0,
            "conflict": bool(conflicts),
            "conflicts": conflicts,
            "merge_in_progress": self._git_path_exists(root, "MERGE_HEAD"),
            "output": result["output"],
        }

    def abort_merge(self, project_id: str) -> dict[str, Any]:
        self.consent.require_writes()
        project_id, root = self._root(project_id)
        if not self._git_path_exists(root, "MERGE_HEAD"):
            raise ValueError("No merge is currently in progress.")
        self._run(root, ["merge", "--abort"])
        return {"project": project_id, "repo": str(root), "current_branch": self._current_branch(root)}

    def fast_forward_branch(
        self,
        project_id: str,
        branch: str,
        to_ref: str,
        *,
        expected_branch: str | None = None,
    ) -> dict[str, Any]:
        self.consent.require_writes()
        project_id, root = self._root(project_id)
        self._assert_expected_branch(root, expected_branch)
        branch = self._require_existing_local_branch(root, branch)
        to_ref = self._validate_ref_spec(to_ref)
        # Fast-forward refusal (branch is not an ancestor of to_ref) is an expected outcome we
        # report cleanly, not a bridge failure, hence check=False here.
        ancestor_check = self._run(root, ["merge-base", "--is-ancestor", branch, to_ref], check=False)
        if ancestor_check["exit_code"] != 0:
            raise PermissionError(f"Refusing non-fast-forward update: {branch!r} is not an ancestor of {to_ref!r}.")

        current = self._current_branch(root)
        if current == branch:
            if self._worktree_dirty(root):
                raise PermissionError("Refusing to fast-forward the current branch with a dirty worktree.")
            self._run(root, ["merge", "--ff-only", to_ref])
        else:
            self._run(root, ["fetch", ".", f"{to_ref}:{branch}"])
        after = self._run(root, ["rev-parse", "--verify", branch])["output"].strip()
        return {"project": project_id, "repo": str(root), "branch": branch, "to_ref": to_ref, "after": after}

    # ------------------------------------------------------------------
    # Conflict resolution
    # ------------------------------------------------------------------

    def list_conflicts(self, project_id: str) -> dict[str, Any]:
        project_id, root = self._root(project_id)
        lines = self._run(root, ["status", "--porcelain=v2"])["output"].splitlines()
        conflicts: list[dict[str, str]] = []
        for line in lines:
            if not line.startswith("u "):
                continue
            fields = line.split(" ", 10)
            conflicts.append({"path": fields[10] if len(fields) > 10 else "", "status_code": fields[1] if len(fields) > 1 else ""})
        return {"project": project_id, "repo": str(root), "conflicts": conflicts}

    def checkout_ours(self, project_id: str, path: str, *, expected_branch: str | None = None) -> dict[str, Any]:
        self.consent.require_writes()
        project = self.config.project(project_id)
        project_id, root = self._root(project_id)
        self._assert_expected_branch(root, expected_branch)
        target = self._repo_path(project, root, path)
        self._run(root, ["checkout", "--ours", "--", target])
        return {"project": project_id, "repo": str(root), "path": target}

    def checkout_theirs(self, project_id: str, path: str, *, expected_branch: str | None = None) -> dict[str, Any]:
        self.consent.require_writes()
        project = self.config.project(project_id)
        project_id, root = self._root(project_id)
        self._assert_expected_branch(root, expected_branch)
        target = self._repo_path(project, root, path)
        self._run(root, ["checkout", "--theirs", "--", target])
        return {"project": project_id, "repo": str(root), "path": target}

    def resolve_delete_modify(
        self,
        project_id: str,
        path: str,
        choice: str,
        *,
        expected_branch: str | None = None,
    ) -> dict[str, Any]:
        self.consent.require_writes()
        project = self.config.project(project_id)
        project_id, root = self._root(project_id)
        self._assert_expected_branch(root, expected_branch)
        target = self._repo_path(project, root, path)
        choice = str(choice).strip().lower()
        if choice not in {"keep", "delete"}:
            raise ValueError("choice must be 'keep' or 'delete'.")
        if choice == "delete":
            self._run(root, ["rm", "-f", "--", target])
        else:
            if not (root / target).exists():
                raise FileNotFoundError(f"Cannot keep {target!r}: no working-tree content to stage. Restore it first.")
            self._run(root, ["add", "--", target])
        return {"project": project_id, "repo": str(root), "path": target, "choice": choice}

    # ------------------------------------------------------------------
    # Stash
    # ------------------------------------------------------------------

    def stash_list(self, project_id: str) -> dict[str, Any]:
        project_id, root = self._root(project_id)
        lines = self._run(root, ["stash", "list", "--format=%gd%x1f%H%x1f%gs"])["output"].splitlines()
        stashes = [
            {"name": parts[0], "commit": parts[1], "subject": parts[2]}
            for line in lines
            if len(parts := line.split("\x1f")) == 3
        ]
        return {"project": project_id, "repo": str(root), "stashes": stashes}

    def stash_push(
        self,
        project_id: str,
        *,
        message: str = "CGPT Bridge stash",
        include_untracked: bool = True,
        paths: list[str] | None = None,
        expected_branch: str | None = None,
    ) -> dict[str, Any]:
        self.consent.require_writes()
        project = self.config.project(project_id)
        project_id, root = self._root(project_id)
        self._assert_expected_branch(root, expected_branch)
        message = str(message).strip() or "CGPT Bridge stash"
        if len(message) > MAX_STASH_MESSAGE_LENGTH:
            raise ValueError(f"Stash message too long; maximum is {MAX_STASH_MESSAGE_LENGTH} characters.")
        if not self._worktree_dirty(root):
            raise ValueError("Worktree is clean; nothing to stash.")
        scoped_paths = [self._repo_path(project, root, item) for item in paths] if paths else []

        command = ["stash", "push"]
        if include_untracked:
            command.append("--include-untracked")
        command.extend(["-m", message])
        if scoped_paths:
            command.append("--")
            command.extend(scoped_paths)
        self._run(root, command)
        return {"project": project_id, "repo": str(root), "current_branch": self._current_branch(root), "paths": scoped_paths}

    def stash_show(self, project_id: str, *, stash_index: int = 0) -> dict[str, Any]:
        project_id, root = self._root(project_id)
        stash_index = self._validate_stash_index(stash_index)
        ref = f"stash@{{{stash_index}}}"
        stat = self._run(root, ["stash", "show", ref])["output"]
        diff = self._run(root, ["stash", "show", "-p", ref])["output"]
        return {"project": project_id, "repo": str(root), "stash": ref, "stat": stat, "diff": diff}

    def stash_drop(self, project_id: str, *, stash_index: int = 0) -> dict[str, Any]:
        self.consent.require_writes()
        project_id, root = self._root(project_id)
        stash_index = self._validate_stash_index(stash_index)
        ref = f"stash@{{{stash_index}}}"
        self._run(root, ["stash", "drop", ref])
        return {"project": project_id, "repo": str(root), "stash": ref, "remaining_stashes": self.stash_list(project_id)["stashes"]}

    def stash_apply(self, project_id: str, *, stash_index: int = 0, expected_branch: str | None = None) -> dict[str, Any]:
        self.consent.require_writes()
        project_id, root = self._root(project_id)
        self._assert_expected_branch(root, expected_branch)
        stash_index = self._validate_stash_index(stash_index)
        if self._worktree_dirty(root):
            raise PermissionError("Refusing to apply a stash into a dirty worktree.")
        ref = f"stash@{{{stash_index}}}"
        result = self._run(root, ["stash", "apply", ref], check=False)
        conflicts = self._conflicted_paths(root)
        return {
            "project": project_id,
            "repo": str(root),
            "stash": ref,
            "success": result["exit_code"] == 0,
            "conflict": bool(conflicts),
            "conflicts": conflicts,
            "output": result["output"],
        }

    def stash_pop(self, project_id: str, *, stash_index: int = 0, expected_branch: str | None = None) -> dict[str, Any]:
        self.consent.require_writes()
        project_id, root = self._root(project_id)
        self._assert_expected_branch(root, expected_branch)
        stash_index = self._validate_stash_index(stash_index)
        if self._worktree_dirty(root):
            raise PermissionError("Refusing to pop a stash into a dirty worktree.")
        ref = f"stash@{{{stash_index}}}"
        result = self._run(root, ["stash", "pop", ref], check=False)
        conflicts = self._conflicted_paths(root)
        return {
            "project": project_id,
            "repo": str(root),
            "stash": ref,
            "success": result["exit_code"] == 0,
            "conflict": bool(conflicts),
            "conflicts": conflicts,
            "output": result["output"],
        }

    def stash_branch(
        self,
        project_id: str,
        branch: str,
        *,
        stash_index: int = 0,
        expected_branch: str | None = None,
    ) -> dict[str, Any]:
        self.consent.require_writes()
        project_id, root = self._root(project_id)
        self._assert_expected_branch(root, expected_branch)
        branch = self._validate_branch_name(root, branch)
        if branch in self._local_branches(root):
            raise FileExistsError(f"Local branch already exists: {branch}")
        stash_index = self._validate_stash_index(stash_index)
        ref = f"stash@{{{stash_index}}}"
        self._run(root, ["stash", "branch", branch, ref])
        return {"project": project_id, "repo": str(root), "branch": branch, "stash": ref, "current_branch": self._current_branch(root)}

    # ------------------------------------------------------------------
    # Cherry-pick
    # ------------------------------------------------------------------

    def cherry_pick(self, project_id: str, commits: str, *, expected_branch: str | None = None) -> dict[str, Any]:
        self.consent.require_writes()
        project_id, root = self._root(project_id)
        self._assert_expected_branch(root, expected_branch)
        commits = self._validate_ref_spec(commits)
        if self._worktree_dirty(root):
            raise PermissionError("Refusing to cherry-pick with a dirty worktree. Commit or stash changes first.")
        # A conflicting cherry-pick exits non-zero; that is meaningful, not a bridge failure.
        result = self._run(root, ["-c", "core.editor=true", "cherry-pick", commits], check=False)
        conflicts = self._conflicted_paths(root)
        return {
            "project": project_id,
            "repo": str(root),
            "commits": commits,
            "success": result["exit_code"] == 0,
            "conflict": bool(conflicts),
            "conflicts": conflicts,
            "cherry_pick_in_progress": self._git_path_exists(root, "CHERRY_PICK_HEAD"),
            "output": result["output"],
        }

    def cherry_pick_abort(self, project_id: str) -> dict[str, Any]:
        self.consent.require_writes()
        project_id, root = self._root(project_id)
        if not self._git_path_exists(root, "CHERRY_PICK_HEAD"):
            raise ValueError("No cherry-pick is currently in progress.")
        self._run(root, ["cherry-pick", "--abort"])
        return {"project": project_id, "repo": str(root), "current_branch": self._current_branch(root)}

    def cherry_pick_continue(self, project_id: str) -> dict[str, Any]:
        self.consent.require_writes()
        project_id, root = self._root(project_id)
        if not self._git_path_exists(root, "CHERRY_PICK_HEAD"):
            raise ValueError("No cherry-pick is currently in progress.")
        conflicts = self._conflicted_paths(root)
        if conflicts:
            raise ValueError(f"Unresolved conflicts remain: {', '.join(conflicts[:20])}. Stage resolutions before continuing.")
        self._run(root, ["-c", "core.editor=true", "cherry-pick", "--continue"])
        commit = self._run(root, ["rev-parse", "HEAD"])["output"].strip()
        return {
            "project": project_id,
            "repo": str(root),
            "commit": commit,
            "cherry_pick_in_progress": self._git_path_exists(root, "CHERRY_PICK_HEAD"),
        }

    # ------------------------------------------------------------------
    # Identity
    # ------------------------------------------------------------------

    def identity(self, project_id: str) -> dict[str, Any]:
        project_id, root = self._root(project_id)
        name = self._run(root, ["config", "--get", "user.name"], check=False)
        email = self._run(root, ["config", "--get", "user.email"], check=False)
        user_name = name["output"].strip() if name["exit_code"] == 0 else ""
        user_email = email["output"].strip() if email["exit_code"] == 0 else ""
        return {
            "project": project_id,
            "repo": str(root),
            "user_name": user_name,
            "user_email": user_email,
            "configured": bool(user_name and user_email),
        }

    def set_identity(self, project_id: str, user_name: str, user_email: str) -> dict[str, Any]:
        self.consent.require_writes()
        project_id, root = self._root(project_id)
        user_name = str(user_name).strip()
        user_email = str(user_email).strip()
        if not user_name or len(user_name) > 200 or any(ch in user_name for ch in "\r\n\x00"):
            raise ValueError("Invalid Git user.name.")
        if not user_email or len(user_email) > 320 or any(ch in user_email for ch in "\r\n\x00") or not _EMAIL_RE.fullmatch(user_email):
            raise ValueError("Invalid Git user.email.")
        self._run(root, ["config", "--local", "user.name", user_name])
        self._run(root, ["config", "--local", "user.email", user_email])
        return {"project": project_id, "repo": str(root), "user_name": user_name, "user_email": user_email}

    # ------------------------------------------------------------------
    # History / refs
    # ------------------------------------------------------------------

    def restore_path(self, project_id: str, source_ref: str, path: str, *, expected_branch: str | None = None) -> dict[str, Any]:
        self.consent.require_writes()
        project = self.config.project(project_id)
        project_id, root = self._root(project_id)
        self._assert_expected_branch(root, expected_branch)
        source_ref = self._validate_ref_spec(source_ref)
        target = self._repo_path(project, root, path)
        self._run(root, ["restore", f"--source={source_ref}", "--worktree", "--", target])
        return {"project": project_id, "repo": str(root), "source_ref": source_ref, "path": target}

    def read_at_ref(self, project_id: str, ref: str, path: str, *, max_chars: int = 60_000) -> dict[str, Any]:
        project = self.config.project(project_id)
        project_id, root = self._root(project_id)
        ref = self._validate_ref_spec(ref)
        target = self._repo_path(project, root, path)
        max_chars = max(500, min(MAX_GIT_OUTPUT, int(max_chars)))
        result = self._run(root, ["show", f"{ref}:{target}"], check=False)
        if result["exit_code"] != 0:
            raise FileNotFoundError(f"{target!r} not found at ref {ref!r}: {result['output'].strip()}")
        content = result["output"]
        return {
            "project": project_id,
            "repo": str(root),
            "ref": ref,
            "path": target,
            "content": content[:max_chars],
            "total_chars": len(content),
            "truncated": len(content) > max_chars,
        }

    def show_commit(self, project_id: str, commit: str) -> dict[str, Any]:
        project_id, root = self._root(project_id)
        commit = self._validate_ref_spec(commit)
        meta = self._run(
            root, ["show", "--no-patch", "--date=iso-strict", "--format=%H%x1f%h%x1f%an%x1f%ae%x1f%ad%x1f%s%x1f%b", commit]
        )["output"]
        parts = meta.split("\x1f", 6)
        while len(parts) < 7:
            parts.append("")
        full_hash, short_hash, author_name, author_email, date, subject, body = parts
        stat = self._run(root, ["show", "--stat", "--format=", commit])["output"]
        return {
            "project": project_id,
            "repo": str(root),
            "commit": full_hash,
            "short_hash": short_hash,
            "author_name": author_name,
            "author_email": author_email,
            "date": date,
            "subject": subject,
            "body": body.strip(),
            "stat": stat.strip(),
        }

    def changed_files(self, project_id: str, commit: str) -> dict[str, Any]:
        project_id, root = self._root(project_id)
        commit = self._validate_ref_spec(commit)
        lines = self._run(root, ["diff-tree", "--no-commit-id", "--name-status", "-r", commit])["output"].splitlines()
        files = [{"status": parts[0], "path": parts[-1]} for line in lines if len(parts := line.split("\t")) >= 2]
        return {"project": project_id, "repo": str(root), "commit": commit, "files": files}

    def diff_refs(
        self,
        project_id: str,
        ref_a: str,
        ref_b: str,
        *,
        path: str | None = None,
        context_lines: int = 3,
        max_chars: int = 20_000,
        offset: int = 0,
    ) -> dict[str, Any]:
        project = self.config.project(project_id)
        project_id, root = self._root(project_id)
        ref_a = self._validate_ref_spec(ref_a)
        ref_b = self._validate_ref_spec(ref_b)
        context_lines = max(0, min(50, int(context_lines)))
        max_chars = max(500, min(MAX_GIT_OUTPUT, int(max_chars)))
        offset = max(0, int(offset))

        command = ["diff", "--no-ext-diff", f"-U{context_lines}", ref_a, ref_b]
        scoped_path = ""
        if path:
            scoped_path = self._repo_path(project, root, path)
            command.extend(["--", scoped_path])
        diff_text = self._run(root, command)["output"]
        total_chars = len(diff_text)
        page = diff_text[offset : offset + max_chars]
        next_offset = offset + len(page)
        has_more = next_offset < total_chars
        return {
            "project": project_id,
            "repo": str(root),
            "ref_a": ref_a,
            "ref_b": ref_b,
            "path": scoped_path,
            "diff": page,
            "offset": offset,
            "total_chars": total_chars,
            "returned_chars": len(page),
            "next_offset": next_offset if has_more else None,
            "has_more": has_more,
        }

    def merge_base(self, project_id: str, ref_a: str, ref_b: str) -> dict[str, Any]:
        project_id, root = self._root(project_id)
        ref_a = self._validate_ref_spec(ref_a)
        ref_b = self._validate_ref_spec(ref_b)
        base = self._run(root, ["merge-base", ref_a, ref_b])["output"].strip()
        return {"project": project_id, "repo": str(root), "ref_a": ref_a, "ref_b": ref_b, "merge_base": base}

    def is_ancestor(self, project_id: str, ancestor: str, descendant: str) -> dict[str, Any]:
        project_id, root = self._root(project_id)
        ancestor = self._validate_ref_spec(ancestor)
        descendant = self._validate_ref_spec(descendant)
        # Exit code 1 means "not an ancestor" - a real answer, not a bridge failure - so check=False.
        result = self._run(root, ["merge-base", "--is-ancestor", ancestor, descendant], check=False)
        if result["exit_code"] not in (0, 1):
            raise ValueError(f"Cannot compare {ancestor!r} and {descendant!r}: {result['output'].strip()}")
        return {"project": project_id, "repo": str(root), "ancestor": ancestor, "descendant": descendant, "is_ancestor": result["exit_code"] == 0}

    def ahead_behind(self, project_id: str, ref_a: str, ref_b: str) -> dict[str, Any]:
        project_id, root = self._root(project_id)
        ref_a = self._validate_ref_spec(ref_a)
        ref_b = self._validate_ref_spec(ref_b)
        output = self._run(root, ["rev-list", "--left-right", "--count", f"{ref_a}...{ref_b}"])["output"].strip()
        ahead_count, _, behind_count = output.partition("\t")
        return {
            "project": project_id,
            "repo": str(root),
            "ref_a": ref_a,
            "ref_b": ref_b,
            "ahead": int(ahead_count or 0),
            "behind": int(behind_count or 0),
        }

    # ------------------------------------------------------------------
    # Worktrees
    # ------------------------------------------------------------------

    def worktree_add(
        self,
        project_id: str,
        path: str,
        *,
        branch: str | None = None,
        create_branch: str | None = None,
        start_point: str | None = None,
    ) -> dict[str, Any]:
        self.consent.require_writes()
        project = self.config.project(project_id)
        project_id, root = self._root(project_id)
        relative_target = self._repo_path(project, root, path)
        if (root / relative_target).exists():
            raise FileExistsError(f"Worktree destination already exists: {path}")

        command = ["worktree", "add"]
        if create_branch:
            create_branch = self._validate_branch_name(root, create_branch)
            if create_branch in self._local_branches(root):
                raise FileExistsError(f"Local branch already exists: {create_branch}")
            command.extend(["-b", create_branch, relative_target])
            if start_point:
                command.append(str(start_point).strip())
        else:
            if not branch:
                raise ValueError("worktree_add requires either branch or create_branch.")
            branch = self._require_existing_local_branch(root, branch)
            command.extend([relative_target, branch])

        self._run(root, command)
        return {"project": project_id, "repo": str(root), "path": relative_target}

    def worktree_remove(self, project_id: str, path: str, *, force: bool = False) -> dict[str, Any]:
        self.consent.require_writes()
        project = self.config.project(project_id)
        project_id, root = self._root(project_id)
        relative_target = self._repo_path(project, root, path)
        command = ["worktree", "remove"]
        if force:
            command.append("--force")
        command.append(relative_target)
        self._run(root, command)
        return {"project": project_id, "repo": str(root), "path": relative_target}

    def worktree_prune(self, project_id: str) -> dict[str, Any]:
        self.consent.require_writes()
        project_id, root = self._root(project_id)
        output = self._run(root, ["worktree", "prune", "-v"])["output"]
        return {"project": project_id, "repo": str(root), "output": output}
