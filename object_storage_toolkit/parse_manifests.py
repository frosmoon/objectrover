"""Extract asset and dependency names from Unity text manifest files."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path


def parse_manifest(path: Path) -> dict:
    text = path.read_text(encoding="utf-8", errors="replace")
    assets = re.findall(r"^\s+- (Assets/.+)$", text, re.MULTILINE)
    dependencies_text = text.split("Dependencies:", 1)[-1] if "Dependencies:" in text else ""
    dependencies = re.findall(r"^\s+- (.+)$", dependencies_text, re.MULTILINE)
    return {"manifest": path.name, "assets": assets, "dependencies": dependencies}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifests", nargs="*", help="manifest files (default: ./*.manifest)")
    parser.add_argument("--out", type=Path, default=Path("manifest_inventory.json"))
    args = parser.parse_args(argv)
    paths = (
        [Path(name) for name in args.manifests]
        if args.manifests
        else sorted(Path.cwd().glob("*.manifest"))
    )
    results = [parse_manifest(path) for path in paths]
    args.out.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    for item in results:
        print(
            f"\n{item['manifest']}\n  Assets: {len(item['assets'])}\n"
            f"  Dependencies: {len(item['dependencies'])}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
