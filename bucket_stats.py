
#!/usr/bin/env python3

import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET

BASE = "https://assets.example/"
MAX_KEYS = 1000

NS = {"s3": "http://s3.amazonaws.com/doc/2006-03-01/"}

marker = None
total_objects = 0
total_bytes = 0
pages = 0
last_key = None

while True:
    params = {"max-keys": MAX_KEYS}
    if marker:
        params["marker"] = marker

    url = BASE + "?" + urllib.parse.urlencode(params)

    request = urllib.request.Request(
        url,
        headers={"User-Agent": "bucket-inventory-counter/1.0"}
    )

    with urllib.request.urlopen(request, timeout=60) as response:
        root = ET.fromstring(response.read())

    pages += 1
    contents = root.findall("s3:Contents", NS)

    page_bytes = 0

    for item in contents:
        key = item.findtext("s3:Key", namespaces=NS)
        size = int(item.findtext("s3:Size", default="0", namespaces=NS))

        total_objects += 1
        total_bytes += size
        page_bytes += size
        last_key = key

    truncated = root.findtext(
        "s3:IsTruncated", default="false", namespaces=NS
    ).lower() == "true"

    print(
        f"Page {pages}: "
        f"{len(contents)} objects | "
        f"{total_objects:,} total | "
        f"{total_bytes / (1024**3):.3f} GiB"
    )

    if not truncated:
        break

    next_marker = root.findtext("s3:NextMarker", namespaces=NS)
    marker = next_marker or last_key

    if not marker:
        raise RuntimeError("Pagination failed: no NextMarker or last key")

print("\n========== BUCKET SUMMARY ==========")
print(f"Pages:       {pages:,}")
print(f"Objects:     {total_objects:,}")
print(f"Total bytes: {total_bytes:,}")
print(f"Total GiB:   {total_bytes / (1024**3):.3f}")
print(f"Total TiB:   {total_bytes / (1024**4):.4f}")
print(f"Last key:    {last_key}")
print("====================================")

