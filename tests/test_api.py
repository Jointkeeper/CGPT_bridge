from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from cgpt_bridge.api import BridgeHttpServer
from cgpt_bridge.config import BridgeConfig
from cgpt_bridge.safety import Consent
from cgpt_bridge.schema import build_schema
from cgpt_bridge.services import BridgeServices


class ApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name) / "project"
        root.mkdir()
        (root / "readme.txt").write_text("hello", encoding="utf-8")
        (root / "assets").mkdir()
        (root / "assets" / "sample.png").write_bytes(b"not-inspected-here")
        config = BridgeConfig.initialize(Path(self.temp.name) / "config.json")
        config.add_project("demo", root)
        self.server = BridgeHttpServer(("127.0.0.1", 0), BridgeServices(config, Consent(Path(self.temp.name) / "state")), config.token)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.temp.cleanup()

    def test_health_is_public_and_facade_requires_token(self) -> None:
        base = f"http://127.0.0.1:{self.server.server_port}"
        with urllib.request.urlopen(base + "/health") as response:
            self.assertTrue(json.loads(response.read())["ok"])
        request = urllib.request.Request(base + "/bridge/read", data=b'{"operation":"read","project":"demo","path":"readme.txt"}', method="POST", headers={"Content-Type": "application/json"})
        with self.assertRaises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(request)
        self.assertEqual(401, error.exception.code)

    def test_schema_has_exactly_six_actions(self) -> None:
        schema = build_schema("https://example.test")
        operation_ids = {item["post"]["operationId"] for item in schema["paths"].values()}
        self.assertEqual({"bridgeRead", "bridgeEdit", "bridgeAsset", "bridgeValidate", "bridgeGit", "bridgeAdmin"}, operation_ids)
        self.assertEqual("1.0.0", schema["info"]["version"])
        self.assertIn("delete", schema["paths"]["/bridge/asset"]["post"]["requestBody"]["content"]["application/json"]["schema"]["properties"]["operation"]["enum"])
        self.assertIn("application/octet-stream", schema["paths"]["/bridge/asset"]["post"]["requestBody"]["content"]["application/json"]["schema"]["properties"]["mime_type"]["enum"])
        consequential = {
            item["post"]["operationId"]
            for item in schema["paths"].values()
            if item["post"].get("x-openai-isConsequential")
        }
        self.assertEqual({"bridgeEdit", "bridgeAsset", "bridgeGit"}, consequential)

    def test_every_declared_facade_has_an_honest_minimum_response(self) -> None:
        base = f"http://127.0.0.1:{self.server.server_port}"
        token = self.server.token
        calls = {
            "/bridge/asset": {"operation": "metadata", "project": "demo", "path": "assets/sample.png"},
            "/bridge/admin": {"operation": "status"},
        }
        for route, body in calls.items():
            request = urllib.request.Request(
                base + route,
                data=json.dumps(body).encode("utf-8"),
                method="POST",
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
            )
            with urllib.request.urlopen(request) as response:
                payload = json.loads(response.read())
            self.assertNotIn("Unsupported facade operation", json.dumps(payload))

    def test_read_and_edit_facades_expose_only_implemented_text_operations(self) -> None:
        schema = build_schema("https://example.test")
        read = schema["paths"]["/bridge/read"]["post"]["requestBody"]["content"]["application/json"]["schema"]["properties"]["operation"]["enum"]
        edit = schema["paths"]["/bridge/edit"]["post"]["requestBody"]["content"]["application/json"]["schema"]["properties"]["operation"]["enum"]

        self.assertEqual({"projects", "tree", "read", "search", "metadata"}, set(read))
        self.assertEqual({"create", "write", "replace", "patch", "delete"}, set(edit))

    def test_asset_facade_exposes_the_stable_binary_asset_operations(self) -> None:
        schema = build_schema("https://example.test")
        asset = schema["paths"]["/bridge/asset"]["post"]["requestBody"]["content"]["application/json"]["schema"]["properties"]["operation"]["enum"]

        self.assertEqual({"create_binary", "write_binary", "import", "metadata", "image_inspect", "validate", "delete"}, set(asset))

    def test_git_facade_exposes_only_conservative_fixed_argument_operations(self) -> None:
        schema = build_schema("https://example.test")
        git = schema["paths"]["/bridge/git"]["post"]["requestBody"]["content"]["application/json"]["schema"]["properties"]["operation"]["enum"]

        self.assertEqual({"status", "diff", "branches", "log", "worktrees", "stage", "commit"}, set(git))


if __name__ == "__main__":
    unittest.main()
