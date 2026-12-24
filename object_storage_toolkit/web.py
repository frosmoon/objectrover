"""Small, single-bucket web UI and streaming proxy for public S3-style buckets."""

from __future__ import annotations

import argparse
import base64
import binascii
import hmac
import http.server
import ipaddress
import json
import os
import re
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from importlib.resources import files

MAX_KEYS = 1000
COPY_CHUNK = 64 * 1024
RANGE_RE = re.compile(r"bytes=(?:\d*-\d*)(?:,\d*-\d*)?")
ALLOWED_OBJECT_HEADERS = (
    "Content-Length",
    "Content-Range",
    "Accept-Ranges",
    "Last-Modified",
    "ETag",
)


@dataclass(frozen=True)
class WebConfig:
    bucket_url: str
    timeout: float = 30
    cors_origin: str = "*"
    auth_user: str | None = None
    auth_password: str | None = None


def normalize_bucket_url(value: str, *, allow_http: bool = False) -> str:
    value = value.strip()
    if "://" not in value:
        value = "https://" + value
    parsed = urllib.parse.urlsplit(value)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("bucket URL must be an HTTP(S) URL or hostname[:port]")
    if parsed.scheme == "http" and not allow_http:
        raise ValueError("plain HTTP upstream requires --allow-http")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("bucket URL must not contain credentials")
    if parsed.query or parsed.fragment:
        raise ValueError("bucket URL must not contain a query string or fragment")
    try:
        parsed.port
    except ValueError as exc:
        raise ValueError("bucket URL contains an invalid port") from exc
    path = parsed.path.rstrip("/") + "/"
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, path, "", ""))


def make_upstream_url(base: str, *, prefix: str = "", token: str = "", recursive: bool = False):
    params = {"list-type": "2", "max-keys": str(MAX_KEYS), "prefix": prefix}
    if not recursive:
        params["delimiter"] = "/"
    if token:
        params["continuation-token"] = token
    return base + "?" + urllib.parse.urlencode(params)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def upstream_open(config: WebConfig, request: urllib.request.Request):
    context = ssl.create_default_context()
    opener = urllib.request.build_opener(NoRedirect, urllib.request.HTTPSHandler(context=context))
    return opener.open(request, timeout=config.timeout)


def parse_listing(body: bytes, requested_prefix: str, recursive: bool) -> dict:
    try:
        root = ET.fromstring(body)
    except ET.ParseError as exc:
        raise ValueError("bucket returned malformed XML") from exc
    if root.tag.rsplit("}", 1)[-1] == "Error":
        message = root.findtext("{*}Message", default="bucket listing failed")
        raise ValueError(message)
    items = []
    seen = set()
    if not recursive:
        for node in root.findall(".//{*}CommonPrefixes"):
            key = node.findtext("{*}Prefix", default="")
            if key.startswith(requested_prefix) and key.endswith("/"):
                name = key[len(requested_prefix) : -1]
                if name and "/" not in name and name not in seen:
                    items.append({"key": key, "name": name, "type": "directory"})
                    seen.add(name)
    for node in root.findall(".//{*}Contents"):
        key = node.findtext("{*}Key", default="")
        if not key.startswith(requested_prefix) or key == requested_prefix:
            continue
        name = key[len(requested_prefix) :]
        is_marker = name.endswith("/")
        if not recursive and "/" in name.rstrip("/"):
            continue
        if is_marker:
            name = name[:-1]
        size_text = node.findtext("{*}Size", default="0")
        try:
            size = max(0, int(size_text))
        except ValueError as exc:
            raise ValueError(f"bucket returned an invalid size for {key!r}") from exc
        item = {
            "key": key,
            "name": name,
            "type": "directory" if is_marker else "object",
            "size": size,
            "etag": node.findtext("{*}ETag", default="").strip('"'),
            "last_modified": node.findtext("{*}LastModified", default=""),
        }
        if recursive or name not in seen:
            items.append(item)
            seen.add(name)
    items.sort(key=lambda item: (item["type"] != "directory", item["name"].casefold()))
    truncated = root.findtext(".//{*}IsTruncated", default="false").lower() == "true"
    next_token = root.findtext(".//{*}NextContinuationToken") or None
    if truncated and not next_token:
        raise ValueError("bucket listing is truncated but has no continuation token")
    return {
        "items": items,
        "truncated": truncated,
        "next_token": next_token,
    }


def make_handler(config: WebConfig):
    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, _format, *args):
            # Request paths may include object names. Do not write them to logs.
            return

        def _base_headers(self, content_type: str, length: int | None = None):
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
            self.send_header("Pragma", "no-cache")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            policy = (
                "default-src 'self'; base-uri 'none'; object-src 'none'; form-action 'none'; "
                "img-src 'self' data:; media-src 'self'; frame-src 'self'; "
                "style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'"
            )
            self.send_header("Content-Security-Policy", policy)
            self.send_header("Access-Control-Allow-Origin", config.cors_origin)
            self.send_header("Access-Control-Allow-Methods", "GET, HEAD, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Range, Authorization")
            self.send_header(
                "Access-Control-Expose-Headers",
                "Accept-Ranges, Content-Length, Content-Range, Content-Type, ETag, Last-Modified",
            )
            if length is not None:
                self.send_header("Content-Length", str(length))

        def _json(self, status: int, payload: dict):
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self._base_headers("application/json; charset=utf-8", len(body))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _authorized(self) -> bool:
            if config.auth_user is None:
                return True
            header = self.headers.get("Authorization", "")
            scheme, _, encoded = header.partition(" ")
            if scheme.lower() != "basic" or not encoded:
                return False
            try:
                decoded = base64.b64decode(encoded, validate=True).decode("utf-8")
            except (binascii.Error, UnicodeDecodeError):
                return False
            supplied = decoded.partition(":")
            expected = (config.auth_user, config.auth_password or "")
            return bool(supplied[1]) and all(
                hmac.compare_digest(got.encode("utf-8"), want.encode("utf-8"))
                for got, want in zip((supplied[0], supplied[2]), expected)
            )

        def _require_auth(self) -> bool:
            if self._authorized():
                return True
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="ObjectRover", charset="UTF-8"')
            self._base_headers("application/json; charset=utf-8", 0)
            self.end_headers()
            return False

        def do_OPTIONS(self):
            self.send_response(204)
            self._base_headers("text/plain; charset=utf-8", 0)
            self.end_headers()

        def do_GET(self):
            if not self._require_auth():
                return
            parsed = urllib.parse.urlsplit(self.path)
            if parsed.path in ("/", "/index.html"):
                self._serve_ui()
            elif parsed.path == "/api/list":
                self._list(urllib.parse.parse_qs(parsed.query, keep_blank_values=True))
            elif parsed.path == "/api/object":
                self._object(
                    urllib.parse.parse_qs(parsed.query, keep_blank_values=True), head=False
                )
            else:
                self._json(404, {"error": "not found"})

        def do_HEAD(self):
            if not self._require_auth():
                return
            parsed = urllib.parse.urlsplit(self.path)
            if parsed.path == "/api/object":
                self._object(urllib.parse.parse_qs(parsed.query, keep_blank_values=True), head=True)
            else:
                self._json(404, {"error": "not found"})

        def _serve_ui(self):
            body = files("object_storage_toolkit").joinpath("web/index.html").read_bytes()
            self.send_response(200)
            self._base_headers("text/html; charset=utf-8", len(body))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _list(self, query: dict[str, list[str]]):
            prefix = query.get("prefix", [""])[0]
            token = query.get("token", [""])[0]
            recursive = query.get("recursive", ["0"])[0] == "1"
            if len(prefix.encode("utf-8")) > 1024 or len(token) > 4096 or "\x00" in prefix:
                self._json(400, {"error": "invalid prefix or continuation token"})
                return
            url = make_upstream_url(
                config.bucket_url, prefix=prefix, token=token, recursive=recursive
            )
            try:
                with upstream_open(config, urllib.request.Request(url)) as response:
                    result = parse_listing(response.read(), prefix, recursive)
            except urllib.error.HTTPError as exc:
                self._json(502, {"error": f"bucket listing returned HTTP {exc.code}"})
                return
            except (urllib.error.URLError, OSError, ValueError, TimeoutError) as exc:
                reason = getattr(exc, "reason", exc)
                self._json(502, {"error": f"bucket listing failed: {reason}"})
                return
            self._json(200, result)

        def _object(self, query: dict[str, list[str]], *, head: bool):
            key = query.get("key", [""])[0]
            if not key or "\x00" in key or len(key.encode("utf-8")) > 1024:
                self._json(400, {"error": "a valid object key is required"})
                return
            range_value = self.headers.get("Range", "")
            if range_value and (
                len(range_value) > 256
                or range_value == "bytes=-"
                or not RANGE_RE.fullmatch(range_value)
            ):
                self._json(400, {"error": "invalid Range header"})
                return
            encoded = urllib.parse.quote(key, safe="/")
            url = config.bucket_url + encoded
            headers = {"Accept-Encoding": "identity"}
            if range_value:
                headers["Range"] = range_value
            request = urllib.request.Request(url, headers=headers, method="HEAD" if head else "GET")
            try:
                response = upstream_open(config, request)
            except urllib.error.HTTPError as exc:
                if exc.code in (404, 416):
                    self.send_response(exc.code)
                    for name in ("Content-Range", "Accept-Ranges"):
                        value = exc.headers.get(name, "")
                        if value and "\r" not in value and "\n" not in value:
                            self.send_header(name, value)
                    self._base_headers("application/json; charset=utf-8", 0)
                    self.end_headers()
                else:
                    self._json(502, {"error": f"object request returned HTTP {exc.code}"})
                exc.close()
                return
            except (urllib.error.URLError, OSError, TimeoutError) as exc:
                reason = getattr(exc, "reason", exc)
                self._json(502, {"error": f"object request failed: {reason}"})
                return

            with response:
                self.send_response(response.status)
                content_type = response.headers.get("Content-Type", "application/octet-stream")
                if "\r" in content_type or "\n" in content_type:
                    content_type = "application/octet-stream"
                self._base_headers(content_type)
                for name in ALLOWED_OBJECT_HEADERS:
                    value = response.headers.get(name)
                    if (
                        value is not None
                        and "\r" not in value
                        and "\n" not in value
                        and (name != "Content-Length" or value.isdigit())
                    ):
                        self.send_header(name, value)
                if not response.headers.get("Content-Length", "").isdigit():
                    self.send_header("Connection", "close")
                    self.close_connection = True
                disposition = "attachment" if query.get("download", ["0"])[0] == "1" else "inline"
                self.send_header("Content-Disposition", disposition)
                self.end_headers()
                if head:
                    return
                try:
                    while True:
                        chunk = response.read(COPY_CHUNK)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    self.close_connection = True

    return Handler


def is_loopback(bind: str) -> bool:
    if bind.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(bind).is_loopback
    except ValueError:
        return False


def is_wildcard(bind: str) -> bool:
    return bind in ("", "0.0.0.0", "::", "*")


def valid_cors_origin(value: str) -> bool:
    if value == "*":
        return True
    try:
        parsed = urllib.parse.urlsplit(value)
        parsed.port
        return (
            parsed.scheme in ("http", "https")
            and bool(parsed.hostname)
            and parsed.path in ("", "/")
            and not parsed.query
            and not parsed.fragment
            and parsed.username is None
            and parsed.password is None
            and "\r" not in value
            and "\n" not in value
        )
    except ValueError:
        return False


def create_server(bind: str, port: int, config: WebConfig):
    return http.server.ThreadingHTTPServer((bind, port), make_handler(config))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Serve a small read-only S3 bucket browser")
    parser.add_argument("--bucket-url", required=True, help="public S3-compatible bucket endpoint")
    parser.add_argument("--bind", default="127.0.0.1", help="listen address (default: loopback)")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--timeout", type=float, default=30)
    parser.add_argument("--allow-http", action="store_true", help="allow plain HTTP to the bucket")
    parser.add_argument("--cors-origin", default="*", help="allowed CORS origin (default: *)")
    parser.add_argument("--tls-cert", help="TLS certificate for HTTPS listener")
    parser.add_argument("--tls-key", help="TLS private key for HTTPS listener")
    parser.add_argument("--auth-user", help="enable Basic Auth with this username")
    parser.add_argument(
        "--auth-password-env",
        metavar="ENV_NAME",
        help="environment variable containing the Basic Auth password",
    )
    parser.add_argument(
        "--private-network-only",
        action="store_true",
        help="assert that --bind is a VPN-only interface address (Tailscale/WireGuard)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        bucket_url = normalize_bucket_url(args.bucket_url, allow_http=args.allow_http)
    except ValueError as exc:
        parser.error(str(exc))
    if args.timeout <= 0 or not 1 <= args.port <= 65535:
        parser.error("--timeout must be positive and --port must be between 1 and 65535")
    if not valid_cors_origin(args.cors_origin):
        parser.error("--cors-origin must be '*' or a single HTTP(S) origin")
    if bool(args.tls_cert) != bool(args.tls_key):
        parser.error("--tls-cert and --tls-key must be supplied together")
    has_auth = bool(args.auth_user or args.auth_password_env)
    if has_auth and not (args.auth_user and args.auth_password_env):
        parser.error("--auth-user and --auth-password-env must be supplied together")
    password = None
    if has_auth:
        if ":" in args.auth_user:
            parser.error("--auth-user must not contain ':'")
        password = os.environ.get(args.auth_password_env)
        if not password:
            parser.error(
                f"password environment variable {args.auth_password_env!r} is unset or empty"
            )
        if not args.tls_cert:
            parser.error("Basic Auth requires --tls-cert and --tls-key")
    if not is_loopback(args.bind):
        if args.private_network_only:
            try:
                bind_ip = ipaddress.ip_address(args.bind)
            except ValueError:
                parser.error("--private-network-only requires a specific VPN interface IP address")
            if is_wildcard(args.bind) or bind_ip.is_loopback:
                parser.error("--private-network-only requires a specific VPN interface address")
        elif not (args.tls_cert and has_auth):
            parser.error("non-loopback binds require TLS plus Basic Auth or --private-network-only")
    config = WebConfig(
        bucket_url=bucket_url,
        timeout=args.timeout,
        cors_origin=args.cors_origin,
        auth_user=args.auth_user if has_auth else None,
        auth_password=password,
    )
    server = None
    try:
        server = create_server(args.bind, args.port, config)
        if args.tls_cert:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(args.tls_cert, args.tls_key)
            server.socket = context.wrap_socket(server.socket, server_side=True)
    except (OSError, ssl.SSLError) as exc:
        if server is not None:
            server.server_close()
        print(f"objectrover web: cannot start listener: {exc}", file=sys.stderr)
        return 2
    scheme = "https" if args.tls_cert else "http"
    shown_bind = f"[{args.bind}]" if ":" in args.bind else args.bind
    print(f"ObjectRover web UI: {scheme}://{shown_bind}:{server.server_port}/", flush=True)
    print(
        "Object contents stream through the proxy; no files are written by the server.", flush=True
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping ObjectRover web UI.")
    finally:
        server.server_close()
    return 0
