import pydoc
import sqlite3

import pytest

from object_storage_toolkit import bucket_fs


def test_virtual_path_and_read_only_listing(tmp_path, capsys, monkeypatch):
    db_path = tmp_path / "inventory.sqlite3"
    db = sqlite3.connect(db_path)
    db.executescript("""
        CREATE TABLE objects(key TEXT, size INTEGER, etag TEXT, last_modified TEXT,
          parent_dir TEXT, basename TEXT, extension TEXT, is_dir_marker INTEGER);
        CREATE TABLE directories(path TEXT, parent TEXT, name TEXT, depth INTEGER,
          direct_objects INTEGER, direct_bytes INTEGER, recursive_objects INTEGER,
          recursive_bytes INTEGER);
    """)
    db.execute(
        "insert into objects values(?,?,?,?,?,?,?,?)",
        ("docs/a.txt", 3, "", "", "docs", "a.txt", ".txt", 0),
    )
    db.execute(
        "insert into directories values(?,?,?,?,?,?,?,?)", ("docs", "", "docs", 1, 1, 3, 1, 3)
    )
    db.commit()
    assert bucket_fs.norm("../../docs/./a.txt", "docs/sub") == "docs/a.txt"
    assert bucket_fs.exists_dir(db, "docs")
    state = {"cwd": "", "old": None, "dl": {"out": str(tmp_path / "downloads")}}
    (tmp_path / "downloads" / "docs").mkdir(parents=True)
    (tmp_path / "downloads" / "docs" / "a.txt").write_text(
        "alpha beta\nsecond line\n", encoding="utf-8"
    )
    monkeypatch.setattr(
        bucket_fs,
        "_ensure_local",
        lambda _db, _state, key, _auto=False: tmp_path / "downloads" / key,
    )
    monkeypatch.setattr(pydoc, "pager", lambda _text: None)
    assert bucket_fs.run(db, state, ["pwd"])
    bucket_fs.run(db, state, ["ls", "docs"])
    bucket_fs.run(db, state, ["ls", "docs/a.txt"])
    bucket_fs.run(db, state, ["ls", "docs/a.txt"])
    bucket_fs.run(db, state, ["ls", "docs/missing.txt"])
    bucket_fs.run(db, state, ["stat", "docs/a.txt"])
    for command in (
        ["cd", "docs"],
        ["pwd"],
        ["cd", ".."],
        ["tree"],
        ["find", "docs"],
        ["du", "-a", "docs"],
        ["largest", "docs"],
        ["ext", "txt", "docs"],
        ["cat", "docs/a.txt"],
        ["head", "docs/a.txt"],
        ["tail", "docs/a.txt"],
        ["wc", "docs/a.txt"],
        ["file", "docs/a.txt"],
        ["grep", "alpha", "docs/a.txt"],
        ["sha256sum", "docs/a.txt"],
        ["strings", "docs/a.txt"],
        ["less", "docs/a.txt"],
        ["history"],
        ["clear"],
        ["help"],
    ):
        assert bucket_fs.run(db, state, command)
    out = capsys.readouterr().out
    assert "/" in out and "a.txt" in out and "Type: object" in out
    assert "no such directory in this snapshot" in out
    assert not bucket_fs.run(db, state, ["exit"])
    db.close()


def test_content_decoding_limits_and_download_confirmation(tmp_path, monkeypatch, capsys):
    db = sqlite3.connect(":memory:")
    db.execute("create table objects(key text, is_dir_marker integer)")
    db.execute("insert into objects values('empty.txt', 0)")
    out = tmp_path / "downloads"
    state = {"dl": {"out": str(out)}}
    empty = tmp_path / "empty"
    empty.write_bytes(b"")
    assert bucket_fs._read_text(empty) == ""
    invalid = tmp_path / "invalid.txt"
    invalid.write_bytes(b"\xff")
    with pytest.raises(ValueError, match="UTF-8"):
        bucket_fs._read_text(invalid)
    binary = tmp_path / "binary.bin"
    binary.write_bytes(b"\x00\x01")
    with pytest.raises(ValueError, match="binary"):
        bucket_fs._read_text(binary)
    large = tmp_path / "large.txt"
    large.write_bytes(b"1234")
    with pytest.raises(ValueError, match="limit"):
        bucket_fs._read_text(large, limit=3)

    monkeypatch.setattr("builtins.input", lambda _prompt: "no")
    assert bucket_fs._ensure_local(db, state, "empty.txt") is None
    assert not (out / "empty.txt").exists()
    monkeypatch.setattr(
        "builtins.input", lambda _prompt: (_ for _ in ()).throw(AssertionError("prompted"))
    )

    def write_empty(*_args):
        out.mkdir(parents=True, exist_ok=True)
        (out / "empty.txt").write_bytes(b"")

    monkeypatch.setattr(bucket_fs, "cmd_get", write_empty)
    assert bucket_fs._ensure_local(db, state, "empty.txt", auto_yes=True) == out / "empty.txt"
    assert "Cancelled." in capsys.readouterr().out
    db.close()


def test_nested_virtual_path_resolution_is_repeatable():
    path = "icons/carbon/assets/carbon"
    for _ in range(10):
        assert bucket_fs.norm(path, "") == path
        assert bucket_fs.norm("/" + path + "/", "elsewhere") == path
