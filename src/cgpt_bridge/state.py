from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class StatePaths:
    root: Path

    @property
    def config(self) -> Path:
        return self.root / "config.json"

    @property
    def audit(self) -> Path:
        return self.root / "audit.jsonl"

    @property
    def trash(self) -> Path:
        return self.root / "trash"

    @classmethod
    def for_current_user(cls) -> "StatePaths":
        if sys.platform == "win32":
            base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        elif sys.platform == "darwin":
            base = Path.home() / "Library" / "Application Support"
        else:
            base = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state"))
        root = base / "CGPT Bridge"
        root.mkdir(parents=True, exist_ok=True)
        return cls(root=root)
