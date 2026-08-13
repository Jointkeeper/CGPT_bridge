from __future__ import annotations

from typing import Any


_ACTIONS = {
    "/bridge/read": ("bridgeRead", "Read project metadata and approved text files."),
    "/bridge/edit": ("bridgeEdit", "Create or update approved project text files."),
    "/bridge/asset": ("bridgeAsset", "Inspect or update approved project assets."),
    "/bridge/validate": ("bridgeValidate", "Run a named project validation task."),
    "/bridge/git": ("bridgeGit", "Read safe Git information for a registered project."),
    "/bridge/admin": ("bridgeAdmin", "Read local bridge administration state."),
    "/visual": ("bridgeVisual", "Use optional managed visual adapters."),
}


def build_schema(server_url: str) -> dict[str, Any]:
    paths: dict[str, Any] = {}
    for path, (operation_id, summary) in _ACTIONS.items():
        fields = {"operation": {"type": "string"}, "project": {"type": "string"}, "path": {"type": "string"}, "content": {"type": "string"}, "task": {"type": "string"}}
        paths[path] = {"post": {"operationId": operation_id, "summary": summary, "x-openai-isConsequential": operation_id in {"bridgeEdit", "bridgeAsset", "bridgeVisual"}, "requestBody": {"required": True, "content": {"application/json": {"schema": {"type": "object", "properties": fields, "required": ["operation"], "additionalProperties": False}}}}, "responses": {"200": {"description": "Response"}}}}
    return {"openapi": "3.1.0", "info": {"title": "CGPT Bridge", "version": "0.1.0"}, "servers": [{"url": server_url.rstrip("/")}], "paths": paths}
