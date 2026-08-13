from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from cgpt_bridge.config import BridgeConfig
from cgpt_bridge.safety import Consent
from cgpt_bridge.services import BridgeServices


class AdminTests(unittest.TestCase):
    def test_admin_reports_bounded_audit_without_token_or_file_content(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "project"
            root.mkdir()
            config = BridgeConfig.initialize(Path(temp) / "config.json")
            config.add_project("demo", root)
            services = BridgeServices(config, Consent(Path(temp) / "state"))
            services.audit_log.append("test_event", "demo", {"path": "readme.txt"})

            audit = services.admin_audit(limit=1)
            status = services.admin_status()

            self.assertEqual(1, len(audit["events"]))
            self.assertNotIn(config.token, json.dumps(audit))
            self.assertFalse(status["writes_enabled"])
            self.assertFalse(status["ui_control_enabled"])
