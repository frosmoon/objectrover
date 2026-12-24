#!/usr/bin/env python3
"""
Sequential, inventory-only listing for the public Bunny/S3-style bucket.

- Makes listing GET requests only.
- Does NOT download object contents.
- Writes one JSON object per line.
- Commits progress page-by-page and can resume safely.
- Default is a fresh run in a NEW output file, preserving older snapshots.

Example:
  python3 bucket_inventory.py \
    --list-url 'https://storage.example.invalid/' \
    --out ./case/inventory-full.jsonl

Resume an interrupted run:
  python3 bucket_inventory.py \
    --list-url 'https://storage.example.invalid/' \
    --out ./case/inventory-full.jsonl \
    --resume

Start that output file again from page 1:
  python3 bucket_inventory.py \
    --list-url 'https://storage.example.invalid/' \
    --out ./case/inventory-full.jsonl \
    --restart
"""

from __future__ import annotations

import argparse
import json
import os
import random
import ssl
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

USER_AGENT = "authorized-bucket-inventory/1.0"
MAX_KEYS = 1000


def fetch_page(
    list_url: str, marker: str | None, timeout: int, insecure: bool = False
) -> tuple[list[dict], bool, str | None]:
    params = {"max-keys": str(MAX_KEYS)}
    if marker:
        params["marker"] = marker
    separator = "&" if "?" in list_url else "?"
    url = list_url + separator + urllib.parse.urlencode(params)

    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/xml,text/xml,*/*",
            "Accept-Encoding": "identity",
        },
    )

    # Certificate verification remains enabled unless --insecure is explicit.
    ssl_context = ssl._create_unverified_context() if insecure else ssl.create_default_context()

    last_error = None
    for attempt in range(4):
        try:
            with urllib.request.urlopen(
                request,
                timeout=timeout,
                context=ssl_context,
            ) as response:
                if response.status != 200:
                    raise RuntimeError(f"HTTP {response.status}")
                raw = response.read()
            break
        except Exception as exc:
            last_error = exc
            if attempt == 3:
                raise RuntimeError(f"Listing request failed: {last_error}") from exc
            time.sleep(min(2**attempt, 15) + random.random())

    root = ET.fromstring(raw)

    def value(parent, name):
        node = parent.find(f"{{*}}{name}")
        return node.text if node is not None and node.text is not None else ""

    objects = []
    for node in root.findall(".//{*}Contents"):
        key = value(node, "Key")
        if not key:
            continue
        size_text = value(node, "Size")
        objects.append(
            {
                "key": key,
                "size": int(size_text) if size_text else None,
                "etag": value(node, "ETag").strip('"'),
                "last_modified": value(node, "LastModified"),
            }
        )

    truncated = value(root, "IsTruncated").lower() == "true"
    next_marker = value(root, "NextMarker") or None
    if truncated and not next_marker and objects:
        next_marker = objects[-1]["key"]

    return objects, truncated, next_marker


def atomic_state_write(path: Path, state: dict) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(temporary, path)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Sequential inventory-only bucket listing; never downloads objects."
    )
    parser.add_argument(
        "--list-url", required=True, help="Bucket XML listing URL, not the game config URL"
    )
    parser.add_argument("--out", type=Path, default=Path("case/inventory-full.jsonl"))
    parser.add_argument("--timeout", type=int, default=60)
    parser.add_argument(
        "--delay", type=float, default=0.5, help="Seconds between listing pages (default: 0.5)"
    )
    parser.add_argument(
        "--insecure",
        action="store_true",
        help="Disable TLS certificate and hostname verification (unsafe; use only when necessary)",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--resume", action="store_true", help="Resume from the last committed page")
    mode.add_argument(
        "--restart", action="store_true", help="Start from page 1, replacing this output file"
    )
    args = parser.parse_args()
    # It should accept http too
    listing_url = urllib.parse.urlsplit(args.list_url)
    if (
        listing_url.scheme not in ("https", "http")
        or not listing_url.hostname
        or listing_url.username is not None
        or listing_url.password is not None
        or listing_url.fragment
    ):
        parser.error("--list-url must be an HTTP(S) URL without user information or a fragment")
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    if args.delay < 0:
        parser.error("--delay cannot be negative")

    output = args.out.expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    state_path = Path(str(output) + ".state.json")

    if args.resume:
        if not output.exists() or not state_path.exists():
            parser.error("--resume requires both the JSONL output and its .state.json file")
        state = json.loads(state_path.read_text(encoding="utf-8"))
        if state.get("list_url") != args.list_url:
            parser.error("The listing URL differs from the saved run; use --restart for a new run")
        offset = int(state["byte_offset"])
        marker = state.get("marker")
        page_number = int(state.get("page_number", 0))
        total_objects = int(state.get("total_objects", 0))
        total_bytes = int(state.get("total_bytes", 0))
        # Discard any uncommitted tail left by an interrupted page write.
        with output.open("r+b") as f:
            f.truncate(offset)
    else:
        if output.exists() and not args.restart:
            parser.error(
                f"{output} already exists. Use --resume to continue or --restart to replace it."
            )
        output.write_bytes(b"")
        offset = 0
        marker = None
        page_number = 0
        total_objects = 0
        total_bytes = 0
        state = {
            "list_url": args.list_url,
            "byte_offset": 0,
            "marker": None,
            "page_number": 0,
            "total_objects": 0,
            "total_bytes": 0,
        }
        atomic_state_write(state_path, state)

    print(f"Listing endpoint : {args.list_url}")
    print(f"Inventory file   : {output}")
    print(f"Mode             : {'resume' if args.resume else 'fresh start'}")
    print("Downloads        : DISABLED")
    print(f"Page delay       : {args.delay}s")
    tls_status = "DISABLED (--insecure)" if args.insecure else "enabled"
    print(f"TLS verification : {tls_status}")
    print("")

    try:
        with output.open("ab") as f:
            while True:
                page, truncated, next_marker = fetch_page(
                    args.list_url, marker, args.timeout, args.insecure
                )
                if not page and truncated:
                    raise RuntimeError("Server reports more pages but returned an empty page")

                # Write the whole page, then fsync it, then commit the state.
                for obj in page:
                    line = json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n"
                    f.write(line.encode("utf-8"))
                f.flush()
                os.fsync(f.fileno())

                page_number += 1
                total_objects += len(page)
                total_bytes += sum(obj.get("size") or 0 for obj in page)
                offset = f.tell()

                marker = next_marker if truncated else None
                state = {
                    "list_url": args.list_url,
                    "byte_offset": offset,
                    "marker": marker,
                    "page_number": page_number,
                    "total_objects": total_objects,
                    "total_bytes": total_bytes,
                    "complete": not truncated,
                }
                atomic_state_write(state_path, state)

                print(
                    f"Page {page_number:,}: {len(page):,} objects | "
                    f"{total_objects:,} total | {total_bytes / (1024**3):,.3f} GiB listed"
                )

                if not truncated:
                    break
                if not marker:
                    raise RuntimeError("Pagination stopped: truncated response had no next marker")
                if args.delay:
                    time.sleep(args.delay)

    except KeyboardInterrupt:
        print(
            "\nInterrupted. The last completed page is saved; resume with --resume.",
            file=sys.stderr,
        )
        return 130
    except Exception as exc:
        print(f"\nERROR: {exc}", file=sys.stderr)
        print(
            "Completed pages are saved; resume with --resume after checking the error.",
            file=sys.stderr,
        )
        return 1

    print("\n=== INVENTORY COMPLETE ===")
    print(f"Objects       : {total_objects:,}")
    print(f"Listed bytes  : {total_bytes:,}")
    print(f"Listed GiB    : {total_bytes / (1024**3):,.3f}")
    print(f"JSONL         : {output}")
    print(f"State         : {state_path}")
    print("Object content downloaded: 0")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
