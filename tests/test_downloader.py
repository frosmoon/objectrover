import hashlib
import io

import pytest

from object_storage_toolkit import selective_bucket_download as sbd


class Response:
    status = 200

    def __init__(self, data):
        self.stream = io.BytesIO(data)
        self.headers = {"Content-Length": str(len(data))}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self, size=-1):
        return self.stream.read(size)


def test_safe_path_rejects_traversal_and_backslashes(tmp_path):
    for key in ("../outside", "/absolute", "a\\b", "a//b", "a/./b"):
        with pytest.raises(sbd.Permanent):
            sbd.safe_local_path(tmp_path, key)


def test_fetch_streams_and_verifies_file(tmp_path, monkeypatch):
    body = b"fixture data"
    obj = sbd.Obj("folder/sample.bin", len(body), hashlib.md5(body).hexdigest())
    cfg = sbd.make_config("https://storage.example.invalid/", tmp_path, retries=0)
    monkeypatch.setattr(sbd, "http_open", lambda *args, **kwargs: Response(body))
    result = sbd.fetch_object(obj, cfg)
    assert result["status"] == "downloaded"
    assert (tmp_path / "folder/sample.bin").read_bytes() == body


def test_existing_invalid_file_is_replaced(tmp_path, monkeypatch):
    body = b"replacement"
    dest = tmp_path / "object"
    dest.write_bytes(b"bad")
    obj = sbd.Obj("object", len(body), hashlib.md5(body).hexdigest())
    cfg = sbd.make_config("https://storage.example.invalid/", tmp_path, retries=0)
    monkeypatch.setattr(sbd, "http_open", lambda *args, **kwargs: Response(body))
    assert sbd.fetch_object(obj, cfg)["status"] == "downloaded"
    assert dest.read_bytes() == body


def test_load_jsonl_reports_malformed_line(tmp_path):
    inventory = tmp_path / "inventory.jsonl"
    inventory.write_text('{"key":"ok","size":1}\n[]\n', encoding="utf-8")
    with pytest.raises(RuntimeError, match="line 2"):
        list(sbd.load_jsonl(inventory))


def test_url_validation_rejects_credentials_and_http_by_default(tmp_path):
    with pytest.raises(ValueError, match="https"):
        sbd.make_config("http://storage.example.invalid/", tmp_path)
    with pytest.raises(ValueError, match="user information"):
        sbd.make_config("https://user:pass@storage.example.invalid/", tmp_path)


def test_failed_http_is_recorded_without_leaving_final_file(tmp_path, monkeypatch):
    from urllib.error import HTTPError

    obj = sbd.Obj("missing.bin", 2)
    cfg = sbd.make_config("https://storage.example.invalid/", tmp_path, retries=0)

    def fail(*_args, **_kwargs):
        raise HTTPError("https://storage.example.invalid/missing.bin", 404, "missing", {}, None)

    monkeypatch.setattr(sbd, "http_open", fail)
    result = sbd.fetch_object(obj, cfg)
    assert result["status"] == "failed"
    assert not (tmp_path / "missing.bin").exists()


def test_parallel_download_records_each_object(tmp_path, monkeypatch):
    body = b"parallel"
    digest = hashlib.md5(body).hexdigest()
    cfg = sbd.make_config("https://storage.example.invalid/", tmp_path, retries=0)
    monkeypatch.setattr(sbd, "http_open", lambda *args, **kwargs: Response(body))
    manifest = tmp_path / "results.jsonl"
    result = sbd.download_objects(
        [sbd.Obj("a", len(body), digest), sbd.Obj("b", len(body), digest)], cfg, manifest, workers=2
    )
    assert result["downloaded"] == 2
    assert len(manifest.read_text(encoding="utf-8").splitlines()) == 2


def test_interrupted_part_resumes_with_range(tmp_path, monkeypatch):
    body = b"abcdefghij"
    half = len(body) // 2
    obj = sbd.Obj("resumable", len(body), hashlib.md5(body).hexdigest())
    cfg = sbd.make_config("https://storage.example.invalid/", tmp_path, retries=0)

    class Interrupted(Response):
        def __init__(self):
            self.stream = io.BytesIO(body[:half])
            self.headers = {"Content-Length": str(len(body))}
            self.calls = 0

        def read(self, size=-1):
            self.calls += 1
            if self.calls > 1:
                raise ConnectionError("fixture interrupted")
            return self.stream.read(size)

    responses = [Interrupted(), Response(body[half:])]
    responses[1].status = 206
    responses[1].headers = {
        "Content-Length": str(len(body) - half),
        "Content-Range": f"bytes {half}-{len(body) - 1}/{len(body)}",
    }

    def open_response(_url, _timeout, headers=None):
        response = responses.pop(0)
        if response.status == 206:
            assert headers == {"Range": f"bytes={half}-"}
        return response

    monkeypatch.setattr(sbd, "http_open", open_response)
    first = sbd.fetch_object(obj, cfg)
    assert first["status"] == "failed"
    assert (tmp_path / "resumable.part").stat().st_size == half
    second = sbd.fetch_object(obj, cfg)
    assert second["status"] == "downloaded"
    assert (tmp_path / "resumable").read_bytes() == body
