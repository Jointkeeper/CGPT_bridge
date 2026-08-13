from __future__ import annotations

import hmac
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from cgpt_bridge.services import BridgeServices


class BridgeHttpServer(ThreadingHTTPServer):
    def __init__(self, address: tuple[str, int], services: BridgeServices, token: str) -> None:
        self.services = services
        self.token = token
        super().__init__(address, _Handler)


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, _format: str, *_args: Any) -> None:
        pass

    def _json(self, status: int, payload: dict[str, Any]) -> None:
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _authorized(self) -> bool:
        return hmac.compare_digest(self.headers.get("Authorization", ""), f"Bearer {self.server.token}")

    def do_GET(self) -> None:
        if self.path == "/health":
            self._json(200, {"ok": True, "service": "CGPT Bridge"})
        else:
            self._json(404, {"error": "Not found"})

    def do_POST(self) -> None:
        if not self._authorized():
            self._json(401, {"error": "Unauthorized"})
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 6_000_000:
                raise ValueError("Invalid body size.")
            body = json.loads(self.rfile.read(size).decode("utf-8"))
            if not isinstance(body, dict):
                raise ValueError("JSON body must be an object.")
            services = self.server.services
            operation = body.get("operation")
            if self.path == "/bridge/read" and operation == "projects":
                result = services.projects()
            elif self.path == "/bridge/read" and operation == "tree":
                result = services.tree(body.get("project", ""), body.get("path", "."), max_depth=body.get("max_depth", 6), limit=body.get("limit", 800))
            elif self.path == "/bridge/read" and operation == "read":
                result = services.read(body.get("project", ""), body.get("path", ""), body.get("start_line", 1), body.get("end_line", 400))
            elif self.path == "/bridge/read" and operation == "search":
                result = services.search(body.get("project", ""), body.get("query", ""), body.get("path", "."))
            elif self.path == "/bridge/read" and operation == "metadata":
                result = services.metadata(body.get("project", ""), body.get("path", ""))
            elif self.path == "/bridge/edit" and operation == "create":
                result = services.create(body.get("project", ""), body.get("path", ""), body.get("content", ""))
            elif self.path == "/bridge/edit" and operation == "write":
                result = services.write(body.get("project", ""), body.get("path", ""), body.get("content", ""), body.get("expected_sha256"))
            elif self.path == "/bridge/edit" and operation == "replace":
                result = services.replace(body.get("project", ""), body.get("path", ""), body.get("old", ""), body.get("new", ""), expected_sha256=body.get("expected_sha256", ""))
            elif self.path == "/bridge/edit" and operation == "patch":
                result = services.patch(body.get("project", ""), body.get("path", ""), body.get("start_line"), body.get("end_line"), body.get("replacement", ""), expected_sha256=body.get("expected_sha256", ""))
            elif self.path == "/bridge/edit" and operation == "delete":
                result = services.delete(body.get("project", ""), body.get("path", ""), expected_sha256=body.get("expected_sha256", ""))
            elif self.path == "/bridge/asset" and operation == "metadata":
                result = services.asset_metadata(body.get("project", ""), body.get("path", ""))
            elif self.path == "/bridge/asset" and operation == "create_binary":
                result = services.assets.create_binary(body.get("project", ""), body.get("path", ""), body.get("base64_content", ""), body.get("mime_type", ""))
            elif self.path == "/bridge/asset" and operation == "write_binary":
                result = services.assets.write_binary(body.get("project", ""), body.get("path", ""), body.get("base64_content", ""), body.get("mime_type", ""), expected_sha256=body.get("expected_sha256", ""))
            elif self.path == "/bridge/asset" and operation == "import":
                result = services.assets.import_staged(body.get("project", ""), body.get("source_name", ""), body.get("path", ""), expected_sha256=body.get("expected_sha256"))
            elif self.path == "/bridge/asset" and operation == "image_inspect":
                result = services.assets.inspect_image(body.get("project", ""), body.get("path", ""))
            elif self.path == "/bridge/asset" and operation == "validate":
                result = services.assets.validate(body.get("project", ""), body.get("path", ""), expected_width=body.get("expected_width"), expected_height=body.get("expected_height"), require_alpha=body.get("require_alpha"))
            elif self.path == "/bridge/asset" and operation == "delete":
                result = services.assets.delete(body.get("project", ""), body.get("path", ""), expected_sha256=body.get("expected_sha256", ""))
            elif self.path == "/bridge/git" and operation == "status":
                result = services.git_status(body.get("project", ""))
            elif self.path == "/bridge/git" and operation == "diff":
                result = services.git.diff(body.get("project", ""))
            elif self.path == "/bridge/git" and operation == "branches":
                result = services.git.branches(body.get("project", ""))
            elif self.path == "/bridge/git" and operation == "log":
                result = services.git.log(body.get("project", ""), body.get("limit", 20))
            elif self.path == "/bridge/git" and operation == "worktrees":
                result = services.git.worktrees(body.get("project", ""))
            elif self.path == "/bridge/git" and operation == "stage":
                result = services.git.stage(body.get("project", ""), body.get("paths", []))
            elif self.path == "/bridge/git" and operation == "commit":
                result = services.git.commit(body.get("project", ""), body.get("message", ""))
            elif self.path == "/bridge/validate" and operation == "run":
                result = services.validate(body.get("project", ""), body.get("task", ""))
            elif self.path == "/bridge/admin" and operation == "status":
                result = services.admin_status()
            elif self.path == "/bridge/admin" and operation == "audit":
                result = services.admin_audit(body.get("limit", 50))
            elif self.path == "/bridge/admin" and operation == "backups":
                result = services.admin_backups(body.get("limit", 50))
            elif self.path == "/bridge/admin" and operation == "consent":
                result = services.admin_consent()
            else:
                raise ValueError("Unsupported facade operation.")
            services.audit_log.append("api_operation", str(body.get("project", "")), {"route": self.path, "operation": operation})
            self._json(200, result)
        except (ValueError, PermissionError, FileNotFoundError, FileExistsError) as exc:
            self._json(400 if not isinstance(exc, PermissionError) else 423, {"error": str(exc)})
            return
