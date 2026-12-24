import sys
import urllib.parse

import pytest

from object_storage_toolkit import bucket_fs, live_fs


class Response:
    status = 200

    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return self.body


def test_host_requires_tls_or_explicit_http():
    assert live_fs.endpoint_url("objects.example.test:9443") == "https://objects.example.test:9443/"
    with pytest.raises(ValueError, match="--allow-http"):
        live_fs.endpoint_url("http://objects.example.test:9000")
    assert live_fs.endpoint_url("http://objects.example.test:9000", True).startswith("http://")


def test_live_listing_parses_prefixes_and_objects_without_fetching_contents(monkeypatch):
    requests = []
    body = b"""<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">
      <IsTruncated>false</IsTruncated>
      <CommonPrefixes><Prefix>icons/</Prefix></CommonPrefixes>
      <Contents><Key>empty/</Key><Size>0</Size></Contents>
      <Contents><Key>readme.txt</Key><Size>5</Size><ETag>&quot;abc&quot;</ETag></Contents>
    </ListBucketResult>"""

    def fake_open(url, timeout, headers=None, *, insecure=False):
        requests.append((url, timeout, insecure))
        return Response(body)

    monkeypatch.setattr(live_fs.sbd, "http_open", fake_open)
    browser = live_fs.LiveBrowser(
        "objects.example.test:9443", timeout=4, retries=0, allow_http=False, insecure=False
    )
    assert browser.children("") == [
        live_fs.Child("empty", True),
        live_fs.Child("icons", True),
        live_fs.Child("readme.txt", False, 5, "abc", ""),
    ]
    assert len(requests) == 1
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(requests[0][0]).query)
    assert query == {"list-type": ["2"], "delimiter": ["/"], "max-keys": ["1000"]}
    assert requests[0][2] is False


def test_live_pagination_uses_continuation_token(monkeypatch):
    replies = [
        Response(
            b"<ListBucketResult><IsTruncated>true</IsTruncated>"
            b"<NextContinuationToken>next</NextContinuationToken>"
            b"<Contents><Key>one</Key><Size>1</Size></Contents></ListBucketResult>"
        ),
        Response(
            b"<ListBucketResult><IsTruncated>false</IsTruncated>"
            b"<Contents><Key>two</Key><Size>2</Size></Contents></ListBucketResult>"
        ),
    ]
    urls = []

    def fake_open(url, *_args, **_kwargs):
        urls.append(url)
        return replies.pop(0)

    monkeypatch.setattr(live_fs.sbd, "http_open", fake_open)
    browser = live_fs.LiveBrowser(
        "objects.example.test", timeout=3, retries=0, allow_http=False, insecure=False
    )
    assert [item.name for item in browser.children("")] == ["one", "two"]
    assert urllib.parse.parse_qs(urllib.parse.urlsplit(urls[1]).query)["continuation-token"] == [
        "next"
    ]


def test_fs_host_mode_does_not_open_database_or_touch_out(tmp_path, monkeypatch):
    output = tmp_path / "downloads with spaces"
    captured = []

    def live_main(host, **kwargs):
        captured.append((host, kwargs))
        return 0

    monkeypatch.setattr(
        sys,
        "argv",
        ["objectrover fs", "--host", "objects.test:9000", "--out", str(output)],
    )
    monkeypatch.setattr(live_fs, "main", live_main)
    assert bucket_fs.main() == 0
    assert captured[0][0] == "objects.test:9000"
    assert not output.exists()


def test_live_shell_navigation_and_help_do_not_download(monkeypatch, capsys):
    responses = []

    def fake_open(url, *_args, **_kwargs):
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        prefix = query.get("prefix", [""])[0]
        responses.append(prefix)
        if prefix == "":
            body = (
                b"<ListBucketResult><IsTruncated>false</IsTruncated>"
                b"<CommonPrefixes><Prefix>icons/</Prefix></CommonPrefixes></ListBucketResult>"
            )
        else:
            body = (
                b"<ListBucketResult><IsTruncated>false</IsTruncated>"
                b"<Contents><Key>icons/readme.txt</Key><Size>1</Size></Contents></ListBucketResult>"
            )
        return Response(body)

    commands = iter(["pwd", "ls", "cd icons", "pwd", "ls", "help", "exit"])
    monkeypatch.setattr(live_fs.sbd, "http_open", fake_open)
    monkeypatch.setattr("builtins.input", lambda _prompt: next(commands))
    browser = live_fs.LiveBrowser(
        "objects.example.test", timeout=3, retries=0, allow_http=False, insecure=False
    )
    assert browser.shell() == 0
    output = capsys.readouterr().out
    assert "/icons" in output
    assert "readme.txt" in output
    assert "Object contents are never fetched" in output
    assert responses == ["", "", "", "icons/"]


def test_live_shell_reports_tls_errors_without_traceback(monkeypatch, capsys):
    import ssl

    commands = iter(["ls", "exit"])

    def fail(*_args, **_kwargs):
        raise ssl.SSLCertVerificationError("certificate hostname mismatch")

    monkeypatch.setattr(live_fs.sbd, "http_open", fail)
    monkeypatch.setattr("builtins.input", lambda _prompt: next(commands))
    browser = live_fs.LiveBrowser(
        "objects.example.test", timeout=3, retries=4, allow_http=False, insecure=False
    )
    assert browser.shell() == 0
    error = capsys.readouterr().err
    assert "TLS certificate verification failed" in error
    assert "Traceback" not in error
