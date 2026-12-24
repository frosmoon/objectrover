"""Compatibility entry point; implementation lives in the installable package."""

from object_storage_toolkit.inspect_bundles import *  # noqa: F401,F403
from object_storage_toolkit.inspect_bundles import main

if __name__ == "__main__":
    raise SystemExit(main())
