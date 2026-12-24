#!/usr/bin/env python3
"""
Authorized S3-compatible public bucket mirror.

- Paginates ListBucketResult using NextMarker (or the last Key as fallback).
- Writes a complete inventory before downloading.
- Downloads concurrently with retries and atomic .part files.
- Verifies downloaded byte count against the listing's Size.
- Records SHA-256 locally; ETag is recorded as metadata, not assumed to be MD5.

Example:
  python3 cdn_mirror.py \
    --list-url 'https://YOUR-LISTING-HOST/' \
    --cdn-base 'https://YOUR-ASSET-HOST/' \
    --out ./case-mirror \
    --workers 12
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import random
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path, PurePosixPath

USER_AGENT = "authorized-cdn-mirror/1.0"
MAX_KEYS = 1000


def request_bytes(url: str, timeout: int, retries: int = 4) -> bytes:
    last_error = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity"}
            )
            with urllib.request.urlopen(req, timeout=timeout) as response:
                if response.status != 200:
                    raise RuntimeError(f"HTTP {response.status} for {url}")
                return response.read()
        except Exception as exc:
            last_error = exc
            if attempt + 1 < retries:
                time.sleep(min(2**attempt, 15) + random.random())
    raise RuntimeError(f"request failed after {retries} attempts: {url}: {last_error}")


def local_path_for(root: Path, key: str) -> Path:
    # Treat object keys as POSIX paths and reject traversal/absolute paths.
    p = PurePosixPath(key)
    if p.is_absolute() or any(part in ("", ".", "..") for part in p.parts):
        raise ValueError(f"unsafe object key: {key!r}")
    target = root.joinpath(*p.parts)
    resolved_root = root.resolve()
    resolved_target = target.resolve()
    if resolved_root != resolved_target and resolved_root not in resolved_target.parents:
        raise ValueError(f"object key escapes output directory: {key!r}")
    return target


def list_page(
    list_url: str, marker: str | None, timeout: int
) -> tuple[list[dict], bool, str | None]:
    params = {"max-keys": str(MAX_KEYS)}
    if marker:
        params["marker"] = marker
    separator = "&" if "?" in list_url else "?"
    url = list_url + separator + urllib.parse.urlencode(params)
    raw = request_bytes(url, timeout)
    root = ET.fromstring(raw)

    def child_text(parent, name):
        node = parent.find(f"{{*}}{name}")
        return node.text if node is not None and node.text is not None else ""

    objects = []
    for node in root.findall(".//{*}Contents"):
        key = child_text(node, "Key")
        if not key:
            continue
        size_text = child_text(node, "Size")
        objects.append(
            {
                "key": key,
                "size": int(size_text) if size_text else None,
                "etag": child_text(node, "ETag").strip('"'),
                "last_modified": child_text(node, "LastModified"),
            }
        )

    truncated = child_text(root, "IsTruncated").lower() == "true"
    next_marker = child_text(root, "NextMarker") or None
    if truncated and not next_marker and objects:
        next_marker = objects[-1]["key"]
    return objects, truncated, next_marker


def build_inventory(list_url: str, out: Path, timeout: int) -> list[dict]:
    inventory_path = out / "inventory.jsonl"
    all_objects: list[dict] = []
    marker = None
    seen_markers = set()
    page_number = 0

    with inventory_path.open("w", encoding="utf-8") as f:
        while True:
            page, truncated, next_marker = list_page(list_url, marker, timeout)
            page_number += 1
            if not page and truncated:
                raise RuntimeError("listing says truncated but returned no objects")
            for obj in page:
                f.write(json.dumps(obj, ensure_ascii=False) + "\n")
                all_objects.append(obj)
            f.flush()
            print(f"[inventory] page {page_number}: {len(page)} objects; total {len(all_objects)}")

            if not truncated:
                break
            if not next_marker or next_marker in seen_markers:
                raise RuntimeError("pagination stalled: missing or repeated NextMarker")
            seen_markers.add(next_marker)
            marker = next_marker

    print(f"[inventory] complete: {len(all_objects)} objects -> {inventory_path}")
    return all_objects


def download_one(obj: dict, cdn_base: str, out: Path, timeout: int, retries: int) -> dict:
    key = obj["key"]
    try:
        target = local_path_for(out / "downloads", key)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() and obj.get("size") is not None and target.stat().st_size == obj["size"]:
            # Existing files are re-hashed so the manifest is self-contained.
            h = hashlib.sha256()
            with target.open("rb") as f:
                for chunk in iter(lambda: f.read(1024 * 1024), b""):
                    h.update(chunk)
            return {
                **obj,
                "status": "already_present",
                "downloaded_size": target.stat().st_size,
                "sha256": h.hexdigest(),
            }

        encoded_key = urllib.parse.quote(key, safe="/")
        url = urllib.parse.urljoin(cdn_base.rstrip("/") + "/", encoded_key)
        part = target.with_name(target.name + ".part")
        last_error = None

        for attempt in range(retries):
            try:
                req = urllib.request.Request(
                    url, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity"}
                )
                h = hashlib.sha256()
                count = 0
                with (
                    urllib.request.urlopen(req, timeout=timeout) as response,
                    part.open("wb") as dst,
                ):
                    if response.status != 200:
                        raise RuntimeError(f"HTTP {response.status}")
                    while True:
                        chunk = response.read(1024 * 1024)
                        if not chunk:
                            break
                        dst.write(chunk)
                        h.update(chunk)
                        count += len(chunk)
                expected = obj.get("size")
                if expected is not None and count != expected:
                    raise RuntimeError(f"size mismatch: expected {expected}, received {count}")
                os.replace(part, target)
                return {
                    **obj,
                    "status": "downloaded",
                    "downloaded_size": count,
                    "sha256": h.hexdigest(),
                }
            except Exception as exc:
                last_error = exc
                try:
                    part.unlink(missing_ok=True)
                except OSError:
                    pass
                if attempt + 1 < retries:
                    time.sleep(min(2**attempt, 15) + random.random())

        return {**obj, "status": "failed", "error": str(last_error)}
    except Exception as exc:
        return {**obj, "status": "failed", "error": str(exc)}


def main():
    ap = argparse.ArgumentParser(description="Mirror an authorized S3-compatible public bucket")
    ap.add_argument(
        "--list-url", required=True, help="URL returning the S3-compatible bucket XML listing"
    )
    ap.add_argument("--cdn-base", required=True, help="Base URL from which object keys are served")
    ap.add_argument("--out", type=Path, default=Path("bucket-mirror"))
    ap.add_argument("--workers", type=int, default=12)
    ap.add_argument("--timeout", type=int, default=60)
    ap.add_argument("--retries", type=int, default=4)
    args = ap.parse_args()

    urls = [urllib.parse.urlsplit(value) for value in (args.list_url, args.cdn_base)]
    if any(
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
        for parsed in urls
    ):
        ap.error("Use HTTPS URLs for both listing and asset base")
    if not 1 <= args.workers <= 64:
        ap.error("--workers must be between 1 and 64")

    args.out.mkdir(parents=True, exist_ok=True)
    objects = build_inventory(args.list_url, args.out, args.timeout)

    manifest_path = args.out / "manifest.jsonl"
    failed_path = args.out / "failed.txt"
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = [
            pool.submit(download_one, obj, args.cdn_base, args.out, args.timeout, args.retries)
            for obj in objects
        ]
        for i, future in enumerate(concurrent.futures.as_completed(futures), 1):
            result = future.result()
            results.append(result)
            if i % 100 == 0 or i == len(futures):
                ok = sum(r["status"] != "failed" for r in results)
                print(
                    f"[download] {i}/{len(futures)} processed; {ok} okay; "
                    f"{len(results) - ok} failed"
                )

    # Preserve inventory order in the manifest.
    by_key = {r["key"]: r for r in results}
    with manifest_path.open("w", encoding="utf-8") as f:
        for obj in objects:
            f.write(json.dumps(by_key[obj["key"]], ensure_ascii=False) + "\n")

    failures = [r for r in results if r["status"] == "failed"]
    with failed_path.open("w", encoding="utf-8") as f:
        for r in failures:
            f.write(f"{r['key']}\t{r.get('error', 'unknown error')}\n")

    total_bytes = sum(r.get("downloaded_size", 0) for r in results if r["status"] != "failed")
    print("\n=== SUMMARY ===")
    print(f"Inventory objects : {len(objects)}")
    print(f"Successful        : {len(results) - len(failures)}")
    print(f"Failed            : {len(failures)}")
    print(f"Downloaded bytes  : {total_bytes:,}")
    print(f"Manifest          : {manifest_path}")
    print(f"Failures          : {failed_path}")
    if failures:
        sys.exit(2)


if __name__ == "__main__":
    main()
