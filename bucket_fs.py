#!/usr/bin/env python3
"""Read-only interactive browser for a SQLite bucket inventory index.

Build first: python3 build_index.py --inventory ./case/inventory-full.jsonl
Run:         python3 bucket_fs.py [--db PATH]

Keys: TAB completes commands and paths, UP/DOWN and history work,
      Ctrl+C, Ctrl+D or 'exit' quit cleanly.
"""
import argparse
import atexit
import os
import shlex
import shutil
import sqlite3
import sys
from pathlib import Path

# The downloader lives next to this file; bucket_fs uses it as a library for "get".
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import selective_bucket_download as sbd

try:
    import readline
except ImportError:  # Windows: pip install pyreadline3
    readline = None

HISTFILE = os.path.expanduser("~/.bucket_fs_history")
HI = "\U0010ffff"  # upper bound for "starts with" range queries
TREE_MAX = 200     # max children shown per directory by tree
COMMANDS = ["cd", "clear", "du", "exit", "ext", "find", "get", "help", "history",
            "largest", "ls", "pwd", "stat", "tree"]
HELP = """\
ls [-lh] [PATH]          List directory (-l long, -h human sizes)
cd [PATH|-|~]            Change directory (.., absolute paths, '-' = previous)
pwd                      Print virtual path
find [PATH] [TEXT]       Find descendant paths; optional substring filter
tree [-L N] [PATH]       Tree view, N levels deep (default 3)
du [-h] [PATH]           Size of each subdirectory plus total
largest [N] [PATH]       N largest objects under PATH (default 20)
ext EXT [PATH]           Objects with extension EXT under PATH
stat PATH                Object or directory metadata
get [PATH...]            Download files/dirs into --out (no PATH = current dir; resumable)
get --all                Download the whole bucket (explicit)
history                  Command history
clear                    Clear screen
help                     This help
exit                     Quit (also Ctrl+D / Ctrl+C)"""


def human(n):
    n = float(n or 0)
    for unit in ("B", "K", "M", "G", "T"):
        if n < 1024:
            return f"{n:.0f}{unit}" if unit == "B" else f"{n:.1f}{unit}"
        n /= 1024
    return f"{n:.1f}P"


def bounds(prefix):
    return prefix, prefix + HI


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


def resolve_dir(db, arg, cwd, cmd):
    p = norm(arg, cwd) if arg is not None else cwd
    if p and not exists_dir(db, p):
        print(f"{cmd}: {p}: no such directory in this snapshot")
        return None
    return p


def entries(db, p):
    """Direct children of p: (name, kind, recursive_objects, bytes)."""
    return db.execute("""
      SELECT name,kind,n,bytes FROM (
        SELECT name,'dir' kind,recursive_objects n,recursive_bytes bytes
          FROM directories WHERE parent=?
        UNION ALL
        SELECT basename,'file',1,COALESCE(size,0)
          FROM objects WHERE parent_dir=? AND is_dir_marker=0
      ) ORDER BY CASE kind WHEN 'dir' THEN 0 ELSE 1 END,name COLLATE NOCASE
    """, (p, p)).fetchall()


def print_columns(names):
    width = shutil.get_terminal_size((80, 20)).columns
    colw = max(len(n) for n in names) + 2
    cols = max(1, width // colw)
    for i in range(0, len(names), cols):
        print("".join(n.ljust(colw) for n in names[i:i + cols]).rstrip())


def ls(db, p, long=False, hum=False):
    rows = entries(db, p)
    if not rows:
        print("(empty in this inventory snapshot)")
        return
    if not long:
        print_columns([name + ("/" if kind == "dir" else "") for name, kind, _, _ in rows])
        return
    for name, kind, n, size in rows:
        sz = human(size) if hum else f"{size:,}"
        print(f"{kind:4} {n:>10,} objects {sz:>12} bytes  {name}{'/' if kind == 'dir' else ''}")


def tree(db, p, max_depth):
    def walk(path, prefix, level):
        rows = entries(db, path)
        hidden = len(rows) - TREE_MAX
        shown = rows[:TREE_MAX]
        for i, (name, kind, n, size) in enumerate(shown):
            last = i == len(shown) - 1 and hidden <= 0
            branch = "`-- " if last else "|-- "
            if kind == "dir":
                print(f"{prefix}{branch}{name}/  ({n:,} obj, {human(size)})")
                if level < max_depth:
                    child = f"{path}/{name}" if path else name
                    walk(child, prefix + ("    " if last else "|   "), level + 1)
            else:
                print(f"{prefix}{branch}{name}  ({human(size)})")
        if hidden > 0:
            print(f"{prefix}`-- ... {hidden:,} more")
    walk(p, "", 1)


def du(db, p, hum):
    fmt = human if hum else (lambda x: f"{x:,}")
    total = file_bytes = 0
    for name, kind, _, size in entries(db, p):
        total += size
        if kind == "dir":
            child = f"{p}/{name}" if p else name
            print(f"{fmt(size):>12}  /{child}/")
        else:
            file_bytes += size
    if file_bytes:
        print(f"{fmt(file_bytes):>12}  (files directly in /{p})")
    print(f"{fmt(total):>12}  total /{p}")


def find(db, p, needle):
    lo, hi = bounds(p + "/" if p else "")
    for (key,) in db.execute("SELECT path FROM directories WHERE path>=? AND path<? ORDER BY path", (lo, hi)):
        if not needle or needle in key:
            print(key + "/")
    for (key,) in db.execute(
        "SELECT key FROM objects WHERE is_dir_marker=0 AND key>=? AND key<? ORDER BY key", (lo, hi)
    ):
        if not needle or needle in key:
            print(key)


def largest(db, p, n):
    lo, hi = bounds(p + "/" if p else "")
    for key, size in db.execute(
        "SELECT key,size FROM objects WHERE is_dir_marker=0 AND key>=? AND key<? ORDER BY size DESC LIMIT ?",
        (lo, hi, n),
    ):
        print(f"{human(size):>8}  {key}")


def ext_search(db, ext, p):
    e = ext.lower().lstrip(".")
    lo, hi = bounds(p + "/" if p else "")
    count = 0
    for (key,) in db.execute(
        "SELECT key FROM objects WHERE is_dir_marker=0 AND lower(extension) IN (?,?) "
        "AND key>=? AND key<? ORDER BY key",
        (e, "." + e, lo, hi),
    ):
        print(key)
        count += 1
    print(f"({count:,} files)")


def stat_path(db, p):
    row = db.execute(
        "SELECT key,size,etag,last_modified,parent_dir,extension FROM objects WHERE key=?", (p,)
    ).fetchone()
    if row:
        key, size, etag, modified, parent, ext = row
        print(f"Type: {'directory marker' if key.endswith('/') else 'object'}")
        print(f"Key: {key}\nSize: {size} bytes ({human(size)})\nLast modified: {modified}\n"
              f"ETag: {etag}\nParent: /{parent}\nExtension: {ext or '(none)'}")
        return
    row = db.execute(
        "SELECT path,depth,direct_objects,direct_bytes,recursive_objects,recursive_bytes "
        "FROM directories WHERE path=?", (p,)
    ).fetchone()
    if row:
        path, depth, dc, dbt, rc, rbt = row
        print(f"Type: inferred directory\nPath: /{path}/\nDepth: {depth}\nDirect objects: {dc:,}\n"
              f"Direct bytes: {dbt:,} ({human(dbt)})\nRecursive objects: {rc:,}\n"
              f"Recursive bytes: {rbt:,} ({human(rbt)})")
    else:
        print(f"stat: {p}: no such path in this snapshot")


def make_completer(db, state):
    def compute(text):
        cwd = state["cwd"]
        if readline.get_begidx() == 0:  # first word: command names
            return [c for c in COMMANDS if c.startswith(text)]
        # Path completion: split text into already-typed head and the partial last segment.
        head_len = len(text) - len(text.rsplit("/", 1)[-1])
        head, base = text[:head_len], text[head_len:]
        base_dir = norm(head.rstrip("/") or "/", cwd) if head else cwd
        lo, hi = bounds(base)
        out = [head + name + "/" for (name,) in db.execute(
            "SELECT name FROM directories WHERE parent=? AND name>=? AND name<? ORDER BY name",
            (base_dir, lo, hi))]
        out += [head + name for (name,) in db.execute(
            "SELECT basename FROM objects WHERE parent_dir=? AND is_dir_marker=0 "
            "AND basename>=? AND basename<? ORDER BY basename",
            (base_dir, lo, hi))]
        return out

    cache = {"matches": []}

    def complete(text, idx):
        try:
            if idx == 0:
                cache["matches"] = compute(text)
            return cache["matches"][idx]
        except Exception:
            return None

    return complete


def _save_history():
    try:
        readline.write_history_file(HISTFILE)
    except OSError:
        pass


def setup_readline(db, state):
    readline.set_completer_delims(" \t")
    if "libedit" in (readline.__doc__ or ""):  # macOS system Python
        readline.parse_and_bind("bind ^I rl_complete")
    else:
        readline.parse_and_bind("tab: complete")
    readline.set_completer(make_completer(db, state))
    try:
        readline.read_history_file(HISTFILE)
    except OSError:
        pass
    readline.set_history_length(1000)
    atexit.register(_save_history)


def objects_for(db, arg, cwd):
    """Objects named by a get argument: an exact file, or everything under a directory."""
    p = norm(arg, cwd)
    rows = []
    row = db.execute(
        "SELECT key,size,etag,last_modified FROM objects WHERE key=? AND is_dir_marker=0", (p,)
    ).fetchone()
    if row:
        rows.append(row)
    if p and exists_dir(db, p):
        lo, hi = bounds(p + "/")
        rows += db.execute(
            "SELECT key,size,etag,last_modified FROM objects WHERE is_dir_marker=0 AND key>=? AND key<?",
            (lo, hi),
        ).fetchall()
    return [sbd.Obj(k, s, e or "", lm or "") for k, s, e, lm in rows]


def cmd_get(db, state, v):
    dl = state["dl"]
    if not v:
        v = ["."]  # bare "get" downloads the current directory
    if v == ["--all"]:
        objs = [sbd.Obj(k, s, e or "", lm or "") for k, s, e, lm in db.execute(
            "SELECT key,size,etag,last_modified FROM objects WHERE is_dir_marker=0")]
    else:
        objs, seen = [], set()
        for arg in v:
            if not norm(arg, state["cwd"]):
                print("get: refusing a whole-bucket download; use 'get --all' to do it on purpose")
                return
            found = objects_for(db, arg, state["cwd"])
            if not found:
                print(f"get: {arg}: no such file or directory in this snapshot")
                return
            for o in found:
                if o.key not in seen:
                    seen.add(o.key)
                    objs.append(o)
    unsized = [o.key for o in objs if o.size is None]
    objs = [o for o in objs if o.size is not None]
    total = sum(o.size for o in objs)
    print(f"get: {len(objs):,} objects, {sbd.human(total)} -> {dl['out']}")
    if unsized:
        print(f"get: skipping {len(unsized):,} objects without size")
    if not objs:
        return
    try:
        cfg = sbd.make_config(dl["base_url"], dl["out"], timeout=dl["timeout"],
                              retries=dl["retries"], allow_http=dl["allow_http"])
        s = sbd.download_objects(objs, cfg, Path(dl["out"]) / "download-results.jsonl", dl["workers"])
    except KeyboardInterrupt:
        print("get: interrupted; run the same get again to resume (.part files are kept)")
        return
    except ValueError as e:
        print(f"get: {e}")
        return
    print(f"get: downloaded {s['downloaded']:,} | skipped {s['skipped-existing']:,} | failed {s['failed']:,}")
    for f in s["failed_items"][:10]:
        print(f"  FAILED {f['key']}: {f.get('error')}")


def run(db, state, a):
    """Execute one command. Returns False when the shell should exit."""
    cmd, *v = a
    cwd = state["cwd"]
    if cmd in ("exit", "quit", "q"):
        return False
    if cmd in ("help", "?"):
        print(HELP)
    elif cmd == "pwd":
        print("/" + cwd)
    elif cmd == "cd":
        if not v or v[0] == "~":
            target = ""
        elif v[0] == "-":
            if state["old"] is None:
                print("cd: OLDPWD not set")
                return True
            target = state["old"]
        else:
            target = norm(v[0], cwd)
        if not exists_dir(db, target):
            print(f"cd: {v[0]}: no such directory in this snapshot")
        else:
            state["old"], state["cwd"] = cwd, target
            if v and v[0] == "-":
                print("/" + target)
    elif cmd == "ls":
        opts = "".join(x[1:] for x in v if x.startswith("-") and len(x) > 1)
        ops = [x for x in v if not (x.startswith("-") and len(x) > 1)]
        p = resolve_dir(db, ops[0] if ops else None, cwd, "ls")
        if p is not None:
            ls(db, p, "l" in opts, "h" in opts)
    elif cmd == "find":
        p = resolve_dir(db, v[0] if v else None, cwd, "find")
        if p is not None:
            find(db, p, v[1] if len(v) > 1 else None)
    elif cmd == "tree":
        depth, ops, it = 3, [], iter(v)
        for x in it:
            if x == "-L":
                depth = int(next(it, ""))
            else:
                ops.append(x)
        p = resolve_dir(db, ops[0] if ops else None, cwd, "tree")
        if p is not None:
            print("/" + p)
            tree(db, p, depth)
    elif cmd == "du":
        ops = [x for x in v if x != "-h"]
        p = resolve_dir(db, ops[0] if ops else None, cwd, "du")
        if p is not None:
            du(db, p, "-h" in v)
    elif cmd == "largest":
        n, ops = 20, v
        if v and v[0].isdigit():
            n, ops = int(v[0]), v[1:]
        p = resolve_dir(db, ops[0] if ops else None, cwd, "largest")
        if p is not None:
            largest(db, p, n)
    elif cmd == "ext":
        if not v:
            print("Usage: ext EXT [PATH]")
        else:
            p = resolve_dir(db, v[1] if len(v) > 1 else None, cwd, "ext")
            if p is not None:
                ext_search(db, v[0], p)
    elif cmd == "stat":
        if not v:
            print("Usage: stat PATH")
        else:
            stat_path(db, norm(v[0], cwd))
    elif cmd == "history":
        if readline is None:
            print("history: not available (no readline)")
        else:
            for i in range(1, readline.get_current_history_length() + 1):
                print(f"{i:5}  {readline.get_history_item(i)}")
    elif cmd == "get":
        cmd_get(db, state, v)
    elif cmd == "clear":
        print("\033[2J\033[H", end="")
    else:
        print(f"{cmd}: command not found (type 'help')")
    return True


def main():
    ap = argparse.ArgumentParser(description="Browse a remote bucket inventory as a virtual filesystem")
    ap.add_argument("--db", default="case/index/inventory.sqlite3")
    ap.add_argument("--base-url", default=sbd.DEFAULT_BASE_URL)
    ap.add_argument("--out", default="bucket-download", help="where get puts files")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--retries", type=int, default=4)
    ap.add_argument("--timeout", type=float, default=45)
    ap.add_argument("--allow-http", action="store_true")
    args = ap.parse_args()
    try:
        db = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
        db.execute("SELECT key FROM objects LIMIT 1")
        db.execute("SELECT path FROM directories LIMIT 1")
    except Exception as e:
        print(f"Cannot open index: {e}\nBuild it first with build_index.py.", file=sys.stderr)
        return 1

    meta = dict(db.execute("SELECT name,value FROM metadata"))
    state = {"cwd": "", "old": None, "dl": {
        "base_url": args.base_url, "out": args.out, "workers": args.workers,
        "retries": args.retries, "timeout": args.timeout, "allow_http": args.allow_http}}
    if readline is not None:
        setup_readline(db, state)
    print("Remote inventory browser (read-only; no network/downloads)")
    print("Source:", meta.get("source_path", "unknown"))
    print("Indexed JSONL lines:", meta.get("line_number", "unknown"))
    print("TAB completes, Ctrl+C / Ctrl+D / 'exit' quits. Type 'help' for commands.")
    try:
        while True:
            try:
                line = input(f"remote:/{state['cwd']}$ ")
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
            try:
                if not run(db, state, a):
                    break
            except (ValueError, IndexError):
                print(f"{a[0]}: bad arguments (type 'help')")
            except sqlite3.Error as e:
                print(f"sqlite error: {e}")
    except KeyboardInterrupt:
        print("\nBye.")
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
