"""Count objects and listed bytes from an S3-compatible XML endpoint."""

from __future__ import annotations

import argparse
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

DEFAULT_BASE = "https://storage.example.invalid/"
MAX_KEYS = 1000
NS = {"s3": "http://s3.amazonaws.com/doc/2006-03-01/"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list-url", default=DEFAULT_BASE)
    parser.add_argument("--timeout", type=float, default=60)
    parser.add_argument(
        "--insecure",
        action="store_true",
        help="disable TLS certificate verification (unsafe; HTTPS only)",
    )
    args = parser.parse_args(argv)
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    endpoint = urllib.parse.urlsplit(args.list_url)
    if (
        endpoint.scheme not in ("https", "http")
        or not endpoint.hostname
        or endpoint.username is not None
        or endpoint.password is not None
        or endpoint.fragment
    ):
        parser.error("--list-url must be an HTTP(S) URL without user information or a fragment")

    marker = None
    total_objects = total_bytes = pages = 0
    last_key = None
    context = ssl._create_unverified_context() if args.insecure else ssl.create_default_context()
    while True:
        params = {"max-keys": MAX_KEYS}
        if marker:
            params["marker"] = marker
        url = (
            args.list_url + ("&" if "?" in args.list_url else "?") + urllib.parse.urlencode(params)
        )
        request = urllib.request.Request(
            url, headers={"User-Agent": "bucket-inventory-counter/1.0"}
        )
        try:
            with urllib.request.urlopen(request, timeout=args.timeout, context=context) as response:
                root = ET.fromstring(response.read())
        except (urllib.error.URLError, TimeoutError, OSError, ET.ParseError, ValueError) as exc:
            reason = getattr(exc, "reason", exc)
            print(
                f"bucket-stats: request failed for {endpoint.geturl()}: {reason}", file=sys.stderr
            )
            return 2
        pages += 1
        contents = root.findall("s3:Contents", NS)
        for item in contents:
            last_key = item.findtext("s3:Key", namespaces=NS)
            total_objects += 1
            total_bytes += int(item.findtext("s3:Size", default="0", namespaces=NS))
        print(
            f"Page {pages}: {len(contents)} objects | {total_objects:,} total | "
            f"{total_bytes / (1024**3):.3f} GiB"
        )
        truncated = (
            root.findtext("s3:IsTruncated", default="false", namespaces=NS).lower() == "true"
        )
        if not truncated:
            break
        marker = root.findtext("s3:NextMarker", namespaces=NS) or last_key
        if not marker:
            raise RuntimeError("Pagination failed: no NextMarker or last key")

    print("\n========== BUCKET SUMMARY ==========")
    print(f"Pages:       {pages:,}\nObjects:     {total_objects:,}\nTotal bytes: {total_bytes:,}")
    print(f"Total GiB:   {total_bytes / (1024**3):.3f}\nTotal TiB:   {total_bytes / (1024**4):.4f}")
    print(f"Last key:    {last_key}\n====================================")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
