from __future__ import annotations

import hashlib
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path


_SECRET_NAMES = {".env", "credentials.json", "secrets.json", "id_rsa", "id_ed25519"}
_SECRET_SUFFIXES = {".pem", ".key", ".pfx", ".p12"}


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def resolve_project_path(project_root: Path, relative_path: str) -> Path:
    root = Path(project_root).resolve()
    raw = str(relative_path).replace("\\", "/").strip()
    if not raw or raw.startswith("/") or Path(raw).is_absolute():
        raise ValueError("Path must be relative to the configured project root.")
    parts = [part for part in raw.split("/") if part not in {"", "."}]
    if any(part == ".." for part in parts):
        raise ValueError("Path escapes the configured project root.")
    lexical = root
    for part in parts:
        lexical = lexical / part
        if lexical.is_symlink():
            raise ValueError("Symlinks are not available through CGPT Bridge.")
    candidate = lexical.resolve(strict=False)
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise ValueError("Path escapes the configured project root.") from exc
    if candidate.name.lower() in _SECRET_NAMES or candidate.suffix.lower() in _SECRET_SUFFIXES:
        raise ValueError("Secret-bearing paths are not available through CGPT Bridge.")
    return candidate


class Consent:
    def __init__(self, state_root: Path) -> None:
        self.state_root = Path(state_root)
        self.state_root.mkdir(parents=True, exist_ok=True)
        self._writes = self.state_root / "writes.enabled"
        self._ui = self.state_root / "ui.enabled"

    def enable_writes(self) -> None:
        self._writes.write_text("enabled\n", encoding="ascii")

    def disable_writes(self) -> None:
        self._writes.unlink(missing_ok=True)

    def enable_ui(self) -> None:
        self._ui.write_text("enabled\n", encoding="ascii")

    def disable_ui(self) -> None:
        self._ui.unlink(missing_ok=True)

    def require_writes(self) -> None:
        if not self._writes.exists():
            raise PermissionError("Writes disabled locally. Enable them with cgpt-bridge writes on.")

    def require_ui(self) -> None:
        if not self._ui.exists():
            raise PermissionError("UI control disabled locally. Enable it with cgpt-bridge ui on.")

    def writes_enabled(self) -> bool:
        return self._writes.exists()

    def ui_enabled(self) -> bool:
        return self._ui.exists()


def move_to_trash(project_root: Path, trash_root: Path, path: Path, expected_sha256: str) -> str:
    source = Path(path).resolve()
    actual = sha256_file(source)
    if actual != str(expected_sha256):
        raise ValueError("SHA-256 does not match the current file.")
    relative = source.relative_to(Path(project_root).resolve())
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    destination = Path(trash_root) / timestamp / relative
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(source), str(destination))
    return destination.relative_to(trash_root).as_posix()
