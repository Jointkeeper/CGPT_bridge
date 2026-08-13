from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from cgpt_bridge.hygiene import prohibited_paths


class HygieneTests(unittest.TestCase):
    def test_prohibited_paths_detects_runtime_configuration_and_screenshots(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            paths = ["README.md", "config.json", "state/audit.jsonl", ".qa/capture.png", "OPENAPI_READY.json"]

            found = prohibited_paths(root, paths)

            self.assertEqual({"config.json", "state/audit.jsonl", ".qa/capture.png", "OPENAPI_READY.json"}, set(found))


if __name__ == "__main__":
    unittest.main()
