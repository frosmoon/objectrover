import base64
import http.client
import http.server
import json
import threading
import urllib.parse

import pytest

from object_storage_toolkit import web


class BucketHandler(http.server.BaseHTTPRequestHandler):
    ranges = []
    list_queries = []

    def log_message(self, *_args):
        return

    def do_GET(self):
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path == "/bucket/":
            self.list_queries.append(urllib.parse.parse_qs(parsed.query))
            body = b"""<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">
              <IsTruncated>false</IsTruncated>
              <CommonPrefixes><Prefix>folder/</Prefix></CommonPrefixes>
              <Contents><Key>readme.txt</Key><Size>4</Size><ETag>&quot;tag&quot;</ETag></Contents>
            </ListBucketResult>"""
            self.send_response(200)
            self.send_header("Content-Type", "application/xml")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if parsed.path == "/bucket/video.mp4":
            range_value = self.headers.get("Range", "")
            self.ranges.append(range_value)
            body = b"cde" if range_value else b"abcdef"
            self.send_response(206 if range_value else 200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Accept-Ranges", "bytes")
            if range_value:
                self.send_header("Content-Range", "bytes 2-4/6")
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_error(404)


@pytest.fixture
def proxy_pair():
    BucketHandler.ranges = []
    BucketHandler.list_queries = []
    bucket = http.server.ThreadingHTTPServer(("127.0.0.1", 0), BucketHandler)
    bucket_thread = threading.Thread(target=bucket.serve_forever, daemon=True)
    bucket_thread.start()
    base = f"http://127.0.0.1:{bucket.server_port}/bucket/"
    config = web.WebConfig(base, timeout=3)
    proxy = web.create_server("127.0.0.1", 0, config)
    proxy_thread = threading.Thread(target=proxy.serve_forever, daemon=True)
    proxy_thread.start()
    try:
        yield proxy, bucket
    finally:
        proxy.shutdown()
        proxy.server_close()
        bucket.shutdown()
        bucket.server_close()
        proxy_thread.join(timeout=2)
        bucket_thread.join(timeout=2)


def get(server, path, headers=None):
    connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
    connection.request("GET", path, headers=headers or {})
    response = connection.getresponse()
    status, response_headers, body = response.status, response.headers, response.read()
    connection.close()
    return status, response_headers, body


def test_bucket_url_validation():
    assert (
        web.normalize_bucket_url("objects.example.test:9443")
        == "https://objects.example.test:9443/"
    )
    with pytest.raises(ValueError, match="allow-http"):
        web.normalize_bucket_url("http://objects.example.test/")
    assert web.normalize_bucket_url("http://objects.example.test/", allow_http=True).startswith(
        "http://"
    )
    for bad in (
        "https://user:password@objects.example.test/",
        "https://objects.example.test/?token=secret",
        "https://objects.example.test/#fragment",
        "https://objects.example.test:bad/",
    ):
        with pytest.raises(ValueError):
            web.normalize_bucket_url(bad)


def test_listing_handles_directory_markers_and_rejects_broken_pagination():
    result = web.parse_listing(
        b"<ListBucketResult><IsTruncated>false</IsTruncated>"
        b"<Contents><Key>folder/empty/</Key><Size>0</Size></Contents></ListBucketResult>",
        "",
        True,
    )
    assert result["items"][0]["type"] == "directory"
    with pytest.raises(ValueError, match="no continuation token"):
        web.parse_listing(
            b"<ListBucketResult><IsTruncated>true</IsTruncated></ListBucketResult>", "", False
        )


def test_listing_api_uses_delimiter_paging_and_cors(proxy_pair):
    proxy, bucket = proxy_pair
    status, headers, body = get(proxy, "/api/list?prefix=")
    result = json.loads(body)
    assert status == 200
    assert headers["Access-Control-Allow-Origin"] == "*"
    assert headers["Cache-Control"].startswith("no-store")
    assert [item["name"] for item in result["items"]] == ["folder", "readme.txt"]
    query = BucketHandler.list_queries[0]
    assert query["list-type"] == ["2"]
    assert query["delimiter"] == ["/"]
    assert query["max-keys"] == ["1000"]
    assert bucket.server_port > 0


def test_range_is_forwarded_and_object_is_streamed(proxy_pair):
    proxy, _bucket = proxy_pair
    status, headers, body = get(
        proxy,
        "/api/object?key=video.mp4",
        {"Range": "bytes=2-4"},
    )
    assert status == 206
    assert body == b"cde"
    assert headers["Content-Range"] == "bytes 2-4/6"
    assert headers["Accept-Ranges"] == "bytes"
    assert headers["Content-Disposition"] == "inline"
    assert BucketHandler.ranges == ["bytes=2-4"]


def test_download_requires_explicit_download_parameter(proxy_pair):
    proxy, _bucket = proxy_pair
    status, headers, _body = get(proxy, "/api/object?key=video.mp4&download=1")
    assert status == 200
    assert headers["Content-Disposition"] == "attachment"


def test_auth_protects_ui_and_api_and_asset_is_packaged():
    config = web.WebConfig("http://127.0.0.1/bucket/", auth_user="rover", auth_password="sëcret")
    server = web.create_server("127.0.0.1", 0, config)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, headers, body = get(server, "/")
        assert status == 401
        assert headers["WWW-Authenticate"].startswith("Basic ")
        authorization = "Basic " + base64.b64encode("rover:sëcret".encode()).decode()
        status, _headers, body = get(server, "/", {"Authorization": authorization})
        assert status == 200
        assert b"ObjectRover" in body
        assert b"localStorage" not in body
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_invalid_range_and_cors_origin_are_rejected(proxy_pair):
    proxy, _bucket = proxy_pair
    status, _headers, body = get(proxy, "/api/object?key=video.mp4", {"Range": "bytes=-"})
    assert status == 400
    assert json.loads(body)["error"] == "invalid Range header"
    assert not web.valid_cors_origin("https://example.test/evil")
    assert not web.valid_cors_origin("https://example.test\r\nX-Evil: yes")


def test_public_bind_requires_auth_tls_or_explicit_vpn_mode():
    with pytest.raises(SystemExit) as exc:
        web.main(["--bucket-url", "https://storage.example/", "--bind", "0.0.0.0"])
    assert exc.value.code == 2
    with pytest.raises(SystemExit) as exc:
        web.main(
            [
                "--bucket-url",
                "https://storage.example/",
                "--bind",
                "0.0.0.0",
                "--private-network-only",
            ]
        )
    assert exc.value.code == 2
