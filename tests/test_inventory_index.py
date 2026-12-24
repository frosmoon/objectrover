import json
import threading

import pytest

from object_storage_toolkit import build_index
from object_storage_toolkit import selective_bucket_download as sbd


@pytest.fixture
def database(tmp_path):
    source = tmp_path / "inventory.jsonl"
    rows = [
        {"key": "docs/readme.txt", "size": 4, "etag": "e"},
        {"key": "docs/empty", "size": 0},
        {"key": "docs/", "size": 0},
        {"key": "docs/readme.txt", "size": 4},
    ]
    source.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    conn = build_index.open_database(tmp_path / "index.sqlite3", source, False)
    build_index.index_inventory(source, conn, batch_size=2)
    yield conn, source
    conn.close()


def test_index_counts_duplicates_markers_and_directories(database):
    conn, _ = database
    assert conn.execute("select count(*) from objects").fetchone()[0] == 3
    assert conn.execute(
        "select direct_objects, recursive_bytes from directories where path='docs'"
    ).fetchone() == (2, 4)


def test_malformed_inventory_has_line_number(tmp_path):
    source = tmp_path / "broken.jsonl"
    source.write_text('{"key": "ok"}\nnot-json\n', encoding="utf-8")
    conn = build_index.open_database(tmp_path / "db.sqlite3", source, False)
    try:
        with pytest.raises(RuntimeError, match="line 2"):
            build_index.index_inventory(source, conn, batch_size=10)
    finally:
        conn.close()


def test_restart_refuses_changed_source_without_flag(database):
    _, source = database
    source.write_text('{"key":"changed","size":1}\n', encoding="utf-8")
    with pytest.raises(RuntimeError, match="source inventory has changed"):
        build_index.open_database(source.parent / "index.sqlite3", source, False)


def test_empty_inventory_exports_empty_index(tmp_path):
    source = tmp_path / "empty.jsonl"
    source.write_bytes(b"")
    conn = build_index.open_database(tmp_path / "empty.sqlite3", source, False)
    try:
        build_index.index_inventory(source, conn, batch_size=10)
        assert conn.execute("select count(*) from objects").fetchone()[0] == 0
        assert conn.execute("select count(*) from directories").fetchone()[0] == 0
    finally:
        conn.close()


def test_selection_uses_path_boundaries_and_filters():
    objects = [sbd.Obj("foo/a.txt", 2), sbd.Obj("foobar/b.txt", 3), sbd.Obj("foo/c.bin", 4)]
    selector = sbd.Selector(["foo"], False, ["*.txt"], [])
    chosen, unsized, markers = sbd.plan(objects, selector)
    assert [obj.key for obj in chosen] == ["foo/a.txt"]
    assert not unsized and markers == 0
    assert selector.unmatched() == []


def test_inventory_builder_follows_pages_and_commits(tmp_path, monkeypatch):
    pages = [([sbd.Obj("one", 1)], True, "one"), ([sbd.Obj("two", 2)], False, None)]
    monkeypatch.setattr(sbd, "list_page", lambda *_args: pages.pop(0))
    output = tmp_path / "inventory.jsonl"
    result = sbd.build_inventory(
        "https://storage.example.invalid/",
        output,
        timeout=2,
        retries=0,
        delay=0,
        stop=threading.Event(),
    )
    assert [obj.key for obj in result] == ["one", "two"]
    assert len(output.read_text(encoding="utf-8").splitlines()) == 2
