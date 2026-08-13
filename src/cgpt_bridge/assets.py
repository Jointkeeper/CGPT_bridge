from __future__ import annotations

import base64
import binascii
import os
import shutil
import struct
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cgpt_bridge.config import BridgeConfig, ProjectConfig
from cgpt_bridge.safety import Consent, move_to_trash, resolve_project_path, sha256_file

MAX_BINARY_BYTES = 8 * 1024 * 1024
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _png_info(data: bytes) -> dict[str, Any]:
    if len(data) < 33 or not data.startswith(PNG_SIGNATURE) or data[12:16] != b"IHDR" or data[8:12] != b"\x00\x00\x00\r":
        raise ValueError("PNG signature or IHDR is invalid.")
    width, height, bit_depth, color_type, _compression, _filter, _interlace = struct.unpack(">IIBBBBB", data[16:29])
    if width < 1 or height < 1:
        raise ValueError("PNG dimensions are invalid.")
    return {"mime_type": "image/png", "width": width, "height": height, "alpha": color_type in {4, 6}, "color_type": color_type, "bit_depth": bit_depth}


class AssetService:
    def __init__(self, config: BridgeConfig, consent: Consent) -> None:
        self.config = config
        self.consent = consent

    def _project(self, project_id: str) -> ProjectConfig:
        return self.config.project(project_id)

    def _asset_path(self, project: ProjectConfig, path: str) -> Path:
        target = resolve_project_path(project.root, path)
        relative = target.relative_to(project.root).as_posix()
        if not any(relative == asset_dir or relative.startswith(asset_dir.rstrip("/") + "/") for asset_dir in project.asset_dirs):
            raise ValueError("Asset path must be inside a configured asset directory.")
        return target

    @staticmethod
    def _decode_base64(content: str) -> bytes:
        if not isinstance(content, str):
            raise ValueError("Binary content must be base64 text.")
        try:
            data = base64.b64decode(content, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("Binary content is not valid base64.") from exc
        if not data or len(data) > MAX_BINARY_BYTES:
            raise ValueError("Binary content is empty or too large.")
        return data

    @staticmethod
    def _validate_mime(data: bytes, mime_type: str) -> dict[str, Any]:
        if mime_type == "image/png":
            return _png_info(data)
        if mime_type == "application/octet-stream":
            return {"mime_type": mime_type}
        raise ValueError("Supported binary MIME types are image/png and application/octet-stream.")

    def _store(self, project: ProjectConfig, target: Path, data: bytes, mime_type: str, expected_sha256: str | None) -> dict[str, Any]:
        self.consent.require_writes()
        info = self._validate_mime(data, mime_type)
        backup_path = ""
        if target.exists():
            if not expected_sha256 or sha256_file(target) != expected_sha256:
                raise ValueError("expected_sha256 must match the current asset before replacing it.")
            backup = self.consent.state_root / "backups" / project.project_id / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") / target.relative_to(project.root)
            backup.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, backup)
            backup_path = str(backup)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(f".{target.name}.cgpt-bridge-{os.getpid()}.tmp")
        try:
            temporary.write_bytes(data)
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
        return {"project": project.project_id, "path": target.relative_to(project.root).as_posix(), "size_bytes": len(data), "sha256": sha256_file(target), "backup_path": backup_path, **info}

    def create_binary(self, project_id: str, path: str, base64_content: str, mime_type: str) -> dict[str, Any]:
        project = self._project(project_id)
        target = self._asset_path(project, path)
        if target.exists():
            raise FileExistsError(target.relative_to(project.root).as_posix())
        return self._store(project, target, self._decode_base64(base64_content), mime_type, None)

    def write_binary(self, project_id: str, path: str, base64_content: str, mime_type: str, *, expected_sha256: str) -> dict[str, Any]:
        project = self._project(project_id)
        target = self._asset_path(project, path)
        if not target.exists():
            raise FileNotFoundError(path)
        return self._store(project, target, self._decode_base64(base64_content), mime_type, expected_sha256)

    def import_staged(self, project_id: str, source_name: str, destination_path: str, *, expected_sha256: str | None = None) -> dict[str, Any]:
        if not isinstance(source_name, str) or Path(source_name).name != source_name:
            raise ValueError("Staged source must be a filename basename.")
        project = self._project(project_id)
        source = next((directory / source_name for directory in project.staging_dirs if (directory / source_name).is_file()), None)
        if source is None:
            raise FileNotFoundError(source_name)
        data = source.read_bytes()
        if len(data) > MAX_BINARY_BYTES:
            raise ValueError("Staged binary is too large.")
        target = self._asset_path(project, destination_path)
        if target.exists() and expected_sha256 is None:
            raise ValueError("expected_sha256 is required to replace an existing asset.")
        mime_type = "image/png" if data.startswith(PNG_SIGNATURE) else "application/octet-stream"
        return self._store(project, target, data, mime_type, expected_sha256)

    def metadata(self, project_id: str, path: str) -> dict[str, Any]:
        project = self._project(project_id)
        target = self._asset_path(project, path)
        if not target.is_file():
            raise FileNotFoundError(path)
        return {"project": project.project_id, "path": target.relative_to(project.root).as_posix(), "size_bytes": target.stat().st_size, "sha256": sha256_file(target), "extension": target.suffix.lower()}

    def inspect_image(self, project_id: str, path: str) -> dict[str, Any]:
        metadata = self.metadata(project_id, path)
        project = self._project(project_id)
        target = self._asset_path(project, path)
        if target.suffix.lower() != ".png":
            raise ValueError("Only PNG image inspection is supported in v1.0.")
        return {**metadata, **_png_info(target.read_bytes())}

    def validate(self, project_id: str, path: str, *, expected_width: int | None = None, expected_height: int | None = None, require_alpha: bool | None = None) -> dict[str, Any]:
        inspected = self.inspect_image(project_id, path)
        errors: list[str] = []
        if expected_width is not None and inspected["width"] != expected_width:
            errors.append(f"width is {inspected['width']}, expected {expected_width}")
        if expected_height is not None and inspected["height"] != expected_height:
            errors.append(f"height is {inspected['height']}, expected {expected_height}")
        if require_alpha is True and not inspected["alpha"]:
            errors.append("alpha channel is required")
        return {**inspected, "valid": not errors, "errors": errors}

    def delete(self, project_id: str, path: str, *, expected_sha256: str) -> dict[str, Any]:
        self.consent.require_writes()
        project = self._project(project_id)
        target = self._asset_path(project, path)
        trash_path = move_to_trash(project.root, self.consent.state_root / "trash" / project.project_id, target, expected_sha256)
        return {"project": project.project_id, "path": path, "trash_path": trash_path}
