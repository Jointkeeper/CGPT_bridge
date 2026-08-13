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


if __name__ == "__main__":
    unittest.main()
