from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class AuditLog:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def append(self, event: str, project: str, details: dict[str, Any]) -> None:
        safe_details = {key: value for key, value in details.items() if key not in {"token", "content", "base64_content", "authorization"}}
        record = {"timestamp_utc": datetime.now(timezone.utc).isoformat(), "event": event, "project": project, **safe_details}
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    def recent(self, limit: int) -> list[dict[str, Any]]:
        if not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValueError("Audit limit must be from 1 to 100.")
        if not self.path.is_file():
            return []
        lines = self.path.read_text(encoding="utf-8", errors="replace").splitlines()[-limit:]
        return [record for line in lines if isinstance((record := json.loads(line)), dict)]
