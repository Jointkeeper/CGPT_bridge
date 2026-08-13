from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from cgpt_bridge.config import BridgeConfig
from cgpt_bridge.safety import Consent, resolve_project_path

MAX_GIT_OUTPUT = 120_000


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
    def _run(root: Path, arguments: list[str]) -> dict[str, Any]:
        result = subprocess.run(["git", *arguments], cwd=root, text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=60, check=False, shell=False)
        output = (result.stdout + result.stderr)[-MAX_GIT_OUTPUT:]
        if result.returncode != 0:
            raise ValueError(output.strip() or "Git command failed.")
        return {"output": output}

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
