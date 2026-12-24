# Installation

Requires Python 3.10+. The core package has no runtime third-party dependencies.

Install from PyPI with `python -m pip install object-storage-investigation-toolkit`, then run `awsfs --help`.

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[test]'
```

The install exposes `awsfs` and the nine dedicated compatibility commands described in [commands.md](commands.md). The original `python NAME.py` entry points continue to work from a checkout. Install `.[bundles]` to enable Unity bundle inspection. For a runtime-only install use `python -m pip install .`.
