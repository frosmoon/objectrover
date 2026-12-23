# Installation

Requires Python 3.10+. The core package has no runtime third-party dependencies.

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[test]'
```

The editable install exposes commands including `bucket-inventory`, `build-index`, `bucket-fs`, `selective-bucket-download`, and `object-storage-manager`. The original `python NAME.py` entry points continue to work from a checkout. Install `.[bundles]` to enable Unity bundle inspection. For a runtime-only install use `python -m pip install .`.
