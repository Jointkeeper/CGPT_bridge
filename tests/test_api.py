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
        # bridgeValidate became consequential once it grew execution operations
        # (python_run, run_command, ...) that run arbitrary project code, not just
        # named validation tasks.
        self.assertEqual({"bridgeEdit", "bridgeAsset", "bridgeGit", "bridgeValidate"}, consequential)

    def test_facade_field_pool_has_no_type_or_enum_conflicts_across_facades(self) -> None:
        # Regression guard: a single field name reused with a different type or a
        # different meaning across operations has twice caused a real production bug
        # in the sibling aetas_dev_bridge project (a shadowed "source"/"operation"
        # field silently emptied at request time). Every facade shares one field
        # pool by design (see schema.py's _FIELDS), so this asserts each field name
        # maps to exactly one JSON Schema fragment everywhere it appears.
        schema = build_schema("https://example.test")
        seen: dict[str, Any] = {}
        for path, item in schema["paths"].items():
            properties = item["post"]["requestBody"]["content"]["application/json"]["schema"]["properties"]
            for field_name, definition in properties.items():
                if field_name == "operation":
                    continue
                if field_name in seen:
                    self.assertEqual(seen[field_name], definition, f"Field '{field_name}' has conflicting definitions (last seen on {path}).")
                else:
                    seen[field_name] = definition

    def test_no_operation_enum_defines_a_field_reserved_for_facade_routing(self) -> None:
        # The dispatcher in api.py reads body["operation"] to route every request;
        # a sub-operation field literally named "operation" or "action" would
        # collide with that routing key. This exact mistake broke production twice
        # in aetas_dev_bridge (processProjectPngAsset, inspectLocalDatabase).
        schema = build_schema("https://example.test")
        for path, item in schema["paths"].items():
            properties = item["post"]["requestBody"]["content"]["application/json"]["schema"]["properties"]
            self.assertNotIn("action", properties, f"{path} defines a reserved 'action' field.")
            self.assertEqual(item["post"]["requestBody"]["content"]["application/json"]["schema"]["required"], ["operation"])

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

        self.assertEqual(
            {"projects", "tree", "read", "search", "metadata", "read_many", "batch_metadata", "find_duplicate_blocks", "find_python_references", "find_related_tests"},
            set(read),
        )
        self.assertEqual(
            {"create", "write", "replace", "patch", "delete", "apply_patch", "trash_tree", "split_file", "project_replace", "transaction", "preview_transaction"},
            set(edit),
        )

    def test_asset_facade_exposes_the_stable_binary_asset_operations(self) -> None:
        schema = build_schema("https://example.test")
        asset = schema["paths"]["/bridge/asset"]["post"]["requestBody"]["content"]["application/json"]["schema"]["properties"]["operation"]["enum"]

        self.assertEqual({"create_binary", "write_binary", "import", "metadata", "image_inspect", "validate", "delete"}, set(asset))

    def test_git_facade_exposes_only_fixed_argument_operations(self) -> None:
        # Every git operation takes a fixed set of named, typed arguments (no
        # free-form command string) even though the operation surface has grown
        # to full parity with aetas_dev_bridge's git primitives.
        schema = build_schema("https://example.test")
        git = schema["paths"]["/bridge/git"]["post"]["requestBody"]["content"]["application/json"]["schema"]["properties"]["operation"]["enum"]

        self.assertEqual(
            {
                "status", "diff", "branches", "log", "worktrees", "stage", "commit",
                "unstage", "create_branch", "switch_branch", "delete_branch", "delete_merged_branches",
                "merge_branch", "abort_merge", "fast_forward_branch", "list_conflicts",
                "checkout_ours", "checkout_theirs", "resolve_delete_modify",
                "stash_list", "stash_push", "stash_show", "stash_drop", "stash_apply", "stash_pop", "stash_branch",
                "cherry_pick", "cherry_pick_abort", "cherry_pick_continue",
                "identity", "set_identity",
                "restore_path", "read_at_ref", "show_commit", "changed_files", "diff_refs",
                "merge_base", "is_ancestor", "ahead_behind",
                "worktree_add", "worktree_remove", "worktree_prune",
            },
            set(git),
        )


if __name__ == "__main__":
    unittest.main()
