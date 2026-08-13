from __future__ import annotations

import os
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cgpt_bridge.assets import AssetService
from cgpt_bridge.audit import AuditLog
from cgpt_bridge.config import BridgeConfig
from cgpt_bridge.git_ops import GitService
from cgpt_bridge.safety import Consent, move_to_trash, resolve_project_path, sha256_file

MAX_TEXT_BYTES = 1 * 1024 * 1024
MAX_READ_LINES = 400
MAX_TREE_ENTRIES = 800
MAX_SEARCH_RESULTS = 200
_TEXT_SUFFIXES = {".txt", ".md", ".json", ".py", ".cs", ".gd", ".ts", ".js", ".yaml", ".yml"}
_IGNORED_PARTS = {".git", ".hg", ".svn", ".cgpt-bridge", "node_modules", "__pycache__"}


class BridgeServices:
    def __init__(self, config: BridgeConfig, consent: Consent) -> None:
        self.config = config
        self.consent = consent
        self.assets = AssetService(config, consent)
        self.git = GitService(config, consent)
        self.audit_log = AuditLog(consent.state_root / "audit.jsonl")

    def _project_root(self, project_id: str) -> Path:
        return self.config.project(project_id).root

    @staticmethod
    def _visible(path: Path, root: Path) -> bool:
        return not any(part in _IGNORED_PARTS for part in path.relative_to(root).parts)

    @staticmethod
    def _require_text_path(target: Path) -> None:
        if target.suffix.lower() not in _TEXT_SUFFIXES:
            raise ValueError("File type is not available as text.")

    def read(self, project_id: str, path: str, start_line: int = 1, end_line: int = MAX_READ_LINES) -> dict[str, Any]:
        root = self._project_root(project_id)
        target = resolve_project_path(root, path)
        if not target.is_file() or not self._visible(target, root):
            raise ValueError("File is not readable through CGPT Bridge.")
        self._require_text_path(target)
        if target.stat().st_size > MAX_TEXT_BYTES:
            raise ValueError("Text file is too large for the public API limit.")
        if not isinstance(start_line, int) or not isinstance(end_line, int) or start_line < 1 or end_line < start_line or end_line - start_line + 1 > MAX_READ_LINES:
            raise ValueError(f"Read range must contain from 1 to {MAX_READ_LINES} lines.")
        lines = target.read_text(encoding="utf-8").splitlines(keepends=True)
        return {"project": project_id, "path": target.relative_to(root).as_posix(), "start_line": start_line, "end_line": min(end_line, len(lines)), "content": "".join(lines[start_line - 1:end_line])}

    def write(self, project_id: str, path: str, content: str, expected_sha256: str | None = None) -> dict[str, Any]:
        self.consent.require_writes()
        root = self._project_root(project_id)
        target = resolve_project_path(root, path)
        self._require_text_path(target)
        if not isinstance(content, str) or len(content.encode("utf-8")) > MAX_TEXT_BYTES:
            raise ValueError("Text content is too large for the public API limit.")
        target.parent.mkdir(parents=True, exist_ok=True)
        backup_path = ""
        if target.exists():
            if not expected_sha256 or sha256_file(target) != expected_sha256:
                raise ValueError("expected_sha256 must match the current file before replacing it.")
            backup = self.consent.state_root / "backups" / str(project_id) / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") / target.relative_to(root)
            backup.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, backup)
            backup_path = str(backup)
        temporary = target.with_name(f".{target.name}.cgpt-bridge-{os.getpid()}.tmp")
        try:
            temporary.write_text(content, encoding="utf-8")
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
        return {"project": project_id, "path": target.relative_to(root).as_posix(), "size_bytes": target.stat().st_size, "sha256": sha256_file(target), "backup_path": backup_path}

    def create(self, project_id: str, path: str, content: str) -> dict[str, Any]:
        self.consent.require_writes()
        root = self._project_root(project_id)
        target = resolve_project_path(root, path)
        self._require_text_path(target)
        if target.exists():
            raise FileExistsError(target.relative_to(root).as_posix())
        return self.write(project_id, path, content)

    def replace(self, project_id: str, path: str, old: str, new: str, *, expected_sha256: str) -> dict[str, Any]:
        current = self.read(project_id, path)["content"]
        if not expected_sha256 or sha256_file(resolve_project_path(self._project_root(project_id), path)) != expected_sha256:
            raise ValueError("expected_sha256 must match the current file before replacing it.")
        if not old or current.count(old) != 1:
            raise ValueError("Replacement text must occur exactly once.")
        return self.write(project_id, path, current.replace(old, new, 1), expected_sha256=expected_sha256)

    def patch(self, project_id: str, path: str, start_line: int, end_line: int, replacement: str, *, expected_sha256: str) -> dict[str, Any]:
        current = self.read(project_id, path)["content"]
        lines = current.splitlines(keepends=True)
        if not isinstance(start_line, int) or not isinstance(end_line, int) or start_line < 1 or end_line < start_line or end_line > len(lines):
            raise ValueError("Patch line range is outside the file.")
        updated = "".join(lines[:start_line - 1]) + replacement + "".join(lines[end_line:])
        return self.write(project_id, path, updated, expected_sha256=expected_sha256)

    def delete(self, project_id: str, path: str, *, expected_sha256: str) -> dict[str, Any]:
        self.consent.require_writes()
        root = self._project_root(project_id)
        target = resolve_project_path(root, path)
        if not target.is_file() or not self._visible(target, root):
            raise ValueError("File is not available for deletion.")
        trash_path = move_to_trash(root, self.consent.state_root / "trash" / str(project_id), target, expected_sha256)
        return {"project": project_id, "path": path, "trash_path": trash_path}

    def tree(self, project_id: str, path: str = ".", *, max_depth: int = 6, limit: int = MAX_TREE_ENTRIES) -> dict[str, Any]:
        root = self._project_root(project_id)
        target = root if path in {"", "."} else resolve_project_path(root, path)
        if not target.is_dir() or not 0 <= max_depth <= 12 or not 1 <= limit <= MAX_TREE_ENTRIES:
            raise ValueError("Invalid tree request.")
        result: list[str] = []
        for candidate in sorted(target.rglob("*")):
            if not candidate.is_file() or not self._visible(candidate, root):
                continue
            depth = len(candidate.relative_to(target).parts)
            if depth <= max_depth:
                result.append(candidate.relative_to(root).as_posix())
            if len(result) >= limit:
                break
        return {"project": project_id, "path": target.relative_to(root).as_posix() if target != root else ".", "paths": result}

    def search(self, project_id: str, query: str, path: str = ".") -> dict[str, Any]:
        if not isinstance(query, str) or not 1 <= len(query) <= 200:
            raise ValueError("Search query must contain from 1 to 200 characters.")
        root = self._project_root(project_id)
        target = root if path in {"", "."} else resolve_project_path(root, path)
        if not target.is_dir():
            raise ValueError("Search path must be a directory.")
        matches: list[str] = []
        for candidate in sorted(target.rglob("*")):
            if not candidate.is_file() or not self._visible(candidate, root) or candidate.suffix.lower() not in _TEXT_SUFFIXES:
                continue
            if candidate.stat().st_size <= MAX_TEXT_BYTES and query in candidate.read_text(encoding="utf-8", errors="replace"):
                matches.append(candidate.relative_to(root).as_posix())
            if len(matches) >= MAX_SEARCH_RESULTS:
                break
        return {"project": project_id, "query": query, "paths": matches}

    def asset_metadata(self, project_id: str, path: str) -> dict[str, Any]:
        return self.assets.metadata(project_id, path)

    def projects(self) -> dict[str, Any]:
        return {"projects": sorted(self.config.projects), "default_project": self.config.default_project}

    def metadata(self, project_id: str, path: str) -> dict[str, Any]:
        root = self._project_root(project_id)
        target = resolve_project_path(root, path)
        if not target.is_file() or not self._visible(target, root):
            raise ValueError("File is not available through CGPT Bridge.")
        return {"project": project_id, "path": target.relative_to(root).as_posix(), "size_bytes": target.stat().st_size, "sha256": sha256_file(target), "extension": target.suffix.lower()}

    def admin_status(self) -> dict[str, Any]:
        return {"projects": sorted(self.config.projects), "default_project": self.config.default_project, "writes_enabled": self.consent.writes_enabled(), "ui_control_enabled": self.consent.ui_enabled()}

    def admin_audit(self, limit: int = 50) -> dict[str, Any]:
        return {"events": self.audit_log.recent(limit)}

    def admin_backups(self, limit: int = 50) -> dict[str, Any]:
        if not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValueError("Backup limit must be from 1 to 100.")
        root = self.consent.state_root / "backups"
        entries = sorted((path for path in root.rglob("*") if path.is_file()), reverse=True)[:limit] if root.is_dir() else []
        return {"backups": [{"path": str(path.relative_to(self.consent.state_root)), "size_bytes": path.stat().st_size} for path in entries]}

    def admin_consent(self) -> dict[str, Any]:
        return {"writes_enabled": self.consent.writes_enabled(), "ui_control_enabled": self.consent.ui_enabled(), "managed_locally": True}

    def git_status(self, project_id: str) -> dict[str, Any]:
        return self.git.status(project_id)

    def validate(self, project_id: str, task: str) -> dict[str, Any]:
        project_id = str(project_id).strip().lower()
        root = self._project_root(project_id)
        configured = self.config.projects[project_id].get("validation", {})
        command = configured.get(task) if isinstance(configured, dict) else None
        if not isinstance(command, list) or not command or not all(isinstance(item, str) and item for item in command):
            raise ValueError(f"Validation task '{task}' is not configured.")
        result = subprocess.run(command, cwd=root, text=True, encoding="utf-8", capture_output=True, timeout=180, check=False, shell=False)
        return {"project": project_id, "task": task, "exit_code": result.returncode, "output": (result.stdout + result.stderr)[-120000:]}
