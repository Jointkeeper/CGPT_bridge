from __future__ import annotations

import difflib
import hashlib
import os
from pathlib import Path
from typing import Any

from cgpt_bridge.config import BridgeConfig
from cgpt_bridge.safety import Consent, apply_unified_hunks, atomic_write_text, backup_text_file, project_lock, resolve_project_path, sha256_file
from cgpt_bridge.constants import MAX_TEXT_BYTES, _TEXT_SUFFIXES

MAX_OPERATIONS = 50
OPERATION_KINDS = ("write", "patch_lines", "apply_patch")
_PYTHON_SUFFIXES = {".py", ".pyi", ".pytxt"}


def _restore(path: Path, original: bytes | None) -> None:
    """Put a single file back to its captured pre-transaction state (rollback helper)."""
    if original is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.cgpt-bridge-rollback-{os.getpid()}.tmp")
    try:
        temporary.write_bytes(original)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


class TransactionService:
    """Applies a batch of file operations atomically: any failure rolls back every write already made in the same call.

    Each item of ``operations`` is a dict with:
      - ``path``: str, project-relative path (required).
      - ``kind``: one of ``"write"``, ``"patch_lines"``, ``"apply_patch"`` (required).
      - ``expected_sha256``: str, required the first time a given path is touched in the call
        *if that path already exists on disk*. A brand-new file created via ``kind="write"``
        does not need it. Every later operation in the same call that targets the same path
        (a "chained" edit) is built on the in-memory result of the previous operation on that
        path and does not need (and does not re-check) ``expected_sha256``.
      - ``content``: str, required for ``kind="write"``.
      - ``start_line`` / ``end_line`` / ``replacement``: required for ``kind="patch_lines"``
        (1-based, inclusive, same semantics as ``BridgeServices.patch``).
      - ``patch``: str, required for ``kind="apply_patch"`` (unified-diff hunks, applied via
        ``safety.apply_unified_hunks``).
    """

    def __init__(self, config: BridgeConfig, consent: Consent) -> None:
        self.config = config
        self.consent = consent

    # -- shared resolution -------------------------------------------------

    @staticmethod
    def _validate_operations(operations: Any) -> None:
        if not isinstance(operations, list) or not operations:
            raise ValueError("Transaction requires at least 1 operation.")
        if len(operations) > MAX_OPERATIONS:
            raise ValueError(f"Transaction supports at most {MAX_OPERATIONS} operations per call.")

    @staticmethod
    def _operation_target(root: Path, operation: Any) -> Path:
        if not isinstance(operation, dict):
            raise ValueError("Each transaction operation must be an object.")
        if operation.get("kind") not in OPERATION_KINDS:
            raise ValueError(f"Unsupported transaction operation kind: {operation.get('kind')!r}")
        path_value = operation.get("path")
        if not isinstance(path_value, str) or not path_value:
            raise ValueError("Each transaction operation requires a path.")
        target = resolve_project_path(root, path_value)
        if target.suffix.lower() not in _TEXT_SUFFIXES:
            raise ValueError(f"File type is not available as text: {path_value}")
        return target

    @staticmethod
    def _resolve_operation(target: Path, operation: dict[str, Any], working: dict[Path, str], original: bytes | None) -> str:
        """Compute the resulting text for one operation. Pure - performs no disk writes."""
        kind = operation["kind"]
        path_value = operation["path"]
        chained = target in working
        if chained:
            body = working[target]
        elif original is not None:
            expected = operation.get("expected_sha256")
            actual = hashlib.sha256(original).hexdigest()
            if not isinstance(expected, str) or not expected or expected.lower() != actual:
                raise ValueError(f"expected_sha256 must match the current file before editing it: {path_value}")
            # Text-mode read (not a raw-bytes decode) so CRLF-on-disk content normalizes to "\n"
            # here, matching what atomic_write_text's text-mode write expects on the way back out
            # - decoding raw bytes would let an existing "\r\n" survive into the working text and
            # get doubled when write_text() re-translates "\n" to os.linesep.
            body = target.read_text(encoding="utf-8")
        elif kind == "write":
            body = ""
        else:
            raise FileNotFoundError(f"Cannot apply '{kind}' to a file that does not exist: {path_value}")

        if kind == "write":
            content = operation.get("content")
            if not isinstance(content, str):
                raise ValueError(f"write operation requires string content: {path_value}")
            new_content = content
        elif kind == "patch_lines":
            start_line = operation.get("start_line")
            end_line = operation.get("end_line")
            replacement = operation.get("replacement")
            if not isinstance(start_line, int) or not isinstance(end_line, int) or not isinstance(replacement, str):
                raise ValueError(f"patch_lines requires integer start_line/end_line and string replacement: {path_value}")
            lines = body.splitlines(keepends=True)
            if start_line < 1 or end_line < start_line or end_line > len(lines):
                raise ValueError(f"Patch line range is outside the file: {path_value}")
            new_content = "".join(lines[: start_line - 1]) + replacement + "".join(lines[end_line:])
        else:  # kind == "apply_patch"
            patch_text = operation.get("patch")
            if not isinstance(patch_text, str) or not patch_text:
                raise ValueError(f"apply_patch requires patch text: {path_value}")
            try:
                new_content = apply_unified_hunks(body, patch_text)
            except ValueError as exc:
                raise ValueError(f"apply_patch failed for {path_value}: {exc}") from exc

        if len(new_content.encode("utf-8")) > MAX_TEXT_BYTES:
            raise ValueError(f"Resulting content exceeds the size limit for {path_value}")
        return new_content

    # -- public API ----------------------------------------------------------

    def apply_transaction(self, project_id: str, *, operations: list[dict[str, Any]]) -> dict[str, Any]:
        self.consent.require_writes()
        project = self.config.project(project_id)
        root = project.root
        self._validate_operations(operations)

        with project_lock(project.project_id):
            originals: dict[Path, bytes | None] = {}
            working: dict[Path, str] = {}
            applied: list[dict[str, Any]] = []
            try:
                for operation in operations:
                    target = self._operation_target(root, operation)
                    if target not in originals:
                        originals[target] = target.read_bytes() if target.exists() else None
                    new_content = self._resolve_operation(target, operation, working, originals[target])
                    backup_path = backup_text_file(self.consent.state_root, project.project_id, root, target)
                    atomic_write_text(target, new_content)
                    working[target] = new_content
                    applied.append(
                        {
                            "path": target.relative_to(root).as_posix(),
                            "kind": operation["kind"],
                            "sha256": sha256_file(target),
                            "backup_path": backup_path,
                        }
                    )
                return {
                    "project": project.project_id,
                    "committed": True,
                    "rolled_back": False,
                    "operations": applied,
                }
            except (ValueError, PermissionError, FileNotFoundError, FileExistsError):
                for path, original in originals.items():
                    _restore(path, original)
                raise

    def preview_transaction(self, project_id: str, *, operations: list[dict[str, Any]]) -> dict[str, Any]:
        project = self.config.project(project_id)
        root = project.root
        self._validate_operations(operations)

        originals: dict[Path, bytes | None] = {}
        working: dict[Path, str] = {}
        previews: list[dict[str, Any]] = []
        for operation in operations:
            target = self._operation_target(root, operation)
            if target not in originals:
                originals[target] = target.read_bytes() if target.exists() else None
            new_content = self._resolve_operation(target, operation, working, originals[target])
            working[target] = new_content

            original = originals[target]
            # Text-mode read (see _resolve_operation) so the diff base matches the "\n"-normalized
            # working text rather than raw on-disk bytes that may contain CRLF.
            original_text = target.read_text(encoding="utf-8") if original is not None else ""
            diff = "".join(
                difflib.unified_diff(
                    original_text.splitlines(keepends=True),
                    new_content.splitlines(keepends=True),
                    fromfile=f"a/{target.name}",
                    tofile=f"b/{target.name}",
                )
            )
            preview: dict[str, Any] = {
                "path": target.relative_to(root).as_posix(),
                "kind": operation["kind"],
                "existed_before": original is not None,
                "unchanged": original_text == new_content,
                "would_be_sha256": hashlib.sha256(new_content.encode("utf-8")).hexdigest(),
                "diff": diff,
            }
            if target.suffix.lower() in _PYTHON_SUFFIXES:
                try:
                    compile(new_content, target.name, "exec")
                    preview["syntax_ok"] = True
                    preview["syntax_error"] = None
                except SyntaxError as exc:
                    preview["syntax_ok"] = False
                    preview["syntax_error"] = f"{exc.msg} (line {exc.lineno}, col {exc.offset})"
            previews.append(preview)

        return {
            "project": project.project_id,
            "operations": previews,
            "any_syntax_errors": any(item.get("syntax_ok") is False for item in previews),
        }
