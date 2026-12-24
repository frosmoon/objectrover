# Contributing

Contributions to the toolkit are welcome. Use GitHub or Forgejo issues for bugs and proposals, and submit focused pull requests with a clear description and tests where behavior changes.

## License and provenance

The project intends to keep its official core under **GNU LGPL version 3 or later**. By submitting a contribution, you confirm that you have the right to submit it and agree that the contribution may be distributed under LGPL-3.0-or-later. Do not submit code, documentation, assets, or samples copied from sources whose terms do not allow that distribution. Do not include credentials, investigation workspaces, inventories, databases, downloaded objects, or malware samples.

No separate contributor license agreement is currently required. Maintainers should review provenance and license compatibility before merging contributions, especially new third-party dependencies and bundled assets.

## Development

Use Python 3.10 or newer. Install the development tools with `python -m pip install '.[dev]'`, then run:

```sh
python -m pytest
ruff check .
ruff format --check .
```

Keep network behavior mocked in tests. Automated tests must not contact real storage targets. Preserve the root compatibility scripts and document changes to CLI flags and generated outputs.
