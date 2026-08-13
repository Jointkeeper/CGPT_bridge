from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from cgpt_bridge.config import BridgeConfig
from cgpt_bridge.doctor import doctor_report


class BridgeConfigTests(unittest.TestCase):
    def test_init_creates_a_token_and_add_project_stores_the_resolved_root(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp) / "state"
            project_root = Path(temp) / "demo-project"
            project_root.mkdir()

            config = BridgeConfig.initialize(state / "config.json")
            config.add_project("demo", project_root)
            config.save()

            persisted = json.loads((state / "config.json").read_text(encoding="utf-8"))
            self.assertRegex(persisted["token"], r"^[A-Za-z0-9_-]{32,}$")
            self.assertEqual(str(project_root.resolve()), persisted["projects"]["demo"]["root"])
            self.assertEqual("demo", persisted["default_project"])

    def test_add_project_rejects_a_missing_root(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            config = BridgeConfig.initialize(Path(temp) / "config.json")

            with self.assertRaisesRegex(FileNotFoundError, "Project root"):
                config.add_project("missing", Path(temp) / "missing")

    def test_add_project_rejects_asset_directories_outside_the_registered_root(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "project"
            root.mkdir()
            config = BridgeConfig.initialize(Path(temp) / "config.json")

            with self.assertRaisesRegex(ValueError, "asset"):
                config.add_project("demo", root, asset_dirs=["../outside"])

    def test_doctor_reports_project_and_git_checks_without_exposing_the_token(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "project"
            root.mkdir()
            config = BridgeConfig.initialize(Path(temp) / "config.json")
            config.add_project("demo", root)

            report = doctor_report(config)

            self.assertIn("checks", report)
            self.assertTrue(any(check["name"] == "git" for check in report["checks"]))
            self.assertNotIn(config.token, json.dumps(report))


if __name__ == "__main__":
    unittest.main()
