from __future__ import annotations

import json
import re
import secrets
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


_PROJECT_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}$")


@dataclass(frozen=True)
class ProjectConfig:
    project_id: str
    root: Path
    asset_dirs: tuple[str, ...]
    staging_dirs: tuple[Path, ...]
    validation: dict[str, list[str]]
    python_executable: str = ""
    command_allowlist: tuple[str, ...] = ()
    protected_branches: tuple[str, ...] = ("main", "master")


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

    def add_project(
        self,
        project_id: str,
        root: Path,
        *,
        asset_dirs: list[str] | None = None,
        staging_dirs: list[Path] | None = None,
        validation: dict[str, list[str]] | None = None,
        python_executable: str | None = None,
        command_allowlist: list[str] | None = None,
        protected_branches: list[str] | None = None,
    ) -> None:
        normalized_id = str(project_id).strip().lower()
        if not _PROJECT_ID.fullmatch(normalized_id):
            raise ValueError("Project id must contain lowercase letters, numbers, _ or -.")
        resolved_root = Path(root).expanduser().resolve()
        if not resolved_root.is_dir():
            raise FileNotFoundError(f"Project root does not exist: {resolved_root}")
        safe_asset_dirs = tuple(asset_dirs or ["assets"])
        for asset_dir in safe_asset_dirs:
            candidate = Path(str(asset_dir).replace("\\", "/"))
            if not str(asset_dir).strip() or candidate.is_absolute() or ".." in candidate.parts:
                raise ValueError("Each asset directory must be a relative path inside the project.")
        resolved_staging_dirs: list[str] = []
        for staging_dir in staging_dirs or []:
            resolved = Path(staging_dir).expanduser().resolve()
            if not resolved.is_dir():
                raise FileNotFoundError(f"Staging directory does not exist: {resolved}")
            resolved_staging_dirs.append(str(resolved))
        safe_validation: dict[str, list[str]] = {}
        for name, command in (validation or {}).items():
            if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", str(name)):
                raise ValueError("Validation task names must contain lowercase letters, numbers, _ or -.")
            if not isinstance(command, list) or not command or not all(isinstance(item, str) and item for item in command):
                raise ValueError("Validation commands must be non-empty literal argument arrays.")
            safe_validation[str(name)] = list(command)
        safe_python_executable = ""
        if python_executable:
            resolved_python = Path(str(python_executable)).expanduser()
            if not resolved_python.is_file():
                raise FileNotFoundError(f"python_executable not found: {resolved_python}")
            safe_python_executable = str(resolved_python.resolve())
        safe_allowlist: list[str] = []
        for name in command_allowlist or []:
            value = str(name).strip()
            if not value or value in safe_allowlist:
                continue
            safe_allowlist.append(value)
        safe_protected: list[str] = []
        for name in (protected_branches if protected_branches is not None else ["main", "master"]):
            value = str(name).strip()
            if value and value not in safe_protected:
                safe_protected.append(value)
        self.projects[normalized_id] = {
            "root": str(resolved_root),
            "asset_dirs": list(safe_asset_dirs),
            "staging_dirs": resolved_staging_dirs,
            "validation": safe_validation,
            "python_executable": safe_python_executable,
            "command_allowlist": safe_allowlist,
            "protected_branches": safe_protected,
        }
        if not self.default_project:
            self.default_project = normalized_id

    def project(self, project_id: str) -> ProjectConfig:
        normalized_id = str(project_id).strip().lower()
        raw = self.projects.get(normalized_id)
        if not isinstance(raw, dict):
            raise ValueError(f"Unknown project '{project_id}'.")
        root = Path(str(raw.get("root", ""))).resolve()
        if not root.is_dir():
            raise FileNotFoundError(f"Configured project root does not exist: {root}")
        asset_dirs = tuple(str(item) for item in raw.get("asset_dirs", ["assets"]))
        staging_dirs = tuple(Path(str(item)).resolve() for item in raw.get("staging_dirs", []))
        validation = raw.get("validation", {})
        if not isinstance(validation, dict):
            raise ValueError("Invalid project validation configuration.")
        python_executable = str(raw.get("python_executable", ""))
        command_allowlist = tuple(str(item) for item in raw.get("command_allowlist", []))
        protected_branches = tuple(str(item) for item in raw.get("protected_branches", ["main", "master"])) or ("main", "master")
        return ProjectConfig(
            normalized_id, root, asset_dirs, staging_dirs, validation, python_executable, command_allowlist, protected_branches
        )

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({
            "token": self.token,
            "default_project": self.default_project,
            "projects": self.projects,
        }, indent=2) + "\n", encoding="utf-8")
