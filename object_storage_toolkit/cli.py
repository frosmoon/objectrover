#!/usr/bin/env python3

"""Unified CLI for ObjectRover."""

import importlib
import sys

from . import __version__

COMMANDS = {
    "inventory": ("bucket_inventory", "Create a bucket inventory"),
    "index": ("build_index", "Build an inventory index"),
    "fs": ("bucket_fs", "Browse a bucket as a virtual filesystem"),
    "web": ("web", "Serve a phone-friendly bucket browser and streaming proxy"),
    "stats": ("bucket_stats", "Display bucket statistics"),
    "download": (
        "selective_bucket_download",
        "Download selected objects",
    ),
    "mirror": ("cdn_mirror", "Mirror an authorized CDN"),
    "manifests": ("parse_manifests", "Parse manifests"),
    "bundles": ("inspect_bundles", "Inspect bundles"),
    "project": ("manager", "Manage local projects"),
    "cdn": ("manager", "Manage CDN workspaces"),
    "status": ("manager", "Show workspace status"),
    "run": ("manager", "Run a tool inside a workspace"),
}


def show_help() -> None:
    print(
        """
ObjectRover — Remote Object Storage Explorer

Usage:
    objectrover <command> [options]

Commands:
    inventory       Create a bucket inventory
    index           Build an inventory index
    fs              Browse a bucket as a virtual filesystem
    web             Serve a phone-friendly web UI and streaming proxy
    stats           Display bucket statistics
    download        Download selected objects
    mirror          Mirror an authorized CDN
    manifests       Parse manifests
    bundles         Inspect bundles
    project         Manage local projects
    cdn             Manage CDN workspaces
    status          Show workspace status
    run             Run a tool inside a workspace

Options:
    -h, --help      Show this help message
    --version       Show the installed version

Use 'objectrover <command> --help' for command-specific options.
"""
    )


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)

    if not args or args[0] in ("-h", "--help"):
        show_help()
        return 0
    if args[0] in ("-V", "--version"):
        print(f"objectrover {__version__}")
        return 0

    command = args.pop(0)

    if command not in COMMANDS:
        print(f"objectrover: unknown command '{command}'", file=sys.stderr)
        print("Run 'objectrover --help' for available commands.", file=sys.stderr)
        raise SystemExit(2)

    module_name, _ = COMMANDS[command]

    module = importlib.import_module(f".{module_name}", package="object_storage_toolkit")

    # Manager already dispatches these four root commands. Keep its original
    # argv shape and set the program name to avoid output like
    # "objectrover project project" in argparse help.
    manager_command = command in {"project", "cdn", "status", "run"}
    old_argv = sys.argv
    sys.argv = (
        ["objectrover", command, *args] if manager_command else [f"objectrover {command}", *args]
    )
    try:
        result = module.main()
    finally:
        sys.argv = old_argv
    return int(result or 0)


if __name__ == "__main__":
    raise SystemExit(main())
