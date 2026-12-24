# Object Storage Investigation Toolkit

`object-storage-investigation-toolkit` is a Python command-line toolkit for listing S3-compatible object metadata, indexing inventories locally, browsing the index, and selectively downloading objects from authorized storage resources.

Inventory and index operations read listing metadata. Building an index and browsing its metadata are offline. The selective downloader previews by default and transfers only with `--download`; browser content commands prompt before fetching missing objects. The legacy mirror command intentionally downloads the full listing.

## Features

- Resumable paginated inventory snapshots in JSON Lines format.
- Offline, resumable SQLite index with CSV, tree, and summary reports.
- Interactive read-only inventory browser with on-demand content commands.
- Selective dry-run-first downloads with resumable `.part` files and verification.
- Legacy complete mirror tool, listing statistics, local manifest parsing, and optional Unity bundle inspection.
- Project and CDN workspace management.

## Supported Python versions

Python 3.10 or newer. The runtime toolkit uses the Python standard library. Python 3.14 was used for the release checks in this repository; the source syntax was also checked against the Python 3.10 grammar. The other interpreter versions in the declared range were not available for runtime testing here.

## Install

From PyPI:

```sh
python -m pip install object-storage-investigation-toolkit
awsfs --help
```

From a source checkout:

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install .
awsfs --help
```

To install development and test tools, use `python -m pip install '.[dev]'` from the checkout. Unity bundle support is optional: `python -m pip install 'object-storage-investigation-toolkit[bundles]'` from PyPI, or `python -m pip install '.[bundles]'` from a checkout. Without that extra, `awsfs bundles --help` works and inspecting a bundle reports that UnityPy is required.

The original root scripts and their original command parsers are retained. Dedicated commands such as `bucket-inventory`, `build-index`, `bucket-fs`, `selective-bucket-download`, `cdn-mirror`, `bucket-stats`, `object-storage-manager`, `parse-manifests`, and `inspect-bundles` are also installed.

## CLI reference and examples

Run `awsfs COMMAND --help` for the complete flags and defaults for any command. The manager command groups also support help at each level.

### Inventory and offline index

`inventory` makes listing requests and writes a resumable JSONL snapshot; it does not fetch object contents. Supply an endpoint you own or are authorized to inspect.

```sh
awsfs inventory --list-url 'https://storage.example/' --out ./case/inventory.jsonl
awsfs inventory --list-url 'https://storage.example/' --out ./case/inventory.jsonl --resume
```

`index` makes no network requests. It indexes an inventory into SQLite and writes CSV, tree, and summary outputs.

```sh
awsfs index --inventory ./case/inventory.jsonl --out ./case/index
```

### Browse and inspect statistics

`fs` opens a local SQLite index. Metadata commands are offline; `get` and content commands may download after an explicit command or confirmation.

```sh
awsfs fs --db ./case/index/inventory.sqlite3 --out ./case/downloads
```

Inside the browser, type `help` for `ls`, `cd`, `pwd`, `tree`, `find`, `stat`, `du`, `get`, `cat`, `head`, `tail`, `wc`, `file`, `grep`, `sha256sum`, `strings`, `less`, `largest`, `ext`, `history`, `clear`, and `exit`.

`stats` makes listing requests and prints page, object, and byte totals. Specify the listing URL; the placeholder default is deliberately not a live service.

```sh
awsfs stats --list-url 'https://storage.example/'
```

### Selective download and mirror

`download` accepts exactly one inventory source. It is a dry run unless `--download` is given.

```sh
awsfs download --index ./case/index/inventory.sqlite3 --path 'reports/'
awsfs download --index ./case/index/inventory.sqlite3 --path 'reports/' --download --base-url 'https://assets.example/' --out ./case/downloads
awsfs download --inventory ./case/inventory.jsonl --path 'reports/*.pdf' --verify --out ./case/downloads
```

`mirror` is the legacy full-mirror workflow. Running it downloads every listed object; use it only when the complete transfer is intended.

```sh
awsfs mirror --list-url 'https://storage.example/' --cdn-base 'https://assets.example/' --out ./case/mirror
```

Only download or mirror storage resources you own or have explicit authorization to access.

### Local manifests and bundles

`manifests` parses Unity text manifest files locally and writes JSON. With no file arguments it scans `./*.manifest`.

```sh
awsfs manifests ./case/Build.manifest --out ./case/manifest_inventory.json
```

`bundles` inspects local Unity bundles and writes one `<bundle>_inventory.json` file per input. It requires the `bundles` extra.

```sh
awsfs bundles ./case/example.bundle
```

### Project and CDN workspaces

Workspace configs are JSON files named `.cdn-project.json`. The manager stores endpoint URLs, not credentials.

```sh
awsfs project create case_alpha
awsfs cdn add case_alpha primary --base-url 'https://assets.example/' --list-url 'https://storage.example/'
awsfs status case_alpha primary
awsfs run case_alpha primary bucket_inventory -- --help
awsfs project list
awsfs cdn list case_alpha
```

`awsfs project delete NAME` and `awsfs cdn remove PROJECT CDN` require both `--delete-data` and the matching `--confirm` value before removing local workspace data.

The manager uses `./projects` by default when installed. Set `OBJECT_STORAGE_PROJECTS` to choose another workspace root. In a source checkout the default remains the checkout's `projects/` directory.

## Outputs and formats

| Operation | Output |
| --- | --- |
| Inventory | JSONL file and `<file>.state.json` resume sidecar |
| Index | `inventory.sqlite3`, `directories.csv`, `extensions.csv`, `tree.txt`, `summary.txt` |
| Selective downloader | object paths, `.part` files during interrupted transfers, and `download-results.jsonl` |
| Mirror | `inventory.jsonl`, downloaded objects, `manifest.jsonl`, and `failed.txt` |
| Manifest parser | JSON output, default `manifest_inventory.json` |
| Bundle inspector | `<bundle>_inventory.json` beside each input |
| Manager | `projects/<project>/cdns/<cdn>/` with config, `downloads/`, `reports/`, and `index/` |

These outputs can contain operational or investigation data. Keep them private and outside release archives.

## Errors and exit status

Argument parser errors and unknown commands return a nonzero status (normally `2`). Inventory and index return `1` for operational errors; inventory returns `130` on interruption. The selective downloader returns `1` for configuration/input errors, `2` for failed transfers or failed verification, and `130` on interruption. The unified `awsfs` command preserves the delegated command's return status. Manager subprocess failures are propagated.

## Security and limitations

Use the tools only for authorized storage resources. Inventory listing reads object metadata; it does not download contents. Selective downloading requires `--download`; `fs` asks before fetching content unless the user supplies the command's `-y` option. Mirror downloads the full listing by design. Downloaded files are not executed or automatically extracted.

Selective downloads require HTTPS unless `--allow-http` is explicitly used. `inventory --insecure` disables TLS certificate checks. URLs with user information or fragments are rejected, but query parameters can still contain secrets; avoid putting credentials in endpoint URLs. Standard-library redirect behavior is used, with no custom host allowlist. Path checks cannot prevent every race with hostile local processes. Large selected transfers are unlimited unless `--max-bytes` is supplied.

See [docs/security.md](docs/security.md) for additional details. This is not a cloud SDK and does not provide authenticated AWS API support; it targets public or otherwise reachable S3-compatible listing and object URLs.

## Development and testing

```sh
python -m pip install '.[dev]'
python -m pytest
ruff check .
python -m build
python -m twine check dist/*
```

Tests use temporary directories, temporary SQLite databases, and mocked HTTP; they do not contact real storage. Distribution contents are controlled by `MANIFEST.in` and `pyproject.toml`.

## License

This project is proposed under **GNU GPL version 3 or later** (`GPL-3.0-or-later`). The `LICENSE` file has a copyright-holder placeholder because this repository does not identify who owns the project copyright. Replace the placeholder with an authorized holder before publication; no ownership of third-party code is asserted.

Covered distributions and modifications must comply with GPLv3-or-later, including its source and recipient-rights requirements. The license does not prohibit commercial use, charging for copies, or earning money from related services. The project intends to keep the official core under this free software license and welcomes outside contributions; see [CONTRIBUTING.md](CONTRIBUTING.md).
