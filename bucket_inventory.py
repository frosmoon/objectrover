"""Compatibility entry point; implementation lives in the installable package."""

from object_storage_toolkit.bucket_inventory import *  # noqa: F401,F403
from object_storage_toolkit.bucket_inventory import main

if __name__ == "__main__":
    raise SystemExit(main())
