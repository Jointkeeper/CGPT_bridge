from __future__ import annotations

import hashlib
import os
import re
import shutil
import threading
from datetime import datetime, timezone
from pathlib import Path

_PROJECT_LOCKS: dict[str, threading.RLock] = {}
_LOCK_GUARD = threading.Lock()


def project_lock(project_id: str) -> threading.RLock:
    with _LOCK_GUARD:
        return _PROJECT_LOCKS.setdefault(str(project_id), threading.RLock())


_SECRET_NAMES = {
    ".env", ".env.local", ".env.production", ".env.development", ".env.test",
    "credentials.json", "secrets.json", "service-account.json", "id_rsa", "id_ed25519", ".pypirc", ".netrc",
}
_SECRET_SUFFIXES = {".pem", ".key", ".pfx", ".p12", ".jks", ".keystore"}
_SAFE_ENV_TEMPLATE_SUFFIXES = (".example", ".sample", ".template", ".dist")


def _is_safe_env_template(name: str) -> bool:
    lower = name.lower()
    return lower.startswith(".env.") and lower.endswith(_SAFE_ENV_TEMPLATE_SUFFIXES)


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
    name_lower = candidate.name.lower()
    if not _is_safe_env_template(name_lower) and (name_lower.startswith(".env") or name_lower in _SECRET_NAMES or candidate.suffix.lower() in _SECRET_SUFFIXES):
        raise ValueError("Secret-bearing paths are not available through CGPT Bridge.")
    return candidate


class Consent:
    def __init__(self, state_root: Path) -> None:
        self.state_root = Path(state_root)
        self.state_root.mkdir(parents=True, exist_ok=True)
        self._writes = self.state_root / "writes.enabled"

    def enable_writes(self) -> None:
        self._writes.write_text("enabled\n", encoding="ascii")

    def disable_writes(self) -> None:
        self._writes.unlink(missing_ok=True)

    def require_writes(self) -> None:
        if not self._writes.exists():
            raise PermissionError("Writes disabled locally. Enable them with cgpt-bridge writes on.")

    def writes_enabled(self) -> bool:
        return self._writes.exists()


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


def atomic_write_text(target: Path, content: str) -> None:
    """Write text via a same-directory temp file + os.replace, so a reader never observes a partial write."""
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.cgpt-bridge-{os.getpid()}.tmp")
    try:
        temporary.write_text(content, encoding="utf-8")
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def backup_text_file(consent_state_root: Path, project_id: str, project_root: Path, target: Path) -> str:
    """Copy target into the bridge-owned backup tree before it is overwritten. Returns the absolute backup path, or "" if target does not yet exist."""
    if not target.exists():
        return ""
    backup = consent_state_root / "backups" / str(project_id) / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") / target.relative_to(project_root)
    backup.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(target, backup)
    return str(backup)


_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def apply_unified_hunks(original: str, patch: str) -> str:
    """Apply unified-diff hunks (context/-/+ lines only, no file headers required) to original text."""
    had_trailing_newline = original.endswith("\n")
    source_lines = original.splitlines()
    patch_lines = patch.replace("\r\n", "\n").splitlines()

    hunks: list[tuple[int, list[str]]] = []
    current_start: int | None = None
    current_lines: list[str] = []
    for line in patch_lines:
        match = _HUNK.match(line)
        if match:
            if current_start is not None:
                hunks.append((current_start, current_lines))
            current_start = int(match.group(1))
            current_lines = []
            continue
        if current_start is None:
            if line.startswith(("diff --git ", "index ", "--- ", "+++ ")) or not line.strip():
                continue
            raise ValueError("Unified patch must contain @@ hunks.")
        if line.startswith("\\ No newline at end of file"):
            continue
        if not line or line[0] not in " +-":
            raise ValueError(f"Unsupported unified patch line: {line[:80]}")
        current_lines.append(line)
    if current_start is not None:
        hunks.append((current_start, current_lines))
    if not hunks:
        raise ValueError("Unified patch contains no hunks.")

    result = list(source_lines)
    offset = 0
    for old_start, hunk_lines in hunks:
        index = (0 if old_start == 0 else old_start - 1) + offset
        cursor = index
        replacement: list[str] = []
        consumed = 0
        produced = 0
        for line in hunk_lines:
            marker, value = line[0], line[1:]
            if marker == " ":
                if cursor >= len(result) or result[cursor] != value:
                    raise ValueError(f"Patch context mismatch near source line {cursor + 1}.")
                replacement.append(value)
                cursor += 1
                consumed += 1
                produced += 1
            elif marker == "-":
                if cursor >= len(result) or result[cursor] != value:
                    raise ValueError(f"Patch removal mismatch near source line {cursor + 1}.")
                cursor += 1
                consumed += 1
            elif marker == "+":
                replacement.append(value)
                produced += 1
        result[index : index + consumed] = replacement
        offset += produced - consumed

    updated = "\n".join(result)
    if had_trailing_newline:
        updated += "\n"
    return updated
