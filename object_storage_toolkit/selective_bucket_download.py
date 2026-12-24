#!/usr/bin/env python3
"""
Selective, resumable downloader for an S3-compatible public bucket.
Successor of cdn_mirror.py: same listing and inventory format, plus selection,
resume, verification, and an API that bucket_fs.py ("get") calls directly.

Inventory source (exactly one):
  --list-url URL           paginate the bucket XML listing live (writes inventory)
  --inventory FILE.jsonl   inventory from cdn_mirror / --list-url
  --index FILE.sqlite3     index from build_index.py

Selection:
  --all                    every object (must be explicit)
  --path KEY               exact file, or directory with slash boundary; repeatable
  --include / --exclude    glob filters on keys; repeatable

Guarantees:
  - Data goes to <name>.part, is resumed with HTTP Range after interruptions,
    checked for exact size, MD5-checked when the ETag is a plain MD5, fsynced,
    then atomically renamed into place. Nothing half-written appears under its real name.
  - An object is "downloaded" only after those checks pass.
  - 404/403 fail fast. 429, 5xx, timeouts, and dropped connections are retried.
  - Every run appends one record per object to results.jsonl (sha256 always stored).
  - Re-running skips objects that still verify and retries the rest.
  - --verify re-checks selected local files without touching the network.
  - Honest limit: if the ETag is not a plain MD5 (multipart uploads, some CDNs),
    there is no remote checksum to compare with. Those files are marked
    integrity=size+sha256: size is verified and the sha256 is recorded.

Default is a dry run; pass --download to transfer.
Exit codes: 0 ok, 1 usage/config error, 2 some objects failed or verify found problems,
            130 interrupted (rerun the same command to resume).
"""

from __future__ import annotations

import argparse
import concurrent.futures
import fnmatch
import hashlib
import http.client
import json
import os
import random
import re
import sqlite3
import ssl
import sys
import threading
import urllib.parse
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

DEFAULT_BASE_URL = "https://storage.example.invalid/"
USER_AGENT = "bucket-selective-downloader/2.0"
CHUNK = 1024 * 1024
MAX_KEYS = 1000
RETRYABLE_HTTP = {408, 425, 429, 500, 502, 503, 504}
MD5_RE = re.compile(r"[0-9a-f]{32}")


class Obj(NamedTuple):
    key: str
    size: int | None
    etag: str = ""
    last_modified: str = ""


class Permanent(Exception):
    """A failure that retrying cannot fix (404/403, unsafe key)."""


class Stopped(BaseException):
    """Interrupt signal for workers. BaseException so generic handlers don't swallow it."""


@dataclass
class Config:
    base_url: str
    root: Path
    timeout: float
    retries: int
    delay: float
    stop: threading.Event
    insecure: bool = False


def make_config(
    base_url: str,
    root,
    *,
    timeout: float = 45.0,
    retries: int = 4,
    delay: float = 0.0,
    allow_http: bool = False,
    insecure: bool = False,
    stop: threading.Event | None = None,
) -> Config:
    base = base_url.rstrip("/") + "/"
    parsed = urllib.parse.urlsplit(base)
    if (
        not (parsed.scheme == "https" or (allow_http and parsed.scheme == "http"))
        or not parsed.hostname
    ):
        raise ValueError("base URL must be https:// (use allow_http for plain http)")
    if parsed.username is not None or parsed.password is not None or parsed.fragment:
        raise ValueError("base URL must not contain user information or a fragment")
    if retries < 0 or timeout <= 0 or delay < 0:
        raise ValueError("retries and delay must be >= 0 and timeout must be > 0")
    return Config(
        base,
        Path(root),
        float(timeout),
        int(retries),
        float(delay),
        stop or threading.Event(),
        insecure,
    )


def _log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def _die(msg: str, code: int = 1):
    print(f"ERROR: {msg}", file=sys.stderr)
    raise SystemExit(code)


def human(n: float) -> str:
    n = float(n or 0)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PiB"


# ---------- HTTP with retries ----------


def http_open(url: str, timeout: float, headers: dict | None = None, *, insecure: bool = False):
    h = {"User-Agent": USER_AGENT, "Accept-Encoding": "identity"}
    if headers:
        h.update(headers)
    context = ssl._create_unverified_context() if insecure else ssl.create_default_context()
    return urlopen(Request(url, headers=h), timeout=timeout, context=context)


def _backoff(attempt: int, delay: float) -> float:
    return delay + min(2**attempt, 30) + random.random() * 0.5


def with_retries(
    fn: Callable[[], object], what: str, retries: int, delay: float, stop: threading.Event
):
    last: BaseException | None = None
    for attempt in range(retries + 1):
        if stop.is_set():
            raise Stopped()
        try:
            return fn()
        except Permanent:
            raise
        except ssl.SSLCertVerificationError as e:
            raise Permanent(f"TLS certificate verification failed: {e}") from e
        except HTTPError as e:
            if e.code not in RETRYABLE_HTTP:
                raise Permanent(f"HTTP {e.code}") from e
            last = e
        except URLError as e:
            if isinstance(e.reason, ssl.SSLCertVerificationError):
                raise Permanent(f"TLS certificate verification failed: {e.reason}") from e
            last = e
        except (OSError, http.client.HTTPException, ET.ParseError, RuntimeError, ValueError) as e:
            last = e
        if attempt < retries:
            wait = _backoff(attempt, delay)
            _log(f"[retry {attempt + 1}/{retries}] {what}: {last} (waiting {wait:.1f}s)")
            stop.wait(wait)
    raise RuntimeError(f"{what}: gave up after {retries + 1} attempts: {last}")


# ---------- listing (successor of cdn_mirror) ----------


def list_page(
    list_url: str,
    marker: str | None,
    timeout: float,
    retries: int,
    delay: float,
    stop: threading.Event,
    insecure: bool = False,
):
    params = {"max-keys": str(MAX_KEYS)}
    if marker:
        params["marker"] = marker
    url = list_url + ("&" if "?" in list_url else "?") + urllib.parse.urlencode(params)

    def fetch():
        with http_open(url, timeout, insecure=insecure) as r:
            if r.status != 200:
                raise RuntimeError(f"HTTP {r.status}")
            return ET.fromstring(r.read())

    root = with_retries(fetch, "listing", retries, delay, stop)

    def text(node, name: str) -> str:
        child = node.find(f"{{*}}{name}")
        return child.text if child is not None and child.text else ""

    objects = []
    for node in root.findall(".//{*}Contents"):
        key = text(node, "Key")
        if not key:
            continue
        size = text(node, "Size")
        objects.append(
            Obj(
                key,
                int(size) if size else None,
                text(node, "ETag").strip('"').lower(),
                text(node, "LastModified"),
            )
        )
    truncated = text(root, "IsTruncated").lower() == "true"
    nxt = text(root, "NextMarker") or None
    if truncated and not nxt and objects:
        nxt = objects[-1].key
    return objects, truncated, nxt


def build_inventory(
    list_url: str,
    out_path: Path,
    *,
    timeout: float,
    retries: int,
    delay: float,
    stop: threading.Event,
    insecure: bool = False,
) -> list[Obj]:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_name(out_path.name + ".tmp")
    objects: list[Obj] = []
    marker, seen, pages = None, set(), 0
    with tmp.open("w", encoding="utf-8") as f:
        while True:
            page, truncated, nxt = list_page(
                list_url, marker, timeout, retries, delay, stop, insecure
            )
            pages += 1
            if truncated and not page:
                raise RuntimeError("listing says truncated but returned no objects")
            for o in page:
                f.write(json.dumps(o._asdict(), ensure_ascii=False) + "\n")
                objects.append(o)
            _log(f"[inventory] page {pages}: {len(page)} objects; total {len(objects):,}")
            if not truncated:
                break
            if not nxt or nxt in seen:
                raise RuntimeError("pagination stalled: missing or repeated NextMarker")
            seen.add(nxt)
            marker = nxt
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, out_path)
    _log(f"[inventory] complete: {len(objects):,} objects -> {out_path}")
    return objects


# ---------- inventory sources ----------


def load_jsonl(path: Path) -> Iterable[Obj]:
    with open(path, encoding="utf-8") as src:
        for n, line in enumerate(src, 1):
            if not line.strip():
                continue
            try:
                d = json.loads(line)
                if not isinstance(d, dict):
                    raise ValueError("JSON row is not an object")
                if not isinstance(d.get("key"), str) or not d["key"]:
                    raise ValueError("'key' must be a non-empty string")
                size = d.get("size")
                yield Obj(
                    d["key"],
                    None if size is None else int(size),
                    str(d.get("etag") or "").strip('"').lower(),
                    str(d.get("last_modified") or ""),
                )
            except (KeyError, TypeError, ValueError) as e:
                raise RuntimeError(f"invalid inventory record at line {n}: {e}") from e


def load_sqlite(path: Path) -> Iterable[Obj]:
    db = sqlite3.connect(path.expanduser().resolve().as_uri() + "?mode=ro", uri=True)
    try:
        for key, size, etag, lm in db.execute(
            "SELECT key,size,etag,last_modified FROM objects WHERE is_dir_marker=0"
        ):
            yield Obj(
                key, None if size is None else int(size), (etag or "").strip('"').lower(), lm or ""
            )
    finally:
        db.close()


# ---------- selection ----------


class Selector:
    def __init__(
        self, paths: list[str], select_all: bool, includes: list[str], excludes: list[str]
    ):
        self.paths = sorted({p.strip("/") for p in paths if p.strip("/")})
        self.select_all = select_all
        self.includes = includes
        self.excludes = excludes
        self.hits = dict.fromkeys(self.paths, 0)

    def match(self, key: str) -> bool:
        if self.select_all:
            hit = True
        else:
            hit = False
            for p in self.paths:
                # slash boundary: "foo" matches "foo/x" but not "foobar"
                if key == p or key.startswith(p + "/"):
                    self.hits[p] += 1
                    hit = True
            if not hit:
                return False
        if self.includes and not any(fnmatch.fnmatchcase(key, g) for g in self.includes):
            return False
        return not any(fnmatch.fnmatchcase(key, g) for g in self.excludes)

    def unmatched(self) -> list[str]:
        return [p for p, n in self.hits.items() if n == 0]


def plan(source: Iterable[Obj], sel: Selector) -> tuple[list[Obj], list[str], int]:
    seen: set[str] = set()
    chosen: list[Obj] = []
    unsized: list[str] = []
    markers = 0
    for o in source:
        if o.key in seen:
            continue
        seen.add(o.key)
        if o.key.endswith("/"):  # directory marker, not an object
            markers += 1
            continue
        if not sel.match(o.key):
            continue
        if o.size is None:
            unsized.append(o.key)  # cannot verify without a size: never silently download
            continue
        if o.size < 0:
            raise RuntimeError(f"negative size for {o.key!r}")
        chosen.append(o)
    return chosen, unsized, markers


# ---------- local paths and integrity ----------


def safe_local_path(root: Path, key: str) -> Path:
    parts = key.split("/")
    if (
        not key
        or key.startswith("/")
        or "\\" in key
        or "\x00" in key
        or any(p in ("", ".", "..") for p in parts)
    ):
        raise Permanent(f"unsafe or non-canonical object key: {key!r}")
    dest = root.joinpath(*parts)
    rr, rd = root.resolve(), dest.resolve()
    if rd != rr and rr not in rd.parents:
        raise Permanent(f"object key escapes output directory: {key!r}")
    return dest


def hash_file(path: Path) -> tuple[str, str]:
    m, s = hashlib.md5(), hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(CHUNK), b""):
            m.update(chunk)
            s.update(chunk)
    return m.hexdigest(), s.hexdigest()


def etag_md5(obj: Obj) -> str | None:
    e = (obj.etag or "").lower()
    return e if MD5_RE.fullmatch(e) else None


def integrity_of(obj: Obj) -> str:
    return "md5+size" if etag_md5(obj) else "size+sha256"


def check_file(path: Path, obj: Obj) -> tuple[bool, str, str, str]:
    """Return (ok, md5, sha256, reason)."""
    size = path.stat().st_size
    if size != obj.size:
        return False, "", "", f"size {size} != expected {obj.size}"
    md5, sha = hash_file(path)
    want = etag_md5(obj)
    if want and md5 != want:
        return False, md5, sha, f"md5 {md5} != etag {want}"
    return True, md5, sha, ""


# ---------- download ----------


def _record(obj: Obj, status: str, **extra) -> dict:
    return {
        "key": obj.key,
        "size": obj.size,
        "etag": obj.etag,
        "status": status,
        "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        **extra,
    }


def _download_attempt(obj: Obj, url: str, part: Path, cfg: Config) -> tuple[str, str]:
    have = part.stat().st_size if part.exists() else 0
    if have > obj.size:
        part.unlink()
        have = 0
    if have < obj.size:
        headers = {"Range": f"bytes={have}-"} if have else {}
        try:
            resp = http_open(url, cfg.timeout, headers, insecure=cfg.insecure)
        except HTTPError as e:
            if e.code == 416:  # the .part does not fit this object any more
                part.unlink(missing_ok=True)
                raise RuntimeError("HTTP 416 on resume; restarting from zero")
            raise
        with resp:
            status = resp.status
            if status not in (200, 206):
                raise RuntimeError(f"HTTP {status}")
            if status == 200:
                have = 0  # fresh body (or server ignored Range)
            elif have:
                cr = resp.headers.get("Content-Range", "")
                if cr and not cr.startswith(f"bytes {have}-"):
                    raise RuntimeError(f"unexpected Content-Range {cr!r}")
            cl = resp.headers.get("Content-Length")
            if cl is not None and int(cl) != obj.size - have:
                raise RuntimeError(f"Content-Length {cl} != expected {obj.size - have}")
            with part.open("ab" if have else "wb") as out:
                while True:
                    if cfg.stop.is_set():
                        raise Stopped()
                    chunk = resp.read(CHUNK)
                    if not chunk:
                        break
                    out.write(chunk)
                out.flush()
                os.fsync(out.fileno())

    part.touch(exist_ok=True)  # zero-byte objects never open the .part above
    got = part.stat().st_size
    if got != obj.size:
        if got > obj.size:
            part.unlink(missing_ok=True)
        raise RuntimeError(f"incomplete transfer: {got} of {obj.size} bytes")
    ok, md5, sha, why = check_file(part, obj)
    if not ok:
        part.unlink(missing_ok=True)
        raise RuntimeError(f"verification failed: {why}")
    return md5, sha


def fetch_object(obj: Obj, cfg: Config) -> dict:
    try:
        dest = safe_local_path(cfg.root, obj.key)
        dest.parent.mkdir(parents=True, exist_ok=True)
    except Permanent as e:
        return _record(obj, "failed", error=str(e))
    except OSError as e:
        return _record(obj, "failed", error=f"local path: {e}")

    if dest.is_file():
        ok, md5, sha, why = check_file(dest, obj)
        if ok:
            return _record(
                obj, "skipped-existing", md5=md5, sha256=sha, integrity=integrity_of(obj)
            )
        _log(f"[redownload] {obj.key}: {why}")
        dest.unlink()

    part = dest.with_name(dest.name + ".part")
    url = cfg.base_url + urllib.parse.quote(obj.key, safe="/")
    try:
        md5, sha = with_retries(
            lambda: _download_attempt(obj, url, part, cfg),
            obj.key,
            cfg.retries,
            cfg.delay,
            cfg.stop,
        )
        os.replace(part, dest)
    except Exception as e:  # Stopped is BaseException and passes through
        return _record(obj, "failed", error=str(e))
    return _record(obj, "downloaded", md5=md5, sha256=sha, integrity=integrity_of(obj))


def _worker(obj: Obj, cfg: Config) -> dict | None:
    try:
        return fetch_object(obj, cfg)
    except Stopped:
        return None


def _progress(done: int, total: int, counts: dict) -> None:
    sys.stderr.write(
        f"\r[{done:,}/{total:,}] downloaded {counts['downloaded']:,} | "
        f"skipped {counts['skipped-existing']:,} | failed {counts['failed']:,}"
    )
    sys.stderr.flush()


def download_objects(objs: list[Obj], cfg: Config, manifest: Path, workers: int = 3) -> dict:
    """Download objs into cfg.root. Callable from the CLI or from bucket_fs.

    Raises KeyboardInterrupt after stopping workers cleanly; .part files are kept so
    the same call resumes later.
    """
    if not 1 <= workers <= 64:
        raise ValueError("workers must be between 1 and 64")
    manifest.parent.mkdir(parents=True, exist_ok=True)
    counts = {"downloaded": 0, "skipped-existing": 0, "failed": 0}
    integrity: dict[str, int] = {}
    failed: list[dict] = []
    done, total = 0, len(objs)
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=workers)
    try:
        with manifest.open("a", encoding="utf-8") as log:
            futures = [pool.submit(_worker, o, cfg) for o in objs]
            for fut in concurrent.futures.as_completed(futures):
                res = fut.result()
                if res is None:
                    continue
                log.write(json.dumps(res, ensure_ascii=False) + "\n")
                log.flush()
                counts[res["status"]] += 1
                if res.get("integrity"):
                    integrity[res["integrity"]] = integrity.get(res["integrity"], 0) + 1
                if res["status"] == "failed":
                    failed.append(res)
                done += 1
                if done % 10 == 0 or done == total:
                    _progress(done, total, counts)
    except KeyboardInterrupt:
        cfg.stop.set()
        sys.stderr.write("\ninterrupted: .part files kept; run the same command again to resume\n")
        raise
    finally:
        if done:
            sys.stderr.write("\n")
        pool.shutdown(wait=True, cancel_futures=True)
    return {
        "total": total,
        **counts,
        "integrity": integrity,
        "failed_items": failed,
        "manifest": str(manifest),
    }


# ---------- verification ----------


def last_results(manifest: Path) -> dict[str, dict]:
    latest: dict[str, dict] = {}
    if not manifest.exists():
        return latest
    with manifest.open(encoding="utf-8") as f:
        for line in f:
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            latest[rec["key"]] = rec
    return latest


def verify_selected(objs: list[Obj], root: Path, manifest: Path) -> int:
    prev = last_results(manifest)
    good = bad = missing = 0
    for o in objs:
        try:
            dest = safe_local_path(root, o.key)
        except Permanent as e:
            bad += 1
            print(f"BAD     {o.key}: {e}")
            continue
        if not dest.is_file():
            missing += 1
            print(f"MISSING {o.key}")
            continue
        ok, _, sha, why = check_file(dest, o)
        last = prev.get(o.key)
        if (
            ok
            and last
            and last.get("status") != "failed"
            and last.get("sha256")
            and last["sha256"] != sha
        ):
            ok, why = False, "sha256 differs from last manifest entry"
        if ok:
            good += 1
        else:
            bad += 1
            print(f"BAD     {o.key}: {why}")
    print(f"Verified ok: {good:,} | bad: {bad:,} | missing: {missing:,}")
    return 0 if bad == 0 and missing == 0 else 2


# ---------- CLI ----------


def parse_args(argv=None):
    p = argparse.ArgumentParser(
        description="Selective, resumable downloader for an S3-compatible public bucket "
        "(successor of cdn_mirror.py)."
    )
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--list-url", help="bucket XML listing URL (live; builds the inventory)")
    src.add_argument("--inventory", help="JSONL inventory file")
    src.add_argument("--index", help="SQLite index from build_index.py")
    p.add_argument(
        "--save-inventory",
        help="with --list-url: inventory output path (default OUT/inventory.jsonl)",
    )
    p.add_argument(
        "--base-url",
        "--cdn-base",
        dest="base_url",
        default=DEFAULT_BASE_URL,
        help="base URL that serves object keys",
    )
    p.add_argument("--out", default="bucket-download", help="local download root")
    sel = p.add_mutually_exclusive_group()
    sel.add_argument("--all", action="store_true", help="select every object (explicit)")
    sel.add_argument(
        "--path",
        action="append",
        default=[],
        metavar="KEY",
        help="exact file or directory prefix; repeat for several",
    )
    p.add_argument("--include", action="append", default=[], metavar="GLOB")
    p.add_argument("--exclude", action="append", default=[], metavar="GLOB")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--download", action="store_true", help="transfer (default is dry run)")
    mode.add_argument(
        "--verify",
        action="store_true",
        help="check selected local files against inventory and manifest; no network",
    )
    p.add_argument("--workers", type=int, default=3)
    p.add_argument("--timeout", type=float, default=45)
    p.add_argument("--retries", type=int, default=4)
    p.add_argument("--delay", type=float, default=0.0, help="extra seconds added to each backoff")
    p.add_argument(
        "--max-bytes", type=int, default=0, help="abort if selection exceeds this; 0 = no limit"
    )
    p.add_argument(
        "--manifest", default="", help="results JSONL (default OUT/download-results.jsonl)"
    )
    p.add_argument("--allow-http", action="store_true", help="permit plain http:// URLs")
    p.add_argument("--insecure", action="store_true", help="disable TLS verification (unsafe)")
    return p.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    if not args.all and not args.path:
        _die("specify --path KEY (repeatable) or explicitly use --all")
    if not 1 <= args.workers <= 64:
        _die("--workers must be between 1 and 64")
    try:
        cfg = make_config(
            args.base_url,
            args.out,
            timeout=args.timeout,
            retries=args.retries,
            delay=args.delay,
            allow_http=args.allow_http,
            insecure=args.insecure,
        )
    except ValueError as e:
        _die(str(e))
    root = cfg.root
    manifest = Path(args.manifest) if args.manifest else root / "download-results.jsonl"

    try:
        if args.list_url:
            listing_url = urllib.parse.urlsplit(args.list_url)
            allowed_scheme = listing_url.scheme == "https" or (
                args.allow_http and listing_url.scheme == "http"
            )
            if (
                not allowed_scheme
                or not listing_url.hostname
                or listing_url.username is not None
                or listing_url.password is not None
                or listing_url.fragment
            ):
                _die("--list-url must be HTTP(S), without user information or a fragment")
            save = Path(args.save_inventory) if args.save_inventory else root / "inventory.jsonl"
            source: Iterable[Obj] = build_inventory(
                args.list_url,
                save,
                timeout=cfg.timeout,
                retries=cfg.retries,
                delay=cfg.delay,
                stop=cfg.stop,
                insecure=cfg.insecure,
            )
        elif args.inventory:
            source = load_jsonl(Path(args.inventory))
        else:
            source = load_sqlite(Path(args.index))
        sel = Selector(args.path, args.all, args.include, args.exclude)
        chosen, unsized, markers = plan(source, sel)
    except KeyboardInterrupt:
        _die("interrupted during inventory", 130)
    except (OSError, RuntimeError, ValueError, sqlite3.Error) as e:
        _die(str(e))

    missing_paths = sel.unmatched()
    if missing_paths:
        _die("no objects match --path: " + ", ".join(missing_paths))

    total = sum(o.size for o in chosen)
    mode_name = "VERIFY" if args.verify else ("DOWNLOAD" if args.download else "DRY RUN")
    print(f"Selected objects : {len(chosen):,}")
    print(f"Selected bytes   : {total:,} ({human(total)})")
    print(f"Skipped          : {markers:,} dir markers, {len(unsized):,} without size")
    for k in unsized[:20]:
        print(f"  no size in inventory: {k}")
    print(f"Mode             : {mode_name}")
    print(f"Output           : {root.resolve()}")
    if args.max_bytes and total > args.max_bytes:
        _die(f"selected {total:,} bytes exceeds --max-bytes {args.max_bytes:,}")

    if args.verify:
        return verify_selected(chosen, root, manifest)
    if not args.download:
        for o in chosen[:100]:
            print(f"{o.size:>14,}  {o.key}")
        if len(chosen) > 100:
            print(f"... and {len(chosen) - 100:,} more")
        print("\nDry run only. Add --download to transfer.")
        return 0

    try:
        s = download_objects(chosen, cfg, manifest, args.workers)
    except KeyboardInterrupt:
        return 130
    for f in s["failed_items"][:20]:
        print(f"FAILED {f['key']}: {f.get('error')}")
    integ = ", ".join(f"{k} {v:,}" for k, v in s["integrity"].items()) or "none"
    print(
        f"Downloaded: {s['downloaded']:,} | skipped: {s['skipped-existing']:,} | "
        f"failed: {s['failed']:,}"
    )
    print(f"Integrity : {integ}")
    print(f"Manifest  : {manifest}")
    if s["failed"]:
        print("Run the same command again to retry failed objects; verified files are skipped.")
        return 2
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except BrokenPipeError:
        pass
