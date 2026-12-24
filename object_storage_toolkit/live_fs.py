"""Read-only, on-demand browser for public S3-compatible bucket listings."""

from __future__ import annotations

import shlex
import sys
import threading
import urllib.parse
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from urllib.error import HTTPError

from . import selective_bucket_download as sbd
from .bucket_fs import TREE_MAX, human, norm, print_columns

MAX_KEYS = 1000
FIND_LIMIT = 10_000


@dataclass(frozen=True)
class Child:
    name: str
    directory: bool
    size: int = 0
    etag: str = ""
    last_modified: str = ""


def endpoint_url(host: str, allow_http: bool = False) -> str:
    """Normalize a host or URL to a safe bucket listing endpoint."""
    value = host.strip()
    if "://" not in value:
        value = "https://" + value
    parsed = urllib.parse.urlsplit(value)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("--host must be a hostname, hostname:port, or HTTP(S) URL")
    if parsed.scheme == "http" and not allow_http:
        raise ValueError("plain HTTP requires --allow-http")
    if parsed.username is not None or parsed.password is not None or parsed.fragment:
        raise ValueError("--host must not contain credentials or a fragment")
    if parsed.query:
        raise ValueError("--host must not contain a query string")
    path = parsed.path.rstrip("/") + "/"
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, path, "", ""))


class LiveBrowser:
    def __init__(
        self, host: str, *, timeout: float, retries: int, allow_http: bool, insecure: bool
    ):
        if timeout <= 0 or retries < 0:
            raise ValueError("timeout must be positive and retries must be non-negative")
        self.endpoint = endpoint_url(host, allow_http)
        self.timeout = timeout
        self.retries = retries
        self.insecure = insecure
        self.cwd = ""
        self.previous: str | None = None

    def children(self, directory: str) -> list[Child]:
        prefix = directory + "/" if directory else ""
        result: dict[str, Child] = {}
        token = None
        seen_tokens: set[str] = set()
        while True:
            params = {"list-type": "2", "delimiter": "/", "max-keys": str(MAX_KEYS)}
            if prefix:
                params["prefix"] = prefix
            if token:
                params["continuation-token"] = token
            url = self.endpoint + "?" + urllib.parse.urlencode(params)
            response = sbd.with_retries(
                lambda: sbd.http_open(url, self.timeout, insecure=self.insecure),
                "bucket listing",
                self.retries,
                0,
                threading.Event(),
            )
            with response:
                if response.status != 200:
                    raise RuntimeError(f"bucket listing returned HTTP {response.status}")
                root = ET.fromstring(response.read())
            if root.tag.rsplit("}", 1)[-1] == "Error":
                message = root.findtext("{*}Message", default="bucket listing failed")
                raise RuntimeError(message)
            for node in root.findall(".//{*}CommonPrefixes"):
                raw = node.findtext("{*}Prefix", default="")
                if raw.startswith(prefix) and raw.endswith("/"):
                    name = raw[len(prefix) : -1]
                    if name and "/" not in name:
                        result[name] = Child(name, True)
            for node in root.findall(".//{*}Contents"):
                key = node.findtext("{*}Key", default="")
                if not key.startswith(prefix) or key == prefix:
                    continue
                name = key[len(prefix) :]
                if name.endswith("/"):
                    marker_name = name[:-1]
                    if marker_name and "/" not in marker_name:
                        result[marker_name] = Child(marker_name, True)
                    continue
                if not name or "/" in name:
                    continue
                size_text = node.findtext("{*}Size", default="0")
                try:
                    size = int(size_text)
                except ValueError as exc:
                    raise RuntimeError(f"invalid object size for {key!r}") from exc
                result[name] = Child(
                    name,
                    False,
                    max(size, 0),
                    node.findtext("{*}ETag", default="").strip('"'),
                    node.findtext("{*}LastModified", default=""),
                )
            truncated = root.findtext(".//{*}IsTruncated", default="false").lower() == "true"
            if not truncated:
                break
            next_token = root.findtext(".//{*}NextContinuationToken")
            if not next_token or next_token in seen_tokens:
                raise RuntimeError("listing pagination did not provide a new continuation token")
            seen_tokens.add(next_token)
            token = next_token
        return sorted(result.values(), key=lambda item: (not item.directory, item.name.casefold()))

    def directory_exists(self, path: str) -> bool:
        if not path:
            return True
        parent, _, name = path.rpartition("/")
        return any(item.directory and item.name == name for item in self.children(parent))

    def resolve(self, arg: str | None) -> str:
        return norm(arg, self.cwd) if arg is not None else self.cwd

    def list_path(self, path: str, long: bool, human_sizes: bool) -> None:
        parent, slash, name = path.rpartition("/")
        rows = self.children(parent) if slash else self.children("")
        if name:
            match = next((item for item in rows if item.name == name), None)
            if match is None:
                print(f"ls: {path}: no such object or directory")
                return
            if match.directory:
                rows = self.children(path)
            else:
                rows = [match]
        if not rows:
            print("(empty directory)")
        elif not long:
            print_columns([item.name + ("/" if item.directory else "") for item in rows])
        else:
            for item in rows:
                amount = human(item.size) if human_sizes else f"{item.size:,}"
                kind = "dir" if item.directory else "file"
                suffix = "/" if item.directory else ""
                print(f"{kind:4} {item.size:>12,} bytes  {amount:>10}  {item.name}{suffix}")

    def tree(self, path: str, depth: int) -> None:
        if depth < 1:
            raise ValueError("tree depth must be positive")
        print("/" + path + ("/" if path else ""))

        def walk(directory: str, indent: str, level: int) -> None:
            rows = self.children(directory)
            shown = rows[:TREE_MAX]
            for index, item in enumerate(shown):
                last = index == len(shown) - 1 and len(rows) <= TREE_MAX
                branch = "`-- " if last else "|-- "
                print(f"{indent}{branch}{item.name}{'/' if item.directory else ''}")
                if item.directory and level < depth:
                    child = f"{directory}/{item.name}".strip("/")
                    child_indent = indent + ("    " if last else "|   ")
                    walk(child, child_indent, level + 1)
            if len(rows) > TREE_MAX:
                print(f"{indent}`-- ... {len(rows) - TREE_MAX:,} more")

        walk(path, "", 1)

    def find(self, path: str, needle: str) -> None:
        count = 0

        def walk(directory: str) -> None:
            nonlocal count
            for item in self.children(directory):
                key = f"{directory}/{item.name}".strip("/")
                if not needle or needle in key:
                    print(key + ("/" if item.directory else ""))
                    count += 1
                    if count >= FIND_LIMIT:
                        print(f"find: stopped at {FIND_LIMIT:,} results")
                        return
                if item.directory and count < FIND_LIMIT:
                    walk(key)

        walk(path)

    def stat(self, path: str) -> None:
        parent, slash, name = path.rpartition("/")
        rows = self.children(parent) if slash else self.children("")
        item = next((child for child in rows if child.name == name), None)
        if item is None:
            print(f"stat: {path}: no such object or directory")
        elif item.directory:
            print(f"Type: inferred directory\nPath: /{path}/")
        else:
            print(
                f"Type: object\nKey: {path}\nSize: {item.size} bytes ({human(item.size)})\n"
                f"Last modified: {item.last_modified}\nETag: {item.etag}"
            )

    def run(self, args: list[str]) -> bool:
        command, *values = args
        if command in ("exit", "quit", "q"):
            return False
        if command in ("help", "?"):
            print(LIVE_HELP)
        elif command == "pwd":
            print("/" + self.cwd)
        elif command == "cd":
            if not values or values[0] == "~":
                target = ""
            elif values[0] == "-":
                if self.previous is None:
                    print("cd: OLDPWD not set")
                    return True
                target = self.previous
            else:
                target = self.resolve(values[0])
            if self.directory_exists(target):
                self.previous, self.cwd = self.cwd, target
                if values and values[0] == "-":
                    print("/" + target)
            else:
                print(f"cd: {values[0] if values else '/'}: no such directory")
        elif command == "ls":
            options = "".join(
                value[1:] for value in values if value.startswith("-") and len(value) > 1
            )
            paths = [value for value in values if not (value.startswith("-") and len(value) > 1)]
            path = self.resolve(paths[0] if paths else None)
            self.list_path(path, "l" in options, "h" in options)
        elif command == "tree":
            depth, paths, index = 3, [], 0
            while index < len(values):
                if values[index] == "-L" and index + 1 < len(values):
                    depth = int(values[index + 1])
                    index += 2
                else:
                    paths.append(values[index])
                    index += 1
            self.tree(self.resolve(paths[0] if paths else None), depth)
        elif command == "find":
            path = self.resolve(values[0] if values else None)
            needle = values[1] if len(values) > 1 else ""
            self.find(path, needle)
        elif command == "stat":
            if not values:
                print("Usage: stat PATH")
            else:
                self.stat(self.resolve(values[0]))
        elif command == "clear":
            print("\033[2J\033[H", end="")
        else:
            print(f"{command}: unavailable in live mode; live mode never downloads object contents")
        return True

    def shell(self) -> int:
        print("Live bucket browser (listing metadata only; object contents are not downloaded)")
        print("Type 'help' for available commands.")
        try:
            while True:
                try:
                    line = input(f"live:/{self.cwd}$ ")
                except EOFError:
                    print()
                    return 0
                try:
                    args = []
                    args = shlex.split(line)
                    if args and not self.run(args):
                        return 0
                except (
                    OSError,
                    RuntimeError,
                    ValueError,
                    ET.ParseError,
                    HTTPError,
                    sbd.Permanent,
                ) as exc:
                    print(f"{args[0] if args else 'fs'}: {exc}", file=sys.stderr)
        except KeyboardInterrupt:
            print("\nBye.")
            return 130


LIVE_HELP = """\
Live read-only commands:
  ls [-lh] [PATH]       List object names and directory prefixes
  cd [PATH|-|~]         Change virtual directory
  pwd                   Print virtual path
  tree [-L N] [PATH]    Browse nested prefixes (default depth 3)
  find [PATH] [TEXT]    Recursively list matching names (up to 10,000)
  stat PATH             Show listed metadata for an object or prefix
  help                  Show this help
  clear                 Clear the terminal
  exit                  Quit

Only bucket listing requests are made. Object contents are never fetched in live mode.
"""


def main(host: str, *, timeout: float, retries: int, allow_http: bool, insecure: bool) -> int:
    try:
        browser = LiveBrowser(
            host,
            timeout=timeout,
            retries=retries,
            allow_http=allow_http,
            insecure=insecure,
        )
    except ValueError as exc:
        print(f"fs: {exc}", file=sys.stderr)
        return 2
    return browser.shell()
