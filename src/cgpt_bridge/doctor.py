from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from cgpt_bridge.config import BridgeConfig


def doctor_report(config: BridgeConfig) -> dict[str, Any]:
    checks: list[dict[str, Any]] = [{"name": "git", "ok": shutil.which("git") is not None}]
    for project_id in sorted(config.projects):
        try:
            project = config.project(project_id)
            checks.append({"name": f"project:{project_id}", "ok": project.root.is_dir()})
            for task, command in project.validation.items():
                checks.append({"name": f"validation:{project_id}:{task}", "ok": shutil.which(command[0]) is not None or Path(command[0]).is_file()})
        except (ValueError, FileNotFoundError):
            checks.append({"name": f"project:{project_id}", "ok": False})
    return {"ok": all(check["ok"] for check in checks), "checks": checks}
