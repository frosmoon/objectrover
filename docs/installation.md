# Installation

Requires Python 3.10+. The core package has no runtime third-party dependencies. CI runs the test, lint, formatting, compilation, and build checks on Python 3.10 through 3.14.

Install from PyPI with `python -m pip install objectrover`, then run `objectrover --help`.

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[test]'
```

The install exposes `objectrover`, the `awsfs` compatibility alias, and the nine dedicated compatibility commands described in [commands.md](commands.md). The original `python NAME.py` entry points continue to work from a checkout. Install `.[bundles]` to enable Unity bundle inspection. For a runtime-only install use `python -m pip install .`.
