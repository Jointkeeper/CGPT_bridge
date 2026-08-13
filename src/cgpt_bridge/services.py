from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from cgpt_bridge.config import BridgeConfig
from cgpt_bridge.safety import Consent, resolve_project_path


class BridgeServices:
    def __init__(self, config: BridgeConfig, consent: Consent) -> None:
        self.config = config
        self.consent = consent

    def _project_root(self, project_id: str) -> Path:
        project = self.config.projects.get(str(project_id).strip().lower())
        if not isinstance(project, dict):
            raise ValueError(f"Unknown project '{project_id}'.")
        return Path(str(project["root"])).resolve()

    def read(self, project_id: str, path: str) -> dict[str, Any]:
        root = self._project_root(project_id)
        target = resolve_project_path(root, path)
        if not target.is_file() or target.suffix.lower() not in {".txt", ".md", ".json", ".py", ".cs", ".gd", ".ts", ".js", ".yaml", ".yml"}:
            raise ValueError("File type is not readable as text.")
        return {"project": project_id, "path": target.relative_to(root).as_posix(), "content": target.read_text(encoding="utf-8")}

    def write(self, project_id: str, path: str, content: str) -> dict[str, Any]:
        self.consent.require_writes()
        root = self._project_root(project_id)
        target = resolve_project_path(root, path)
        if target.suffix.lower() not in {".txt", ".md", ".json", ".py", ".cs", ".gd", ".ts", ".js", ".yaml", ".yml"}:
            raise ValueError("File type is not writable as text.")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(str(content), encoding="utf-8")
        return {"project": project_id, "path": target.relative_to(root).as_posix(), "size_bytes": target.stat().st_size}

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
