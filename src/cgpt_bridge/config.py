from __future__ import annotations

import json
import re
import secrets
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


_PROJECT_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}$")


@dataclass
class BridgeConfig:
    path: Path
    token: str
    projects: dict[str, dict[str, Any]] = field(default_factory=dict)
    default_project: str = ""

    @classmethod
    def initialize(cls, path: Path) -> "BridgeConfig":
        if path.exists():
            return cls.load(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        return cls(path=path, token=secrets.token_urlsafe(32))

    @classmethod
    def load(cls, path: Path) -> "BridgeConfig":
        data = json.loads(path.read_text(encoding="utf-8"))
        token = str(data.get("token", ""))
        projects = data.get("projects", {})
        default_project = str(data.get("default_project", ""))
        if not isinstance(projects, dict) or not re.fullmatch(r"[A-Za-z0-9_-]{32,}", token):
            raise ValueError("Invalid CGPT Bridge configuration.")
        return cls(path=path, token=token, projects=projects, default_project=default_project)

    def add_project(self, project_id: str, root: Path) -> None:
        normalized_id = str(project_id).strip().lower()
        if not _PROJECT_ID.fullmatch(normalized_id):
            raise ValueError("Project id must contain lowercase letters, numbers, _ or -.")
        resolved_root = Path(root).expanduser().resolve()
        if not resolved_root.is_dir():
            raise FileNotFoundError(f"Project root does not exist: {resolved_root}")
        self.projects[normalized_id] = {"root": str(resolved_root), "validation": {}}
        if not self.default_project:
            self.default_project = normalized_id

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({
            "token": self.token,
            "default_project": self.default_project,
            "projects": self.projects,
        }, indent=2) + "\n", encoding="utf-8")
