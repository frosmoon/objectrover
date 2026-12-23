#!/usr/bin/env python3
"""Read-only interactive browser for a SQLite bucket inventory index.

Build first: python3 build_index.py --inventory ./case/inventory-full.jsonl
Run:         python3 bucket_fs.py
Commands: ls [-l] [PATH], cd [PATH], pwd, find [PATH] [SUBSTRING],
          stat PATH, help, exit
"""
import argparse
import shlex
import sqlite3
import sys


def norm(p, cwd):
    parts = [] if p.startswith("/") else [x for x in cwd.split("/") if x]
    for x in p.split("/"):
        if x in ("", "."):
            continue
        if x == "..":
            if parts:
                parts.pop()
        else:
            parts.append(x)
    return "/".join(parts)


def exists_dir(db, p):
    return not p or db.execute("SELECT 1 FROM directories WHERE path=?", (p,)).fetchone() is not None


def ls(db, p, long=False):
    if p and not exists_dir(db, p):
        print(f"ls: {p}: no such directory in this snapshot")
        return
    rows = db.execute("""
      SELECT name,kind,n,bytes FROM (
        SELECT name,'dir' kind,recursive_objects n,recursive_bytes bytes
          FROM directories WHERE parent=?
        UNION ALL
        SELECT basename,'file',1,COALESCE(size,0)
          FROM objects WHERE parent_dir=? AND is_dir_marker=0
      ) ORDER BY CASE kind WHEN 'dir' THEN 0 ELSE 1 END,name COLLATE NOCASE
    """, (p, p))
    count = 0
    for name, kind, n, size in rows:
        print(f"{kind:4} {n:>10,} objects {size:>14,} bytes  {name}{'/' if kind == 'dir' else ''}" if long else name + ("/" if kind == "dir" else ""))
        count += 1
    if not count:
        print("(empty in this inventory snapshot)")


def main():
    ap = argparse.ArgumentParser(description="Browse a remote bucket inventory as a virtual filesystem")
    ap.add_argument("--db", default="case/index/inventory.sqlite3")
    args = ap.parse_args()
    try:
        db = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
        db.execute("SELECT key FROM objects LIMIT 1")
        db.execute("SELECT path FROM directories LIMIT 1")
    except Exception as e:
        print(f"Cannot open index: {e}\nBuild it first with build_index.py.", file=sys.stderr)
        return 1

    meta = dict(db.execute("SELECT name,value FROM metadata"))
    cwd = ""
    print("Remote inventory browser (read-only; no network/downloads)")
    print("Source:", meta.get("source_path", "unknown"))
    print("Indexed JSONL lines:", meta.get("line_number", "unknown"))
    print("Type 'help' for commands.")
    try:
        while True:
            try:
                line = input(f"remote:/{cwd}$ " if cwd else "remote:/$ ")
            except EOFError:
                print()
                break
            try:
                a = shlex.split(line)
            except ValueError as e:
                print("Parse error:", e)
                continue
            if not a:
                continue
            cmd, *v = a
            if cmd in ("exit", "quit", "q"):
                break
            if cmd in ("help", "?"):
                print("""ls [-l] [PATH]       List directory
cd [PATH]            Change directory; supports .. and absolute paths
pwd                  Print virtual path
find [PATH] [TEXT]   Find descendant paths; optional substring filter
stat PATH            Show object or directory metadata
exit                 Quit""")
            elif cmd == "pwd":
                print("/" + cwd if cwd else "/")
            elif cmd == "cd":
                dest = norm(v[0], cwd) if v else ""
                if exists_dir(db, dest):
                    cwd = dest
                else:
                    print(f"cd: {v[0]}: no such directory in this snapshot")
            elif cmd == "ls":
                long = "-l" in v
                operands = [x for x in v if x != "-l"]
                ls(db, norm(operands[0], cwd) if operands else cwd, long)
            elif cmd == "find":
                p = norm(v[0], cwd) if v else cwd
                needle = v[1] if len(v) > 1 else None
                if p and not exists_dir(db, p):
                    print(f"find: {p}: no such directory")
                    continue
                prefix = p + "/" if p else ""
                # Fetch by prefix, then enforce a path boundary in Python.
                for (key,) in db.execute(
                    "SELECT path FROM directories WHERE path LIKE ? ORDER BY path",
                    (prefix.replace("%", r"\%").replace("_", r"\_") + "%",)
                ):
                    if key.startswith(prefix) and key != p and (not needle or needle in key):
                        print(key + "/")
                for (key,) in db.execute(
                    "SELECT key FROM objects WHERE is_dir_marker=0 AND key LIKE ? ORDER BY key",
                    (prefix.replace("%", r"\%").replace("_", r"\_") + "%",)
                ):
                    if key.startswith(prefix) and (not needle or needle in key):
                        print(key)
            elif cmd == "stat":
                if not v:
                    print("Usage: stat PATH")
                    continue
                p = norm(v[0], cwd)
                row = db.execute(
                    "SELECT key,size,etag,last_modified,parent_dir,extension FROM objects WHERE key=?",
                    (p,)
                ).fetchone()
                if row:
                    key,size,etag,modified,parent,ext = row
                    print(f"Type: {'directory marker' if key.endswith('/') else 'object'}")
                    print(f"Key: {key}\nSize: {size} bytes\nLast modified: {modified}\nETag: {etag}\nParent: /{parent}\nExtension: {ext or '(none)'}")
                    continue
                row = db.execute(
                    """SELECT path,depth,direct_objects,direct_bytes,recursive_objects,recursive_bytes
                       FROM directories WHERE path=?""", (p,)
                ).fetchone()
                if row:
                    path,depth,dc,dbt,rc,rbt = row
                    print(f"Type: inferred directory\nPath: /{path}/\nDepth: {depth}\nDirect objects: {dc:,}\nDirect bytes: {dbt:,}\nRecursive objects: {rc:,}\nRecursive bytes: {rbt:,}")
                else:
                    print(f"stat: {p}: no such path in this snapshot")
            else:
                print(f"{cmd}: command not found (type 'help')")
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
