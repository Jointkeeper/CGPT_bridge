from __future__ import annotations

import os
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cgpt_bridge.config import BridgeConfig
from cgpt_bridge.safety import Consent, resolve_project_path, sha256_file

MAX_TEXT_BYTES = 1 * 1024 * 1024
MAX_READ_LINES = 400


class BridgeServices:
    def __init__(self, config: BridgeConfig, consent: Consent) -> None:
        self.config = config
        self.consent = consent

    def _project_root(self, project_id: str) -> Path:
        project = self.config.projects.get(str(project_id).strip().lower())
        if not isinstance(project, dict):
            raise ValueError(f"Unknown project '{project_id}'.")
        return Path(str(project["root"])).resolve()

    def read(self, project_id: str, path: str, start_line: int = 1, end_line: int = MAX_READ_LINES) -> dict[str, Any]:
        root = self._project_root(project_id)
        target = resolve_project_path(root, path)
        if not target.is_file() or target.suffix.lower() not in {".txt", ".md", ".json", ".py", ".cs", ".gd", ".ts", ".js", ".yaml", ".yml"}:
            raise ValueError("File type is not readable as text.")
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
        if target.suffix.lower() not in {".txt", ".md", ".json", ".py", ".cs", ".gd", ".ts", ".js", ".yaml", ".yml"}:
            raise ValueError("File type is not writable as text.")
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

    def asset_metadata(self, project_id: str, path: str) -> dict[str, Any]:
        root = self._project_root(project_id)
        target = resolve_project_path(root, path)
        if not target.is_file():
            raise FileNotFoundError(path)
        return {"project": project_id, "path": target.relative_to(root).as_posix(), "size_bytes": target.stat().st_size, "sha256": sha256_file(target), "extension": target.suffix.lower()}

    def admin_status(self) -> dict[str, Any]:
        return {"projects": sorted(self.config.projects), "default_project": self.config.default_project, "writes_enabled": self.consent.writes_enabled(), "ui_control_enabled": self.consent.ui_enabled()}

    def git_status(self, project_id: str) -> dict[str, Any]:
        root = self._project_root(project_id)
        result = subprocess.run(["git", "status", "--short", "--branch"], cwd=root, text=True, encoding="utf-8", capture_output=True, timeout=30, check=False)
        if result.returncode != 0:
            raise ValueError("Configured project is not a usable Git repository.")
        return {"project": project_id, "status": result.stdout}

    def validate(self, project_id: str, task: str) -> dict[str, Any]:
        project_id = str(project_id).strip().lower()
        root = self._project_root(project_id)
        configured = self.config.projects[project_id].get("validation", {})
        command = configured.get(task) if isinstance(configured, dict) else None
        if not isinstance(command, list) or not command or not all(isinstance(item, str) and item for item in command):
            raise ValueError(f"Validation task '{task}' is not configured.")
        result = subprocess.run(command, cwd=root, text=True, encoding="utf-8", capture_output=True, timeout=180, check=False, shell=False)
        return {"project": project_id, "task": task, "exit_code": result.returncode, "output": (result.stdout + result.stderr)[-120000:]}
