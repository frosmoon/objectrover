"""Compatibility entry point; implementation lives in the installable package."""

from object_storage_toolkit.selective_bucket_download import *  # noqa: F401,F403
from object_storage_toolkit.selective_bucket_download import main

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except BrokenPipeError:
        pass
