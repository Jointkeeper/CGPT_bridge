from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from cgpt_bridge.cli import main


class CliTests(unittest.TestCase):
    def test_doctor_emits_a_json_report_for_an_initialized_state_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            output = io.StringIO()
            with redirect_stdout(output):
                main(["--state-dir", temp, "init"])
                main(["--state-dir", temp, "doctor"])

            lines = [line for line in output.getvalue().splitlines() if line]
            report = json.loads(lines[-1])
            self.assertIn("checks", report)

    def test_add_project_accepts_explicit_asset_and_staging_directories(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "project"
            staging = Path(temp) / "staging"
            root.mkdir()
            staging.mkdir()
            main(["--state-dir", temp, "init"])
            main([
                "--state-dir", temp,
                "add-project", "demo", str(root),
                "--asset-dir", "game/assets",
                "--staging-dir", str(staging),
            ])

            config = json.loads((Path(temp) / "config.json").read_text(encoding="utf-8"))
            self.assertEqual(["game/assets"], config["projects"]["demo"]["asset_dirs"])
            self.assertEqual([str(staging.resolve())], config["projects"]["demo"]["staging_dirs"])


if __name__ == "__main__":
    unittest.main()
