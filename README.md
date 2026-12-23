# Object Storage Investigation Toolkit

A Python toolkit for building searchable indexes from S3-compatible object listings, browsing those indexes, and downloading explicitly selected objects. The index and filesystem browser work offline. Downloads are opt-in in the selective downloader and prompted in the interactive browser.

## Capabilities

- Paginated, resumable XML inventory listing (`bucket_inventory.py`).
- Resumable offline SQLite index with CSV, tree, and summary exports (`build_index.py`).
- Read-only inventory virtual filesystem (`bucket_fs.py`).
- Dry-run-first selection, resumable transfer, integrity checks, and manifests (`selective_bucket_download.py`).
- Legacy full mirror (`cdn_mirror.py`), object statistics, and optional local bundle/manifest inspection.
- Isolated project/CDN workspaces via `manager.py`.

## Requirements and installation

Python 3.10 or newer is required. Runtime functionality uses the standard library. From a checkout:

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[test]'
```

Bundle inspection requires the optional UnityPy dependency: `python -m pip install -e '.[bundles]'`.
The original scripts remain usable directly. Installed command names are listed in [docs/commands.md](docs/commands.md).

## Quick start

Use only an endpoint you are authorized to inspect. Replace the example URL with your own endpoint; no target is contacted by installation or tests.

```sh
python bucket_inventory.py --list-url 'https://storage.example.invalid/' --out ./private/inventory.jsonl
python build_index.py --inventory ./private/inventory.jsonl --out ./private/index
python bucket_fs.py --db ./private/index/inventory.sqlite3
python selective_bucket_download.py --index ./private/index/inventory.sqlite3 --path 'reports/'
python selective_bucket_download.py --index ./private/index/inventory.sqlite3 --path 'reports/' --download
```

The first selective command is a dry run. `--download` is required to transfer data. The virtual filesystem asks before fetching content; `-y` on content commands bypasses that prompt.

## Workspaces and configuration

`manager.py project create NAME`, then `manager.py cdn add NAME CDN --base-url URL --list-url URL`, creates a local workspace under `projects/`. Per-workspace configuration is JSON in `.cdn-project.json`; it contains endpoint URLs, not credentials. The manager runs the existing scripts as subprocesses and forwards arguments. Installed manager users can set `OBJECT_STORAGE_PROJECTS` to choose a private workspace directory; otherwise it uses `./projects`. See [docs/configuration.md](docs/configuration.md).

## Architecture

Implementations live in `object_storage_toolkit/`. The root scripts are compatibility entry points for existing invocations and manager subprocess workflows. See [docs/architecture.md](docs/architecture.md) for module boundaries, data flow, and database details.

## Security and limitations

The toolkit is for inventory enumeration, metadata inspection, and explicitly requested selective downloads. It does not execute downloaded objects. Treat listings and object contents as untrusted input. Object keys are checked before download paths are created, but filesystem races involving hostile concurrent local processes cannot be eliminated portably. HTTP is rejected for selective downloads unless `--allow-http` is explicitly supplied; `bucket_inventory.py --insecure` disables TLS verification and should be avoided. The legacy `cdn_mirror.py` downloads every listed object and is documented separately. See [docs/security.md](docs/security.md).

No license has been applied. Before a public release, project maintainers must choose a license they have authority to grant. Investigation workspaces and generated data are ignored by Git; see [docs/publication.md](docs/publication.md) for remaining history review.

## Tests

```sh
python -m pytest
```

Tests use temporary files and SQLite databases with mocked network responses; they do not contact a real bucket. See [CONTRIBUTING.md](CONTRIBUTING.md).
