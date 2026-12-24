#!/usr/bin/env python3
"""Read-only interactive browser for a SQLite bucket inventory index.

Build first: python3 build_index.py --inventory ./case/inventory-full.jsonl
Run:         python3 bucket_fs.py [--db PATH]

Keys: TAB completes commands and paths, UP/DOWN and history work,
      Ctrl+C, Ctrl+D or 'exit' quit cleanly.
"""

import argparse
import atexit
import hashlib
import mimetypes
import re
import shlex
import shutil
import sqlite3
import sys
from collections import deque
from pathlib import Path

from . import selective_bucket_download as sbd

try:
    import readline
except ImportError:  # Windows: pip install pyreadline3
    readline = None

HISTFILE = Path.home() / ".bucket_fs_history"
HI = "\U0010ffff"  # upper bound for "starts with" range queries
TREE_MAX = 200  # max children shown per directory by tree
COMMANDS = [
    "cat",
    "cd",
    "clear",
    "du",
    "exit",
    "ext",
    "file",
    "find",
    "get",
    "grep",
    "head",
    "help",
    "history",
    "largest",
    "less",
    "ls",
    "pwd",
    "sha256sum",
    "stat",
    "strings",
    "tail",
    "tree",
    "wc",
]
HELP = """\
ls [-lh] [PATH]          List directory (-l long, -h human sizes)
cd [PATH|-|~]            Change directory (.., absolute paths, '-' = previous)
pwd                      Print virtual path
find [PATH] [TEXT]       Find descendant paths; optional substring filter
tree [-L N] [PATH]       Tree view, N levels deep (default 3)
du [-ahs] [-d N] [PATH]  Disk usage: -a files, -s summary, -d max depth
largest [N] [PATH]       N largest objects under PATH (default 20)
ext EXT [PATH]           Objects with extension EXT under PATH
stat PATH                Object or directory metadata
get [PATH...]            Download files/dirs into --out (no PATH = current dir; resumable)
get --all                Download the whole bucket (explicit)
cat [-n|-b] [-s] PATH... [-y]  Print text files; -y auto-downloads missing files
head [-n N] PATH... [-y]       First N lines (default 10)
tail [-n N] PATH... [-y]       Last N lines (default 10)
wc [-lwc] PATH... [-y]          Count lines, words, bytes
file PATH... [-y]                Identify file types using content and metadata
grep [-EinFclr] PATTERN PATH... [-y]  Search text files; -r enables directory recursion
sha256sum PATH... [-y]             SHA-256 checksums
strings [-n N] PATH... [-y]         Extract printable strings (default min length 4)
less PATH [-y]                     Page through a text file using the system pager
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
    return (
        not p or db.execute("SELECT 1 FROM directories WHERE path=?", (p,)).fetchone() is not None
    )


def resolve_dir(db, arg, cwd, cmd):
    p = norm(arg, cwd) if arg is not None else cwd
    if p and not exists_dir(db, p):
        print(f"{cmd}: {p}: no such directory in this snapshot")
        return None
    return p


def entries(db, p):
    """Direct children of p: (name, kind, recursive_objects, bytes)."""
    return db.execute(
        """
      SELECT name,kind,n,bytes FROM (
        SELECT name,'dir' kind,recursive_objects n,recursive_bytes bytes
          FROM directories WHERE parent=?
        UNION ALL
        SELECT basename,'file',1,COALESCE(size,0)
          FROM objects WHERE parent_dir=? AND is_dir_marker=0
      ) ORDER BY CASE kind WHEN 'dir' THEN 0 ELSE 1 END,name COLLATE NOCASE
    """,
        (p, p),
    ).fetchall()


def print_columns(names):
    width = shutil.get_terminal_size((80, 20)).columns
    colw = max(len(n) for n in names) + 2
    cols = max(1, width // colw)
    for i in range(0, len(names), cols):
        print("".join(n.ljust(colw) for n in names[i : i + cols]).rstrip())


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


def du(db, p, human_sizes=False, all_files=False, summary=False, max_depth=1):
    """Inventory-based disk usage. No remote object contents are fetched."""
    fmt = human if human_sizes else (lambda x: f"{x:,}")
    root = p
    if summary:
        row = (
            db.execute("SELECT recursive_bytes FROM directories WHERE path=?", (root,)).fetchone()
            if root
            else None
        )
        if row:
            total = row[0] or 0
        elif root:
            total = sum(
                (r[0] or 0)
                for r in db.execute(
                    "SELECT size FROM objects WHERE parent_dir=? AND is_dir_marker=0", (root,)
                )
            )
        else:
            total = db.execute(
                "SELECT COALESCE(SUM(size),0) FROM objects WHERE is_dir_marker=0"
            ).fetchone()[0]
        display_path = f"/{root}/" if root else "/"
        print(f"{fmt(total):>12}  {display_path}")
        return

    def walk(path, depth):
        # Print direct files only with -a; directory sizes are recursive totals from the index.
        rows = entries(db, path)
        for name, kind, _, size in rows:
            child = f"{path}/{name}" if path else name
            if kind == "dir":
                print(f"{fmt(size):>12}  /{child}/")
                if depth < max_depth:
                    walk(child, depth + 1)
            elif all_files:
                print(f"{fmt(size):>12}  /{child}")

    walk(root, 1)
    if root:
        row = db.execute("SELECT recursive_bytes FROM directories WHERE path=?", (root,)).fetchone()
        total = row[0] if row else 0
    else:
        total = db.execute(
            "SELECT COALESCE(SUM(size),0) FROM objects WHERE is_dir_marker=0"
        ).fetchone()[0]
    print(f"{fmt(total or 0):>12}  total /{root}")


def find(db, p, needle):
    lo, hi = bounds(p + "/" if p else "")
    for (key,) in db.execute(
        "SELECT path FROM directories WHERE path>=? AND path<? ORDER BY path", (lo, hi)
    ):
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
        "SELECT key,size FROM objects WHERE is_dir_marker=0 AND key>=? AND key<? "
        "ORDER BY size DESC LIMIT ?",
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
        print(
            f"Key: {key}\nSize: {size} bytes ({human(size)})\nLast modified: {modified}\n"
            f"ETag: {etag}\nParent: /{parent}\nExtension: {ext or '(none)'}"
        )
        return
    row = db.execute(
        "SELECT path,depth,direct_objects,direct_bytes,recursive_objects,recursive_bytes "
        "FROM directories WHERE path=?",
        (p,),
    ).fetchone()
    if row:
        path, depth, dc, dbt, rc, rbt = row
        print(
            f"Type: inferred directory\nPath: /{path}/\nDepth: {depth}\nDirect objects: {dc:,}\n"
            f"Direct bytes: {dbt:,} ({human(dbt)})\nRecursive objects: {rc:,}\n"
            f"Recursive bytes: {rbt:,} ({human(rbt)})"
        )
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
        out = [
            head + name + "/"
            for (name,) in db.execute(
                "SELECT name FROM directories WHERE parent=? AND name>=? AND name<? ORDER BY name",
                (base_dir, lo, hi),
            )
        ]
        out += [
            head + name
            for (name,) in db.execute(
                "SELECT basename FROM objects WHERE parent_dir=? AND is_dir_marker=0 "
                "AND basename>=? AND basename<? ORDER BY basename",
                (base_dir, lo, hi),
            )
        ]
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
        readline.write_history_file(str(HISTFILE))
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
        readline.read_history_file(str(HISTFILE))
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
            "SELECT key,size,etag,last_modified FROM objects WHERE is_dir_marker=0 "
            "AND key>=? AND key<?",
            (lo, hi),
        ).fetchall()
    return [sbd.Obj(k, s, e or "", lm or "") for k, s, e, lm in rows]


def cmd_get(db, state, v):
    dl = state["dl"]
    if not v:
        v = ["."]  # bare "get" downloads the current directory
    if v == ["--all"]:
        objs = [
            sbd.Obj(k, s, e or "", lm or "")
            for k, s, e, lm in db.execute(
                "SELECT key,size,etag,last_modified FROM objects WHERE is_dir_marker=0"
            )
        ]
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
        cfg = sbd.make_config(
            dl["base_url"],
            dl["out"],
            timeout=dl["timeout"],
            retries=dl["retries"],
            allow_http=dl["allow_http"],
            insecure=dl.get("insecure", False),
        )
        s = sbd.download_objects(
            objs, cfg, Path(dl["out"]) / "download-results.jsonl", dl["workers"]
        )
    except KeyboardInterrupt:
        print("get: interrupted; run the same get again to resume (.part files are kept)")
        return
    except ValueError as e:
        print(f"get: {e}")
        return
    print(
        f"get: downloaded {s['downloaded']:,} | skipped {s['skipped-existing']:,} "
        f"| failed {s['failed']:,}"
    )
    for f in s["failed_items"][:10]:
        print(f"  FAILED {f['key']}: {f.get('error')}")


# Content commands deliberately operate on downloaded copies only. They never execute objects.
TEXT_LIMIT = 16 * 1024 * 1024


def _local_object_path(state, key):
    root = Path(state["dl"]["out"]).expanduser().resolve()
    target = (root / key).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        raise ValueError("refusing a path outside the downloads directory")
    return target


def _ensure_local(db, state, key, auto_yes=False):
    row = db.execute("SELECT 1 FROM objects WHERE key=? AND is_dir_marker=0", (key,)).fetchone()
    if row is None:
        print(f"{key}: not a file in this inventory snapshot")
        return None
    try:
        local = _local_object_path(state, key)
    except ValueError as exc:
        print(f"{key}: {exc}")
        return None
    if local.is_file():
        return local
    if not auto_yes:
        try:
            answer = input(f"{key} is not downloaded. Download it? [y/N]: ")
        except (EOFError, KeyboardInterrupt):
            print("\nCancelled.")
            return None
        if answer.strip().lower() not in ("y", "yes"):
            print("Cancelled.")
            return None
    print(f"Downloading {key} ...")
    cmd_get(db, state, [key])
    if not local.is_file():
        print(f"{key}: download did not produce the expected local file")
        return None
    return local


def _resolve_files(db, arg, cwd, recursive=False):
    """Resolve an inventory file or directory to object keys."""
    path = norm(arg, cwd)
    row = db.execute("SELECT key FROM objects WHERE key=? AND is_dir_marker=0", (path,)).fetchone()
    if row:
        return [path]
    if not exists_dir(db, path):
        return []
    if recursive:
        lo, hi = bounds(path + "/" if path else "")
        return [
            r[0]
            for r in db.execute(
                "SELECT key FROM objects WHERE is_dir_marker=0 AND key>=? AND key<? ORDER BY key",
                (lo, hi),
            )
        ]
    return [
        r[0]
        for r in db.execute(
            "SELECT key FROM objects WHERE is_dir_marker=0 AND parent_dir=? ORDER BY key", (path,)
        )
    ]


def _read_text(path, limit=TEXT_LIMIT):
    size = path.stat().st_size
    if size > limit:
        raise ValueError(f"file is {human(size)}; text operation limit is {human(limit)}")
    data = path.read_bytes()
    if b"\x00" in data:
        raise ValueError("binary content detected")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("not valid UTF-8 text") from exc


def _parse_file_args(args):
    auto_yes = "-y" in args
    return [x for x in args if x != "-y"], auto_yes


def cmd_cat(db, state, args):
    """Print one or more downloaded text objects; supports common cat flags."""
    opts = {"n": False, "b": False, "s": False}
    paths, auto_yes = [], "-y" in args
    for arg in args:
        if arg == "-y":
            continue
        if arg.startswith("-") and arg != "-":
            for flag in arg[1:]:
                if flag in opts:
                    opts[flag] = True
                elif flag in ("A", "v"):
                    print(f"cat: -{flag} is not implemented")
                    return
                else:
                    print(f"cat: unsupported option -{flag}")
                    return
        else:
            paths.append(arg)
    if not paths:
        print("Usage: cat [-n|-b] [-s] PATH... [-y]")
        return
    line_no = 0
    for arg in paths:
        key = norm(arg, state["cwd"])
        local = _ensure_local(db, state, key, auto_yes)
        if local is None:
            continue
        try:
            text = _read_text(local, 1024 * 1024)
        except (OSError, ValueError) as exc:
            print(f"cat: {key}: {exc}")
            continue
        blank = False
        for line in text.splitlines(keepends=True):
            is_blank = not line.strip()
            if opts["s"] and is_blank and blank:
                continue
            if opts["b"]:
                if not is_blank:
                    line_no += 1
                    print(f"{line_no:6}\t", end="")
            elif opts["n"]:
                line_no += 1
                print(f"{line_no:6}\t", end="")
            sys.stdout.write(line)
            if line and not line.endswith("\n"):
                print()
            blank = is_blank


def _line_command(db, state, cmd, args):
    n, paths, auto_yes = 10, [], "-y" in args
    i = 0
    while i < len(args):
        x = args[i]
        if x == "-y":
            i += 1
        elif x in ("-n", "--lines"):
            if i + 1 >= len(args):
                print(f"{cmd}: -n requires a number")
                return
            n = int(args[i + 1])
            i += 2
        elif x.startswith("-") and x[1:].isdigit():
            n = int(x[1:])
            i += 1
        elif x.startswith("-"):
            print(f"{cmd}: unsupported option {x}")
            return
        else:
            paths.append(x)
            i += 1
    if n < 0 or not paths:
        print(f"Usage: {cmd} [-n N] PATH... [-y]")
        return
    for arg in paths:
        key = norm(arg, state["cwd"])
        local = _ensure_local(db, state, key, auto_yes)
        if local is None:
            continue
        try:
            with local.open("rb") as probe:
                if b"\x00" in probe.read(8192):
                    raise ValueError("binary content detected")
            with local.open("r", encoding="utf-8-sig", newline="") as fh:
                if cmd == "head":
                    for _, line in zip(range(n), fh):
                        sys.stdout.write(line)
                else:
                    for line in deque(fh, maxlen=n):
                        sys.stdout.write(line)
        except (UnicodeDecodeError, ValueError) as exc:
            print(f"{cmd}: {key}: {exc if isinstance(exc, ValueError) else 'not valid UTF-8 text'}")
        except OSError as exc:
            print(f"{cmd}: {key}: {exc}")


def cmd_wc(db, state, args):
    opts, auto_yes = _parse_file_args(args)
    modes = {"l": "lines", "w": "words", "c": "bytes"}
    selected = set("lwc")
    paths = []
    for x in opts:
        if x.startswith("-") and x != "-":
            selected = set(x[1:])
            if not selected or not selected <= set(modes):
                print("wc: supported options are -l, -w, -c (combinable)")
                return
        else:
            paths.append(x)
    if not paths:
        print("Usage: wc [-lwc] PATH... [-y]")
        return
    totals = [0, 0, 0]
    successful = 0
    for arg in paths:
        key = norm(arg, state["cwd"])
        local = _ensure_local(db, state, key, auto_yes)
        if local is None:
            continue
        lines = words = byte_count = 0
        carry = b""
        try:
            with local.open("rb") as fh:
                for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                    byte_count += len(chunk)
                    lines += chunk.count(b"\n")
                    parts = (carry + chunk).split()
                    if (carry + chunk) and not (carry + chunk)[-1:].isspace():
                        carry = parts.pop() if parts else carry + chunk
                    else:
                        carry = b""
                    words += len(parts)
                if carry:
                    words += 1
        except OSError as exc:
            print(f"wc: {key}: {exc}")
            continue
        values = [lines, words, byte_count]
        totals = [a + b for a, b in zip(totals, values)]
        successful += 1
        print(" ".join(f"{values[i]:8,}" for i, k in enumerate("lwc") if k in selected) + f" {key}")
    if successful > 1:
        print(" ".join(f"{totals[i]:8,}" for i, k in enumerate("lwc") if k in selected) + " total")


def _identify_file(path, key):
    with path.open("rb") as fh:
        sample = fh.read(8192)
    signatures = [
        (b"\x7fELF", "ELF executable"),
        (b"MZ", "DOS/Windows executable"),
        (b"PK\x03\x04", "ZIP archive"),
        (b"\x1f\x8b", "gzip compressed data"),
        (b"%PDF-", "PDF document"),
        (b"\x89PNG\r\n\x1a\n", "PNG image"),
        (b"GIF87a", "GIF image"),
        (b"GIF89a", "GIF image"),
        (b"\xff\xd8\xff", "JPEG image"),
        (b"SQLite format 3\x00", "SQLite database"),
    ]
    for sig, label in signatures:
        if sample.startswith(sig):
            return label
    if b"\x00" not in sample:
        try:
            sample.decode("utf-8")
            return "UTF-8 text"
        except UnicodeDecodeError:
            pass
    guessed, _ = mimetypes.guess_type(key)
    return guessed or "data"


def cmd_file(db, state, args):
    paths, auto_yes = _parse_file_args(args)
    if not paths:
        print("Usage: file PATH... [-y]")
        return
    for arg in paths:
        key = norm(arg, state["cwd"])
        local = _ensure_local(db, state, key, auto_yes)
        if local is None:
            continue
        try:
            print(f"{key}: {_identify_file(local, key)}")
        except OSError as exc:
            print(f"file: {key}: {exc}")


def cmd_sha256sum(db, state, args):
    paths, auto_yes = _parse_file_args(args)
    if not paths:
        print("Usage: sha256sum PATH... [-y]")
        return
    for arg in paths:
        key = norm(arg, state["cwd"])
        local = _ensure_local(db, state, key, auto_yes)
        if local is None:
            continue
        digest = hashlib.sha256()
        try:
            with local.open("rb") as fh:
                for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                    digest.update(chunk)
            print(f"{digest.hexdigest()}  {key}")
        except OSError as exc:
            print(f"sha256sum: {key}: {exc}")


def cmd_strings(db, state, args):
    opts, auto_yes = _parse_file_args(args)
    min_len, paths = 4, []
    i = 0
    while i < len(opts):
        if opts[i] == "-n" and i + 1 < len(opts):
            min_len = int(opts[i + 1])
            i += 2
        elif opts[i].startswith("-"):
            print(f"strings: unsupported option {opts[i]}")
            return
        else:
            paths.append(opts[i])
            i += 1
    if min_len < 1 or not paths:
        print("Usage: strings [-n N] PATH... [-y]")
        return
    printable = re.compile(rb"[ -~]+")
    for arg in paths:
        key = norm(arg, state["cwd"])
        local = _ensure_local(db, state, key, auto_yes)
        if local is None:
            continue
        carry = b""
        try:
            with local.open("rb") as fh:
                while True:
                    chunk = fh.read(1024 * 1024)
                    data = carry + chunk
                    matches = list(printable.finditer(data))
                    carry = b""
                    for match in matches:
                        value = match.group()
                        if chunk and match.end() == len(data):
                            carry = value
                        elif len(value) >= min_len:
                            print(value.decode("ascii", errors="replace"))
                    if not chunk:
                        break
                if len(carry) >= min_len:
                    print(carry.decode("ascii", errors="replace"))
        except OSError as exc:
            print(f"strings: {key}: {exc}")


def cmd_grep(db, state, args):
    ignore_case = count_only = names_only = line_numbers = fixed = recursive = False
    auto_yes = "-y" in args
    tokens = [x for x in args if x != "-y"]
    paths, pattern_text, i = [], None, 0
    while i < len(tokens):
        x = tokens[i]
        if x.startswith("-") and x != "-":
            for flag in x[1:]:
                if flag == "i":
                    ignore_case = True
                elif flag == "n":
                    line_numbers = True
                elif flag == "c":
                    count_only = True
                elif flag == "l":
                    names_only = True
                elif flag == "F":
                    fixed = True
                elif flag in ("E",):
                    pass
                elif flag == "r":
                    recursive = True
                else:
                    print(f"grep: unsupported option -{flag}")
                    return
            i += 1
        else:
            pattern_text = x
            i += 1
            break
    if pattern_text is None or i >= len(tokens):
        print("Usage: grep [-EinFclr] PATTERN PATH... [-y]")
        return
    paths = tokens[i:]
    try:
        flags = re.IGNORECASE if ignore_case else 0
        pattern = re.compile(re.escape(pattern_text) if fixed else pattern_text, flags)
    except re.error as exc:
        print(f"grep: invalid pattern: {exc}")
        return
    for arg in paths:
        keys = _resolve_files(db, arg, state["cwd"], recursive=recursive)
        if not keys:
            print(f"grep: {arg}: no matching file or directory")
            continue
        if exists_dir(db, norm(arg, state["cwd"])) and not recursive:
            print(f"grep: {arg}: is a directory (use -r)")
            continue
        for key in keys:
            local = _ensure_local(db, state, key, auto_yes)
            if local is None:
                continue
            found, count = False, 0
            try:
                with local.open("r", encoding="utf-8-sig", errors="strict") as fh:
                    for number, line in enumerate(fh, 1):
                        if "\x00" in line:
                            raise ValueError("binary content")
                        if pattern.search(line):
                            found = True
                            count += 1
                            if not count_only and not names_only:
                                prefix = f"{key}:" if len(keys) > 1 or len(paths) > 1 else ""
                                if line_numbers:
                                    prefix += f"{number}:"
                                print(prefix + line.rstrip("\n"))
                if names_only and found:
                    print(key)
                elif count_only:
                    print(f"{key}:{count}")
            except (UnicodeDecodeError, ValueError):
                print(f"grep: {key}: binary or non-UTF-8 file; skipped")
            except OSError as exc:
                print(f"grep: {key}: {exc}")


def cmd_less(db, state, args):
    paths, auto_yes = _parse_file_args(args)
    if len(paths) != 1:
        print("Usage: less PATH [-y]")
        return
    key = norm(paths[0], state["cwd"])
    local = _ensure_local(db, state, key, auto_yes)
    if local is None:
        return
    try:
        text = _read_text(local)
        import pydoc

        pydoc.pager(text)
    except (OSError, ValueError) as exc:
        print(f"less: {key}: {exc}")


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
        arg = ops[0] if ops else None
        p = norm(arg, cwd) if arg is not None else cwd
        row = (
            db.execute(
                "SELECT key,size FROM objects WHERE key=? AND is_dir_marker=0", (p,)
            ).fetchone()
            if arg is not None
            else None
        )
        if row:
            key, size = row
            name = key.rsplit("/", 1)[-1]
            if "l" in opts:
                amount = human(size) if "h" in opts else f"{size or 0:,}"
                print(f"file  {1:>10,} objects {amount:>12} bytes  {name}")
            else:
                print(name)
        else:
            p = resolve_dir(db, arg, cwd, "ls")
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
        human_sizes = "-h" in v
        all_files = "-a" in v
        summary = "-s" in v
        depth, ops, i = 1, [], 0
        while i < len(v):
            if v[i] == "-d" and i + 1 < len(v):
                depth = int(v[i + 1])
                i += 2
            elif v[i].startswith("-") and not v[i].startswith("--"):
                flags = v[i][1:]
                if not flags or any(flag not in "has" for flag in flags):
                    print(f"du: unsupported option {v[i]}")
                    return True
                human_sizes = human_sizes or "h" in flags
                all_files = all_files or "a" in flags
                summary = summary or "s" in flags
                i += 1
            elif v[i].startswith("--"):
                print(f"du: unsupported option {v[i]}")
                return True
            else:
                ops.append(v[i])
                i += 1
        if depth < 1:
            print("du: depth must be >= 1")
        else:
            p = resolve_dir(db, ops[0] if ops else None, cwd, "du")
            if p is not None:
                du(db, p, human_sizes, all_files, summary, depth)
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
    elif cmd == "cat":
        cmd_cat(db, state, v)
    elif cmd in ("head", "tail"):
        _line_command(db, state, cmd, v)
    elif cmd == "wc":
        cmd_wc(db, state, v)
    elif cmd == "file":
        cmd_file(db, state, v)
    elif cmd == "grep":
        cmd_grep(db, state, v)
    elif cmd == "sha256sum":
        cmd_sha256sum(db, state, v)
    elif cmd == "strings":
        cmd_strings(db, state, v)
    elif cmd == "less":
        cmd_less(db, state, v)
    elif cmd == "clear":
        print("\033[2J\033[H", end="")
    else:
        print(f"{cmd}: command not found (type 'help')")
    return True


def main():
    ap = argparse.ArgumentParser(description="Browse an indexed inventory or a live bucket listing")
    ap.add_argument("--db", default="case/index/inventory.sqlite3")
    ap.add_argument("--host", help="browse a bucket live using its S3-compatible listing endpoint")
    ap.add_argument("--base-url", default=sbd.DEFAULT_BASE_URL)
    ap.add_argument("--out", default="bucket-download", help="where get puts files")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--retries", type=int, default=4)
    ap.add_argument("--timeout", type=float, default=45)
    ap.add_argument("--allow-http", action="store_true")
    ap.add_argument("--insecure", action="store_true", help="disable TLS verification for HTTPS")
    args = ap.parse_args()
    if args.host:
        from .live_fs import main as live_main

        return live_main(
            args.host,
            timeout=args.timeout,
            retries=args.retries,
            allow_http=args.allow_http,
            insecure=args.insecure,
        )
    db = None
    try:
        db_path = Path(args.db).expanduser().resolve()
        db = sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)
        db.execute("SELECT key FROM objects LIMIT 1")
        db.execute("SELECT path FROM directories LIMIT 1")
    except Exception as e:
        if db is not None:
            db.close()
        print(f"Cannot open index: {e}\nBuild it first with build_index.py.", file=sys.stderr)
        return 1

    meta = dict(db.execute("SELECT name,value FROM metadata"))
    state = {
        "cwd": "",
        "old": None,
        "dl": {
            "base_url": args.base_url,
            "out": args.out,
            "workers": args.workers,
            "retries": args.retries,
            "timeout": args.timeout,
            "allow_http": args.allow_http,
            "insecure": args.insecure,
        },
    }
    if readline is not None:
        setup_readline(db, state)
    print("Remote inventory browser (read-only inventory; content commands download on demand)")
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
