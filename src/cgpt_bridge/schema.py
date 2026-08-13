from __future__ import annotations

from typing import Any

from cgpt_bridge import __version__


_ACTIONS = {
    "/bridge/read": ("bridgeRead", "Read approved project files and metadata.", ["projects", "tree", "read", "search", "metadata"]),
    "/bridge/edit": ("bridgeEdit", "Create, update, patch, or trash approved project text files.", ["create", "write", "replace", "patch", "delete"]),
    "/bridge/asset": ("bridgeAsset", "Safely create, import, inspect, validate, or trash binary assets.", ["create_binary", "write_binary", "import", "metadata", "image_inspect", "validate", "delete"]),
    "/bridge/validate": ("bridgeValidate", "Run a named project validation task.", ["run"]),
    "/bridge/git": ("bridgeGit", "Read Git state or stage and commit explicit project files.", ["status", "diff", "branches", "log", "worktrees", "stage", "commit"]),
    "/bridge/admin": ("bridgeAdmin", "Read bridge status, consent, audit, and backups.", ["status", "audit", "backups", "consent"]),
}


def build_schema(server_url: str) -> dict[str, Any]:
    paths: dict[str, Any] = {}
    for path, (operation_id, summary, operations) in _ACTIONS.items():
        fields = {"operation": {"type": "string", "enum": operations}, "project": {"type": "string"}, "path": {"type": "string"}, "paths": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 100}, "message": {"type": "string", "minLength": 1, "maxLength": 200}, "content": {"type": "string", "maxLength": 1048576}, "base64_content": {"type": "string", "maxLength": 11184812}, "mime_type": {"type": "string", "enum": ["image/png", "application/octet-stream"]}, "source_name": {"type": "string"}, "expected_width": {"type": "integer", "minimum": 1}, "expected_height": {"type": "integer", "minimum": 1}, "require_alpha": {"type": "boolean"}, "task": {"type": "string"}, "query": {"type": "string", "maxLength": 200}, "old": {"type": "string"}, "new": {"type": "string"}, "replacement": {"type": "string"}, "expected_sha256": {"type": "string"}, "start_line": {"type": "integer", "minimum": 1}, "end_line": {"type": "integer", "minimum": 1}, "max_depth": {"type": "integer", "minimum": 0, "maximum": 12}, "limit": {"type": "integer", "minimum": 1, "maximum": 800}}
        paths[path] = {"post": {"operationId": operation_id, "summary": summary, "x-openai-isConsequential": operation_id in {"bridgeEdit", "bridgeAsset", "bridgeGit"}, "requestBody": {"required": True, "content": {"application/json": {"schema": {"type": "object", "properties": fields, "required": ["operation"], "additionalProperties": False}}}}, "responses": {"200": {"description": "Response"}}}}
    return {"openapi": "3.1.0", "info": {"title": "CGPT Bridge", "version": __version__}, "servers": [{"url": server_url.rstrip("/")}], "paths": paths}
