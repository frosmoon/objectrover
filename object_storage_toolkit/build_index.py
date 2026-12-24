#!/usr/bin/env python3
"""
Build a resumable, offline directory index from an S3-style inventory.jsonl.

No network requests and no object downloads are performed.

Default input:  case/inventory.jsonl
Default output: case/index/

Outputs:
  inventory.sqlite3  searchable object + directory database
  directories.csv    recursive and direct directory statistics
  extensions.csv     file counts and bytes grouped by extension
  tree.txt           directory-only tree (depth-limited)
  summary.txt        totals and snapshot status

SQLite progress is committed every --batch-size records. If interrupted,
rerun the same command to resume from the last committed byte offset.
"""

from __future__ import annotations

import argparse
import csv
import json
import sqlite3
import sys
from pathlib import Path, PurePosixPath

SCHEMA = """
CREATE TABLE IF NOT EXISTS metadata (
    name TEXT PRIMARY KEY,
    value TEXT NOT NULL
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS objects (
    key TEXT PRIMARY KEY,
    size INTEGER,
    etag TEXT,
    last_modified TEXT,
    parent_dir TEXT NOT NULL,
    basename TEXT NOT NULL,
    extension TEXT NOT NULL,
    is_dir_marker INTEGER NOT NULL
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS directories (
    path TEXT PRIMARY KEY,
    parent TEXT NOT NULL,
    name TEXT NOT NULL,
    depth INTEGER NOT NULL,
    direct_objects INTEGER NOT NULL DEFAULT 0,
    direct_bytes INTEGER NOT NULL DEFAULT 0,
    recursive_objects INTEGER NOT NULL DEFAULT 0,
    recursive_bytes INTEGER NOT NULL DEFAULT 0
) WITHOUT ROWID;

CREATE INDEX IF NOT EXISTS idx_objects_parent ON objects(parent_dir);
CREATE INDEX IF NOT EXISTS idx_objects_extension ON objects(extension);
CREATE INDEX IF NOT EXISTS idx_directories_parent ON directories(parent);
"""


def set_meta(conn: sqlite3.Connection, name: str, value: str) -> None:
    conn.execute(
        "INSERT INTO metadata(name,value) VALUES(?,?) "
        "ON CONFLICT(name) DO UPDATE SET value=excluded.value",
        (name, value),
    )


def get_meta(conn: sqlite3.Connection, name: str) -> str | None:
    row = conn.execute("SELECT value FROM metadata WHERE name=?", (name,)).fetchone()
    return row[0] if row else None


def directory_parts(key: str) -> tuple[list[str], bool]:
    # S3 has object keys, not real directories. Slash-separated prefixes
    # are represented as inferred directories. A trailing slash is a marker.
    marker = key.endswith("/")
    parts = [part for part in key.split("/") if part]
    if not parts:
        raise ValueError(f"empty or slash-only object key: {key!r}")
    return parts, marker


def insert_object(conn: sqlite3.Connection, obj: dict) -> bool:
    key = obj.get("key")
    if not isinstance(key, str) or not key:
        raise ValueError("inventory row has no non-empty string 'key'")

    parts, is_marker = directory_parts(key)
    size = obj.get("size")
    if size is not None:
        size = int(size)
        if size < 0:
            raise ValueError(f"negative object size for {key!r}")

    if is_marker:
        dir_parts = parts
        basename = ""
        parent_dir = "/".join(parts[:-1])
        extension = ""
    else:
        dir_parts = parts[:-1]
        basename = parts[-1]
        parent_dir = "/".join(dir_parts)
        extension = PurePosixPath(basename).suffix.lower()

    cur = conn.execute(
        """INSERT OR IGNORE INTO objects
           (key,size,etag,last_modified,parent_dir,basename,extension,is_dir_marker)
           VALUES(?,?,?,?,?,?,?,?)""",
        (
            key,
            size,
            obj.get("etag", ""),
            obj.get("last_modified", ""),
            parent_dir,
            basename,
            extension,
            int(is_marker),
        ),
    )
    if cur.rowcount == 0:
        return False  # Avoid double-counting duplicate inventory rows.

    # Ensure every implied directory exists, including explicit folder markers.
    paths: list[str] = []
    for i in range(1, len(dir_parts) + 1):
        paths.append("/".join(dir_parts[:i]))
    if is_marker:
        paths.append("/".join(parts))

    for path in paths:
        path_parts = path.split("/")
        parent = "/".join(path_parts[:-1])
        name = path_parts[-1]
        conn.execute(
            """INSERT OR IGNORE INTO directories(path,parent,name,depth)
               VALUES(?,?,?,?)""",
            (path, parent, name, len(path_parts)),
        )

    if not is_marker:
        byte_count = size or 0
        # Recursive totals are incremented for every ancestor.
        for path in paths:
            conn.execute(
                """UPDATE directories
                   SET recursive_objects=recursive_objects+1,
                       recursive_bytes=recursive_bytes+?
                   WHERE path=?""",
                (byte_count, path),
            )
        if parent_dir:
            conn.execute(
                """UPDATE directories
                   SET direct_objects=direct_objects+1,
                       direct_bytes=direct_bytes+?
                   WHERE path=?""",
                (byte_count, parent_dir),
            )

    return True


def open_database(db_path: Path, source: Path, restart: bool) -> sqlite3.Connection:
    if restart:
        for suffix in ("", "-wal", "-shm"):
            Path(str(db_path) + suffix).unlink(missing_ok=True)

    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA cache_size=-64000")
    conn.executescript(SCHEMA)

    stat = source.stat()
    identity = {
        "source_path": str(source.resolve()),
        "source_size": str(stat.st_size),
        "source_mtime_ns": str(stat.st_mtime_ns),
    }

    existing = get_meta(conn, "source_path")
    if existing is None:
        for name, value in identity.items():
            set_meta(conn, name, value)
        set_meta(conn, "byte_offset", "0")
        set_meta(conn, "line_number", "0")
        conn.commit()
    else:
        mismatches = [name for name, value in identity.items() if get_meta(conn, name) != value]
        if mismatches:
            conn.close()
            raise RuntimeError(
                "The source inventory has changed since this database was started "
                f"({', '.join(mismatches)}). Use --restart to rebuild the index."
            )
    return conn


def index_inventory(source: Path, conn: sqlite3.Connection, batch_size: int) -> None:
    offset = int(get_meta(conn, "byte_offset") or "0")
    line_number = int(get_meta(conn, "line_number") or "0")
    processed_this_run = 0
    inserted_this_run = 0

    with source.open("rb") as f:
        f.seek(offset)
        batch_count = 0
        conn.execute("BEGIN")
        while True:
            raw = f.readline()
            if not raw:
                break
            line_number += 1
            try:
                obj = json.loads(raw)
                if not isinstance(obj, dict):
                    raise ValueError("JSON row is not an object")
                inserted = insert_object(conn, obj)
            except Exception as exc:
                conn.rollback()
                raise RuntimeError(
                    f"Invalid inventory record at line {line_number}: {exc}"
                ) from exc

            if inserted:
                inserted_this_run += 1
            processed_this_run += 1
            batch_count += 1
            offset = f.tell()

            if batch_count >= batch_size:
                set_meta(conn, "byte_offset", str(offset))
                set_meta(conn, "line_number", str(line_number))
                conn.commit()
                print(
                    f"[index] committed through line {line_number:,} "
                    f"({processed_this_run:,} rows this run)"
                )
                conn.execute("BEGIN")
                batch_count = 0

        set_meta(conn, "byte_offset", str(offset))
        set_meta(conn, "line_number", str(line_number))
        conn.commit()

    print(
        f"[index] finished: {processed_this_run:,} rows read this run; "
        f"{inserted_this_run:,} new objects indexed; source line {line_number:,}"
    )


def export_csv(conn: sqlite3.Connection, out_dir: Path) -> None:
    with (out_dir / "directories.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "path",
                "parent",
                "name",
                "depth",
                "direct_objects",
                "direct_bytes",
                "recursive_objects",
                "recursive_bytes",
            ]
        )
        cursor = conn.execute(
            """SELECT path,parent,name,depth,direct_objects,direct_bytes,
                      recursive_objects,recursive_bytes
               FROM directories ORDER BY path"""
        )
        writer.writerows(cursor)

    with (out_dir / "extensions.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["extension", "object_count", "total_bytes"])
        cursor = conn.execute(
            """SELECT extension,COUNT(*),COALESCE(SUM(size),0)
               FROM objects WHERE is_dir_marker=0
               GROUP BY extension ORDER BY COUNT(*) DESC, extension"""
        )
        writer.writerows(cursor)


def export_tree(conn: sqlite3.Connection, out_dir: Path, max_depth: int) -> None:
    path = out_dir / "tree.txt"
    with path.open("w", encoding="utf-8") as f:
        f.write(
            f"Directory tree (directories only; maximum depth: {max_depth})\n"
            "Note: directories are inferred from object-key prefixes.\n\n"
        )
        cursor = conn.execute(
            "SELECT path,name,depth FROM directories WHERE depth<=? ORDER BY path",
            (max_depth,),
        )
        for directory, name, depth in cursor:
            f.write("  " * (depth - 1) + name + "/\n")


def export_summary(
    conn: sqlite3.Connection, out_dir: Path, snapshot_status: str, source: Path
) -> None:
    object_count, total_bytes, marker_count = conn.execute(
        """SELECT COUNT(*),COALESCE(SUM(size),0),
                  COALESCE(SUM(is_dir_marker),0)
           FROM objects"""
    ).fetchone()
    directory_count = conn.execute("SELECT COUNT(*) FROM directories").fetchone()[0]
    file_count = object_count - marker_count
    line_number = int(get_meta(conn, "line_number") or "0")
    source_size = source.stat().st_size
    indexed_offset = int(get_meta(conn, "byte_offset") or "0")
    complete_read = indexed_offset == source_size

    with (out_dir / "summary.txt").open("w", encoding="utf-8") as f:
        f.write("OFFLINE BUCKET INVENTORY INDEX\n")
        f.write("==============================\n")
        f.write(f"Snapshot status       : {snapshot_status.upper()}\n")
        f.write(f"Source inventory      : {source}\n")
        f.write(f"Source fully indexed  : {'yes' if complete_read else 'no'}\n")
        f.write(f"JSONL lines indexed   : {line_number:,}\n")
        f.write(f"Objects indexed       : {object_count:,}\n")
        f.write(f"File objects          : {file_count:,}\n")
        f.write(f"Directory markers     : {marker_count:,}\n")
        f.write(f"Inferred directories  : {directory_count:,}\n")
        f.write(f"Total listed bytes    : {total_bytes:,}\n")
        f.write(f"Total listed GiB      : {total_bytes / (1024**3):,.3f}\n")
        f.write("\nNo remote requests or downloads were performed.\n")
        if snapshot_status.lower() != "complete":
            f.write(
                "WARNING: this is a partial snapshot. Missing listing pages/keys "
                "will not appear in this index.\n"
            )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build a resumable offline index from inventory.jsonl"
    )
    parser.add_argument("--inventory", type=Path, default=Path("case/inventory.jsonl"))
    parser.add_argument("--out", type=Path, default=Path("case/index"))
    parser.add_argument("--batch-size", type=int, default=5000)
    parser.add_argument("--tree-max-depth", type=int, default=8)
    parser.add_argument(
        "--snapshot-status",
        choices=("partial", "complete"),
        default="partial",
        help="Label the source snapshot; defaults to partial for safety.",
    )
    parser.add_argument(
        "--restart",
        action="store_true",
        help="Delete the existing SQLite index and rebuild from the first line.",
    )
    args = parser.parse_args()

    source = args.inventory.expanduser().resolve()
    out_dir = args.out.expanduser().resolve()
    if not source.is_file():
        parser.error(f"inventory file not found: {source}")
    if args.batch_size < 1:
        parser.error("--batch-size must be at least 1")
    if args.tree_max_depth < 1:
        parser.error("--tree-max-depth must be at least 1")

    out_dir.mkdir(parents=True, exist_ok=True)
    db_path = out_dir / "inventory.sqlite3"

    try:
        conn = open_database(db_path, source, args.restart)
        try:
            index_inventory(source, conn, args.batch_size)
            export_csv(conn, out_dir)
            export_tree(conn, out_dir, args.tree_max_depth)
            export_summary(conn, out_dir, args.snapshot_status, source)
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            conn.close()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    print("\nGenerated:")
    for name in (
        "inventory.sqlite3",
        "directories.csv",
        "extensions.csv",
        "tree.txt",
        "summary.txt",
    ):
        print(f"  {out_dir / name}")
    print("No files were downloaded.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
