from __future__ import annotations

import base64
import tempfile
import unittest
from pathlib import Path

from cgpt_bridge.assets import AssetService
from cgpt_bridge.config import BridgeConfig
from cgpt_bridge.safety import Consent


ONE_PIXEL_PNG_BASE64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScLynAAAAABJRU5ErkJggg=="


class AssetServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "project"
        self.root.mkdir()
        self.staging = Path(self.temp.name) / "staging"
        self.staging.mkdir()
        config = BridgeConfig.initialize(Path(self.temp.name) / "config.json")
        config.add_project("demo", self.root, asset_dirs=["assets"], staging_dirs=[self.staging])
        consent = Consent(Path(self.temp.name) / "state")
        consent.enable_writes()
        self.assets = AssetService(config, consent)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_create_and_inspect_png_only_inside_the_configured_asset_directory(self) -> None:
        created = self.assets.create_binary("demo", "assets/icon.png", ONE_PIXEL_PNG_BASE64, "image/png")
        inspected = self.assets.inspect_image("demo", "assets/icon.png")

        self.assertEqual("image/png", created["mime_type"])
        self.assertEqual(1, inspected["width"])
        self.assertEqual(1, inspected["height"])
        with self.assertRaisesRegex(ValueError, "asset directory"):
            self.assets.create_binary("demo", "outside/icon.png", ONE_PIXEL_PNG_BASE64, "image/png")

    def test_overwriting_binary_requires_sha_and_staged_import_uses_only_a_staging_basename(self) -> None:
        first = self.assets.create_binary("demo", "assets/icon.png", ONE_PIXEL_PNG_BASE64, "image/png")
        with self.assertRaisesRegex(ValueError, "expected_sha256"):
            self.assets.write_binary("demo", "assets/icon.png", ONE_PIXEL_PNG_BASE64, "image/png", expected_sha256="stale")

        source = self.staging / "source.png"
        source.write_bytes(base64.b64decode(ONE_PIXEL_PNG_BASE64))
        imported = self.assets.import_staged("demo", "source.png", "assets/imported.png")

        self.assertEqual(first["sha256"], imported["sha256"])
        with self.assertRaisesRegex(ValueError, "basename"):
            self.assets.import_staged("demo", "../source.png", "assets/nope.png")

    def test_generic_binary_can_be_created_and_deleted_with_sha_protection(self) -> None:
        payload = base64.b64encode(b"CGPT Bridge binary probe\x00").decode("ascii")
        created = self.assets.create_binary("demo", "assets/probe.bin", payload, "application/octet-stream")

        self.assertEqual("application/octet-stream", created["mime_type"])
        self.assertNotIn("width", created)
        self.assertEqual(".bin", self.assets.metadata("demo", "assets/probe.bin")["extension"])
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.assets.delete("demo", "assets/probe.bin", expected_sha256="stale")

        deleted = self.assets.delete("demo", "assets/probe.bin", expected_sha256=created["sha256"])
        self.assertFalse((self.root / "assets" / "probe.bin").exists())
        self.assertTrue(deleted["trash_path"].endswith("assets/probe.bin"))


if __name__ == "__main__":
    unittest.main()
