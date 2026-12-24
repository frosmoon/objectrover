"""Inspect local Unity bundles with the optional UnityPy package."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def inspect_bundle(path: Path) -> list[dict]:
    try:
        import UnityPy
    except ImportError as exc:
        raise RuntimeError(
            "UnityPy is required for bundle inspection; install the 'bundles' extra"
        ) from exc
    env = UnityPy.load(str(path))
    inventory = []
    for obj in env.objects:
        try:
            data = obj.read()
            inventory.append(
                {"path_id": obj.path_id, "type": obj.type.name, "name": getattr(data, "m_Name", "")}
            )
        except Exception as exc:
            print(f"ERROR: {obj.path_id}: {exc}")
    return inventory


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "bundles", nargs="*", help="local bundles (default: presents, intrinsicshop)"
    )
    args = parser.parse_args(argv)
    for filename in args.bundles or ("presents", "intrinsicshop"):
        path = Path(filename)
        if not path.exists():
            continue
        try:
            inventory = inspect_bundle(path)
        except RuntimeError as exc:
            print(f"inspect-bundles: {exc}", file=sys.stderr)
            return 1
        print(f"\n{'=' * 65}\nBUNDLE: {filename}\nSIZE:   {path.stat().st_size:,} bytes")
        print(f"SHA256: {sha256_file(path)}\nOBJECTS: {len(inventory)}\n{'=' * 65}")
        for item in inventory:
            print(f"{item['type']:25} {item['path_id']:12} {item['name']}")
        Path(f"{filename}_inventory.json").write_text(
            json.dumps(inventory, indent=2) + "\n", encoding="utf-8"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
