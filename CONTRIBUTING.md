# Contributing

Use Python 3.10+, install the test extra with `python -m pip install -e '.[test]'`, then run `python -m pytest`.

Keep network behavior behind explicit commands and mock it in tests. Never add credentials, real investigation targets, inventory snapshots, downloaded objects, or private workspace configuration. New CLI behavior should retain compatibility with the root script entry points. Add documentation for flags and output files when changing a command.

Static checks can be run with Ruff when installed: `ruff check .`. Formatting is not currently enforced; keep changes consistent with nearby code.
