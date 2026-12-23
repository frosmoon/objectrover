#!/usr/bin/env python3
"""
CDN Project Manager

Keeps each project's CDN workspace isolated and runs the existing tools
without modifying them. Existing scripts are executed as subprocesses with
their CDN workspace as cwd, preserving their relative-path behavior.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PROJECTS = ROOT / "projects" if (ROOT / "pyproject.toml").is_file() else Path.cwd() / "projects"
PROJECTS = Path(os.environ.get("OBJECT_STORAGE_PROJECTS", DEFAULT_PROJECTS)).expanduser()
CONFIG_NAME = ".cdn-project.json"

SCRIPTS = {
    "bucket_inventory": "bucket_inventory.py",
    "build_index": "build_index.py",
    "bucket_fs": "bucket_fs.py",
    "selective_bucket_download": "selective_bucket_download.py",
    "cdn_mirror": "cdn_mirror.py",
    "inspect_bundles": "inspect_bundles.py",
    "parse_manifests": "parse_manifests.py",
}


def normalize_script(value: str) -> str:
    """Accept either a script key or its filename (with .py)."""
    key = value[:-3] if value.endswith(".py") else value
    if key not in SCRIPTS:
        raise argparse.ArgumentTypeError(
            f"unknown script {value!r}; choose from: {', '.join(sorted(SCRIPTS))}"
        )
    return key

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


class ManagerError(Exception):
    pass


def valid_name(value: str) -> str:
    if not NAME_RE.fullmatch(value) or value in {".", ".."}:
        raise argparse.ArgumentTypeError(
            "Use 1-64 letters, numbers, dots, underscores or hyphens; "
            "the first character must be alphanumeric."
        )
    return value


def project_dir(project: str) -> Path:
    return PROJECTS / valid_name(project)


def cdn_dir(project: str, cdn: str) -> Path:
    return project_dir(project) / "cdns" / valid_name(cdn)


def config_path(project: str, cdn: str) -> Path:
    return cdn_dir(project, cdn) / CONFIG_NAME


def load_config(project: str, cdn: str) -> dict[str, Any]:
    path = config_path(project, cdn)
    if not path.is_file():
        raise ManagerError(f"CDN workspace not found: {project}/{cdn}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ManagerError(f"Cannot read {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ManagerError(f"Invalid workspace configuration in {path}: expected a JSON object")
    return data


def save_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def project_create(args: argparse.Namespace) -> None:
    path = project_dir(args.project)
    if path.exists():
        raise ManagerError(f"Project already exists: {args.project}")
    path.mkdir(parents=True)
    print(f"Created project: {args.project}")


def project_list(_: argparse.Namespace) -> None:
    PROJECTS.mkdir(parents=True, exist_ok=True)
    projects = sorted(p for p in PROJECTS.iterdir() if p.is_dir())
    if not projects:
        print("No projects.")
        return
    for path in projects:
        cdns = path / "cdns"
        count = sum(1 for p in cdns.iterdir() if p.is_dir()) if cdns.exists() else 0
        print(f"{path.name}\t{count} CDN workspace(s)")


def project_delete(args: argparse.Namespace) -> None:
    path = project_dir(args.project)
    if not path.is_dir():
        raise ManagerError(f"Project not found: {args.project}")
    if not args.delete_data:
        raise ManagerError(
            "Deletion is non-destructive by default. Re-run with --delete-data "
            "to permanently remove this project's local workspace."
        )
    if args.confirm != args.project:
        raise ManagerError(
            f"Confirmation mismatch. Pass --confirm {args.project!r} as well."
        )
    shutil.rmtree(path)
    print(f"Deleted project and its local data: {args.project}")


def cdn_add(args: argparse.Namespace) -> None:
    pdir = project_dir(args.project)
    if not pdir.is_dir():
        raise ManagerError(f"Create the project first: {args.project}")
    path = cdn_dir(args.project, args.cdn)
    if path.exists():
        raise ManagerError(f"CDN workspace already exists: {args.project}/{args.cdn}")
    if not args.base_url and not args.list_url:
        raise ManagerError("Provide at least --base-url or --list-url.")
    path.mkdir(parents=True)
    for folder in ("downloads", "reports", "index"):
        (path / folder).mkdir()
    config = {
        "project": args.project,
        "cdn": args.cdn,
        "base_url": args.base_url,
        "list_url": args.list_url,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    save_json(path / CONFIG_NAME, config)
    print(f"Added CDN workspace: {args.project}/{args.cdn}")
    print(f"Workspace: {path}")


def cdn_list(args: argparse.Namespace) -> None:
    pdir = project_dir(args.project)
    if not pdir.is_dir():
        raise ManagerError(f"Project not found: {args.project}")
    root = pdir / "cdns"
    cdns = sorted(p for p in root.iterdir() if p.is_dir()) if root.exists() else []
    if not cdns:
        print("No CDN workspaces.")
        return
    for path in cdns:
        try:
            cfg = json.loads((path / CONFIG_NAME).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            cfg = {}
        print(
            f"{path.name}\tbase={cfg.get('base_url') or '-'}"
            f"\tlisting={cfg.get('list_url') or '-'}"
        )


def cdn_remove(args: argparse.Namespace) -> None:
    path = cdn_dir(args.project, args.cdn)
    if not path.is_dir():
        raise ManagerError(f"CDN workspace not found: {args.project}/{args.cdn}")
    if not args.delete_data:
        raise ManagerError(
            "Removal is non-destructive by default. Re-run with --delete-data "
            "to permanently remove this CDN workspace."
        )
    if args.confirm != f"{args.project}/{args.cdn}":
        raise ManagerError(
            f"Confirmation mismatch. Pass --confirm {args.project + '/' + args.cdn!r}."
        )
    shutil.rmtree(path)
    print(f"Deleted CDN workspace: {args.project}/{args.cdn}")


def status(args: argparse.Namespace) -> None:
    workspace = cdn_dir(args.project, args.cdn)
    cfg = load_config(args.project, args.cdn)
    print(f"Project : {args.project}")
    print(f"CDN     : {args.cdn}")
    print(f"Base URL: {cfg.get('base_url') or '-'}")
    print(f"List URL: {cfg.get('list_url') or '-'}")
    print(f"Path    : {workspace}")
    print("\nWorkspace contents:")
    for name in (
        "inventory.jsonl",
        "index/inventory.sqlite3",
        "index/summary.txt",
        "downloads",
        "reports",
    ):
        path = workspace / name
        if path.is_file():
            print(f"  {name} ({path.stat().st_size:,} bytes)")
        elif path.is_dir():
            count = sum(1 for _ in path.iterdir())
            print(f"  {name}/ ({count} entries)")
        else:
            print(f"  {name} (not created)")


def has_option(argv: list[str], *names: str) -> bool:
    """Return True when argv contains any option in names."""
    return any(
        arg == name or arg.startswith(name + "=")
        for arg in argv
        for name in names
    )


def make_command(script_key: str, workspace: Path, cfg: dict[str, Any],
                 supplied: list[str]) -> list[str]:
    script = ROOT / SCRIPTS[script_key]
    # Uploaded attachments may receive a duplicate-safe " (1)" suffix.
    if not script.is_file():
        alternate = script.with_name(script.stem + " (1)" + script.suffix)
        if alternate.is_file():
            script = alternate
    if not script.is_file():
        raise ManagerError(f"Script file is missing: {script}")

    args = list(supplied)
    if script_key == "bucket_inventory":
        if not has_option(args, "--list-url") and cfg.get("list_url"):
            args[:0] = ["--list-url", cfg["list_url"]]
        if not has_option(args, "--out") and not has_option(args, "--output"):
            args += ["--out", str(workspace / "inventory.jsonl")]

    elif script_key == "build_index":
        if not has_option(args, "--inventory"):
            args[:0] = ["--inventory", str(workspace / "inventory.jsonl")]
        if not has_option(args, "--out"):
            args += ["--out", str(workspace / "index")]

    elif script_key == "bucket_fs":
        if not has_option(args, "--db"):
            args[:0] = ["--db", str(workspace / "index" / "inventory.sqlite3")]
        if not has_option(args, "--base-url") and cfg.get("base_url"):
            args += ["--base-url", cfg["base_url"]]
        if not has_option(args, "--out"):
            args += ["--out", str(workspace / "downloads")]

    elif script_key == "selective_bucket_download":
        if not has_option(args, "--index") and not has_option(args, "--inventory") and not has_option(args, "--list-url"):
            db = workspace / "index" / "inventory.sqlite3"
            inventory = workspace / "inventory.jsonl"
            if db.is_file():
                args[:0] = ["--index", str(db)]
            elif inventory.is_file():
                args[:0] = ["--inventory", str(inventory)]
            else:
                raise ManagerError(
                    "No inventory/index found in this CDN workspace. Run "
                    "'bucket_inventory' and 'build_index' first, or pass "
                    "--inventory/--index/--list-url explicitly."
                )
        if not has_option(args, "--base-url", "--cdn-base") and cfg.get("base_url"):
            args += ["--base-url", cfg["base_url"]]
        if not has_option(args, "--out"):
            args += ["--out", str(workspace / "downloads")]

    elif script_key == "cdn_mirror":
        if not has_option(args, "--cdn-base") and cfg.get("base_url"):
            args += ["--cdn-base", cfg["base_url"]]
        if not has_option(args, "--list-url") and cfg.get("list_url"):
            args[:0] = ["--list-url", cfg["list_url"]]
        if not has_option(args, "--out"):
            args += ["--out", str(workspace / "mirror")]

    return [sys.executable, str(script), *args]


def run_script(args: argparse.Namespace) -> None:
    workspace = cdn_dir(args.project, args.cdn).resolve()
    cfg = load_config(args.project, args.cdn)
    supplied = args.script_args
    if supplied and supplied[0] == "--":
        supplied = supplied[1:]
    command = make_command(args.script, workspace, cfg, supplied)
    print(f"Workspace: {workspace}", flush=True)
    print(f"Running : {args.script}", flush=True)
    try:
        result = subprocess.run(command, cwd=workspace, check=False)
    except OSError as exc:
        raise ManagerError(f"Could not start {args.script}: {exc}") from exc
    if result.returncode:
        raise SystemExit(result.returncode)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Manage isolated project/CDN workspaces for the existing tools."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    project = sub.add_parser("project", help="Project management")
    ps = project.add_subparsers(dest="action", required=True)
    pcreate = ps.add_parser("create")
    pcreate.add_argument("project", type=valid_name)
    pcreate.set_defaults(func=project_create)
    plist = ps.add_parser("list")
    plist.set_defaults(func=project_list)
    pdelete = ps.add_parser("delete")
    pdelete.add_argument("project", type=valid_name)
    pdelete.add_argument("--delete-data", action="store_true")
    pdelete.add_argument("--confirm")
    pdelete.set_defaults(func=project_delete)

    cdn = sub.add_parser("cdn", help="CDN workspace management")
    cs = cdn.add_subparsers(dest="action", required=True)
    cadd = cs.add_parser("add")
    cadd.add_argument("project", type=valid_name)
    cadd.add_argument("cdn", type=valid_name)
    cadd.add_argument("--base-url", help="Object delivery/base URL")
    cadd.add_argument("--list-url", help="S3-compatible XML listing URL")
    cadd.set_defaults(func=cdn_add)
    clist = cs.add_parser("list")
    clist.add_argument("project", type=valid_name)
    clist.set_defaults(func=cdn_list)
    crem = cs.add_parser("remove")
    crem.add_argument("project", type=valid_name)
    crem.add_argument("cdn", type=valid_name)
    crem.add_argument("--delete-data", action="store_true")
    crem.add_argument("--confirm")
    crem.set_defaults(func=cdn_remove)

    st = sub.add_parser("status", help="Show one CDN workspace")
    st.add_argument("project", type=valid_name)
    st.add_argument("cdn", type=valid_name)
    st.set_defaults(func=status)

    run = sub.add_parser("run", help="Run an existing script inside a CDN workspace")
    run.add_argument("project", type=valid_name)
    run.add_argument("cdn", type=valid_name)
    run.add_argument("script", type=normalize_script,
                     metavar="SCRIPT",
                     help="Script key or filename (e.g. bucket_fs or bucket_fs.py)")
    run.add_argument("script_args", nargs=argparse.REMAINDER,
                     help="Arguments passed unchanged to the selected script")
    run.set_defaults(func=run_script)

    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        args.func(args)
    except ManagerError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
