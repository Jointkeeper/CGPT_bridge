from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cgpt_bridge.hygiene import prohibited_paths  # noqa: E402


def main() -> int:
    result = subprocess.run(["git", "ls-files"], cwd=ROOT, text=True, encoding="utf-8", capture_output=True, check=False)
    if result.returncode != 0:
        print("ERROR: unable to list tracked files", file=sys.stderr)
        return 2
    found = prohibited_paths(ROOT, [line for line in result.stdout.splitlines() if line])
    if found:
        print("Prohibited release artifacts are tracked:", file=sys.stderr)
        print("\n".join(found), file=sys.stderr)
        return 1
    print("Release hygiene check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
