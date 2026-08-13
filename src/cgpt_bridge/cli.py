from __future__ import annotations

import argparse
import json
from pathlib import Path

from cgpt_bridge.api import BridgeHttpServer
from cgpt_bridge.config import BridgeConfig
from cgpt_bridge.doctor import doctor_report
from cgpt_bridge.safety import Consent
from cgpt_bridge.schema import build_schema
from cgpt_bridge.services import BridgeServices
from cgpt_bridge.state import StatePaths


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="cgpt-bridge")
    parser.add_argument("--state-dir")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init")
    commands.add_parser("doctor")
    add = commands.add_parser("add-project")
    add.add_argument("id")
    add.add_argument("root")
    add.add_argument("--asset-dir", action="append", dest="asset_dirs")
    add.add_argument("--staging-dir", action="append", dest="staging_dirs")
    commands.add_parser("schema")
    schema = commands.choices["schema"]
    schema.add_argument("--server-url", default="http://127.0.0.1:8753")
    start = commands.add_parser("start")
    start.add_argument("--port", type=int, default=8753)
    toggle = commands.add_parser("writes")
    toggle.add_argument("value", choices=["on", "off"])
    args = parser.parse_args(argv)
    paths = StatePaths(root=Path(args.state_dir).resolve()) if args.state_dir else StatePaths.for_current_user()
    config = BridgeConfig.initialize(paths.config)
    consent = Consent(paths.root)
    if args.command == "init":
        config.save(); print(config.path); return
    if args.command == "doctor":
        print(json.dumps(doctor_report(config), ensure_ascii=False)); return
    if args.command == "add-project":
        config.add_project(
            args.id,
            Path(args.root),
            asset_dirs=args.asset_dirs,
            staging_dirs=[Path(path) for path in args.staging_dirs or []],
        ); config.save(); print(args.id); return
    if args.command == "schema":
        print(json.dumps(build_schema(args.server_url), indent=2)); return
    if args.command == "writes":
        method = consent.enable_writes if args.value == "on" else consent.disable_writes
        method(); print(f"writes {args.value}"); return
    server = BridgeHttpServer(("127.0.0.1", args.port), BridgeServices(config, consent), config.token)
    print(f"CGPT Bridge listening on http://127.0.0.1:{server.server_port}")
    server.serve_forever()
