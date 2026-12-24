# ObjectRover

`objectrover` is a Python command-line toolkit for listing S3-compatible object metadata, indexing inventories locally, browsing the index, and selectively downloading objects from authorized storage resources.

Source and issue tracker: [github.com/frosmoon/objectrover](https://github.com/frosmoon/objectrover) · [Issues](https://github.com/frosmoon/objectrover/issues)

Inventory and index operations read listing metadata. Building an index and browsing its metadata are offline. The selective downloader previews by default and transfers only with `--download`; browser content commands prompt before fetching missing objects. The legacy mirror command intentionally downloads the full listing.

## Features

- Resumable paginated inventory snapshots in JSON Lines format.
- Offline, resumable SQLite index with CSV, tree, and summary reports.
- Interactive read-only inventory browser with on-demand content commands.
- Phone-friendly web browser and streaming proxy for public S3-style buckets.
- Selective dry-run-first downloads with resumable `.part` files and verification.
- Legacy complete mirror tool, listing statistics, local manifest parsing, and optional Unity bundle inspection.
- Project and CDN workspace management.

## Supported Python versions

Python 3.10 or newer. The runtime toolkit uses the Python standard library. CI tests Python 3.10 through 3.14.

## Install

From PyPI:

```sh
python -m pip install objectrover
objectrover --help
```

From a source checkout:

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install .
objectrover --help
```

To install development and test tools, use `python -m pip install '.[dev]'` from the checkout. Unity bundle support is optional: `python -m pip install 'objectrover[bundles]'` from PyPI, or `python -m pip install '.[bundles]'` from a checkout. Without that extra, `objectrover bundles --help` works and inspecting a bundle reports that UnityPy is required.

The original root scripts and their original command parsers are retained. Dedicated commands such as `bucket-inventory`, `build-index`, `bucket-fs`, `selective-bucket-download`, `cdn-mirror`, `bucket-stats`, `object-storage-manager`, `parse-manifests`, and `inspect-bundles` are also installed.

## CLI reference and examples

Run `objectrover COMMAND --help` for the complete flags and defaults for any command. The manager command groups also support help at each level.

### Inventory and offline index

`inventory` makes listing requests and writes a resumable JSONL snapshot; it does not fetch object contents. Supply an endpoint you own or are authorized to inspect.

```sh
objectrover inventory --list-url 'https://storage.example/' --out ./case/inventory.jsonl
objectrover inventory --list-url 'https://storage.example/' --out ./case/inventory.jsonl --resume
```

`index` makes no network requests. It indexes an inventory into SQLite and writes CSV, tree, and summary outputs.

```sh
objectrover index --inventory ./case/inventory.jsonl --out ./case/index
```

### Browse and inspect statistics

`fs` can browse an existing SQLite index or list a bucket live. Live mode requests only S3-compatible listing metadata; it never downloads object contents and does not create an inventory, index, or output directory.

```sh
objectrover fs --db ./case/index/inventory.sqlite3 --out ./case/downloads
```

For live, metadata-only browsing, pass the bucket listing endpoint. A host without a scheme uses HTTPS by default:

```sh
objectrover fs --host storage.example:9443 --out ./case/downloads
```

Use `--allow-http` only for an endpoint that serves plain HTTP, or `--insecure` only when you intentionally need to skip HTTPS certificate checks. In live mode, `--out` is accepted for command-line consistency but is not created or written. Live `help` lists `ls`, `cd`, `pwd`, `tree`, `find`, `stat`, `clear`, and `exit`. Other filesystem commands remain available with `--db`; those commands may read local downloads or explicitly request a download.

Indexed mode supports `ls`, `cd`, `pwd`, `tree`, `find`, `stat`, `du`, `get`, `cat`, `head`, `tail`, `wc`, `file`, `grep`, `sha256sum`, `strings`, `less`, `largest`, `ext`, `history`, `clear`, and `exit`.

### Phone web UI and streaming proxy

`web` serves one bundled HTML page and proxies listing and object requests to one configured bucket endpoint. It uses prefix/delimiter listing with continuation tokens, streams object bodies, forwards `Range` requests for video and PDFs, and adds CORS headers. The page previews images, PDFs, text, and video. Downloading requires tapping the Download button.

Local-only example:

```sh
objectrover web --bucket-url 'https://storage.example/'
```

The listener defaults to `127.0.0.1:8080`. For HTTPS plus Basic Auth, provide a certificate, key, username, and a password environment variable:

```sh
export OBJECTROVER_WEB_PASSWORD='set-this-in-your-shell'
objectrover web --bucket-url 'https://storage.example/' --bind 0.0.0.0 --port 8443 \
  --tls-cert ./server.crt --tls-key ./server.key --auth-user rover \
  --auth-password-env OBJECTROVER_WEB_PASSWORD
```

Alternatively, bind to a specific Tailscale or WireGuard interface address and assert VPN-only reachability:

```sh
objectrover web --bucket-url 'https://storage.example/' --bind 100.64.0.10 --private-network-only
```

The UI and proxy do not write bucket objects or browser state to disk and send no-store cache headers. Browsers can still buffer preview bytes in memory or their own implementation-managed caches. Live proxy mode does not sign AWS requests or support private endpoints that require upstream authentication.

`stats` makes listing requests and prints page, object, and byte totals. Specify the listing URL; the placeholder default is deliberately not a live service.

```sh
objectrover stats --list-url 'https://storage.example/'
```

### Selective download and mirror

`download` accepts exactly one inventory source. It is a dry run unless `--download` is given.

```sh
objectrover download --index ./case/index/inventory.sqlite3 --path 'reports/'
objectrover download --index ./case/index/inventory.sqlite3 --path 'reports/' --download --base-url 'https://assets.example/' --out ./case/downloads
objectrover download --inventory ./case/inventory.jsonl --path 'reports/*.pdf' --verify --out ./case/downloads
```

`mirror` is the legacy full-mirror workflow. Running it downloads every listed object; use it only when the complete transfer is intended.

```sh
objectrover mirror --list-url 'https://storage.example/' --cdn-base 'https://assets.example/' --out ./case/mirror
```

Only download or mirror storage resources you own or have explicit authorization to access.

### Local manifests and bundles

`manifests` parses Unity text manifest files locally and writes JSON. With no file arguments it scans `./*.manifest`.

```sh
objectrover manifests ./case/Build.manifest --out ./case/manifest_inventory.json
```

`bundles` inspects local Unity bundles and writes one `<bundle>_inventory.json` file per input. It requires the `bundles` extra.

```sh
objectrover bundles ./case/example.bundle
```

### Project and CDN workspaces

Workspace configs are JSON files named `.cdn-project.json`. The manager stores endpoint URLs, not credentials.

```sh
objectrover project create case_alpha
objectrover cdn add case_alpha primary --base-url 'https://assets.example/' --list-url 'https://storage.example/'
objectrover status case_alpha primary
objectrover run case_alpha primary bucket_inventory -- --help
objectrover project list
objectrover cdn list case_alpha
```

`objectrover project delete NAME` and `objectrover cdn remove PROJECT CDN` require both `--delete-data` and the matching `--confirm` value before removing local workspace data.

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

Argument parser errors and unknown commands return a nonzero status (normally `2`). Inventory and index return `1` for operational errors; inventory returns `130` on interruption. The selective downloader returns `1` for configuration/input errors, `2` for failed transfers or failed verification, and `130` on interruption. The unified `objectrover` command preserves the delegated command's return status. Manager subprocess failures are propagated.

## Security and limitations

Use the tools only for authorized storage resources. Inventory listing reads object metadata; it does not download contents. Selective downloading requires `--download`; `fs` asks before fetching content unless the user supplies the command's `-y` option. Mirror downloads the full listing by design. Downloaded files are not executed or automatically extracted.

The network interface supports paginated S3-compatible XML bucket listings and direct HTTP(S) object URLs. It does not use AWS SDKs, sign AWS API requests, or implement other cloud storage APIs. The tools send no configured authorization headers; endpoints that require access can be used only when their URL itself is authorized, such as a presigned URL, and URL query strings can expose credentials if logged or shared. There is no environment-variable credential provider.

Selective downloads require HTTPS unless `--allow-http` is explicitly used. Inventory accepts HTTP and HTTPS; `inventory --insecure` disables TLS certificate and hostname checks. URLs with user information or fragments are rejected, but query parameters can still contain secrets; avoid putting credentials in endpoint URLs. Standard-library redirect behavior is used, with no custom host allowlist. Path checks cannot prevent every race with hostile local processes. Large selected transfers are unlimited unless `--max-bytes` is supplied.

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

This project is licensed under the **GNU Lesser General Public License version 3 or later** (`LGPL-3.0-or-later`). The project copyright notice identifies `frosmoon`; no ownership of third-party code is asserted.

The LGPL permits proprietary applications to use the library under its conditions; modifications to the LGPL-covered library must remain under the LGPL when distributed. It does not prohibit commercial use or charging for software. The project intends to keep the official core free under this license and welcomes outside contributions; see [CONTRIBUTING.md](CONTRIBUTING.md).

`objectrover` is the canonical CLI name because the toolkit is intended for object storage beyond AWS and S3. `awsfs` remains installed as a compatibility alias for existing users.
