from __future__ import annotations

from pathlib import Path


def prohibited_paths(_repo_root: Path, tracked_paths: list[str]) -> list[str]:
    prohibited: list[str] = []
    for value in tracked_paths:
        path = value.replace("\\", "/")
        name = Path(path).name
        if name in {"config.json", "OPENAPI_READY.json", "ACTION_API_KEY.txt", "NGROK_PUBLIC_URL.txt"}:
            prohibited.append(path)
        elif path.startswith((".qa/", "bridge_state/", "ngrok_runtime/", "artifact_staging/")):
            prohibited.append(path)
        elif name.endswith((".log", ".jsonl", ".png", ".jpg", ".jpeg", ".webp")):
            prohibited.append(path)
    return prohibited
