from __future__ import annotations

from typing import Any


_ACTIONS = {
    "/bridge/read": ("bridgeRead", "Read approved project files and metadata.", ["projects", "tree", "read", "search", "metadata"]),
    "/bridge/edit": ("bridgeEdit", "Create, update, patch, or trash approved project text files.", ["create", "write", "replace", "patch", "delete"]),
    "/bridge/asset": ("bridgeAsset", "Inspect project asset metadata.", ["metadata"]),
    "/bridge/validate": ("bridgeValidate", "Run a named project validation task.", ["run"]),
    "/bridge/git": ("bridgeGit", "Read safe Git status for a registered project.", ["status"]),
    "/bridge/admin": ("bridgeAdmin", "Read local bridge administration state.", ["status"]),
    "/visual": ("bridgeVisual", "Report configured visual adapter support.", ["status"]),
}


def build_schema(server_url: str) -> dict[str, Any]:
    paths: dict[str, Any] = {}
    for path, (operation_id, summary, operations) in _ACTIONS.items():
        fields = {"operation": {"type": "string", "enum": operations}, "project": {"type": "string"}, "path": {"type": "string"}, "content": {"type": "string", "maxLength": 1048576}, "task": {"type": "string"}, "query": {"type": "string", "maxLength": 200}, "old": {"type": "string"}, "new": {"type": "string"}, "replacement": {"type": "string"}, "expected_sha256": {"type": "string"}, "start_line": {"type": "integer", "minimum": 1}, "end_line": {"type": "integer", "minimum": 1}, "max_depth": {"type": "integer", "minimum": 0, "maximum": 12}, "limit": {"type": "integer", "minimum": 1, "maximum": 800}}
        paths[path] = {"post": {"operationId": operation_id, "summary": summary, "x-openai-isConsequential": operation_id == "bridgeEdit", "requestBody": {"required": True, "content": {"application/json": {"schema": {"type": "object", "properties": fields, "required": ["operation"], "additionalProperties": False}}}}, "responses": {"200": {"description": "Response"}}}}
    return {"openapi": "3.1.0", "info": {"title": "CGPT Bridge", "version": "0.1.0"}, "servers": [{"url": server_url.rstrip("/")}], "paths": paths}
