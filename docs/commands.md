# Commands

The primary interface is `awsfs COMMAND`. Each command accepts `--help`; parser output is authoritative for detailed option syntax. Manager commands use the manager's existing parser directly, so help invocations are `awsfs project --help`, `awsfs cdn --help`, `awsfs status --help`, and `awsfs run --help`.

```text
awsfs inventory | index | fs | stats | download | mirror | manifests | bundles
awsfs project | cdn | status | run
```

`awsfs --version` prints the installed version. Unknown commands return status 2.

| Script / installed command | Behavior and principal arguments |
| --- | --- |
| `awsfs inventory` / `bucket-inventory` | `--list-url URL` required; `--out PATH`, `--timeout SEC`, `--delay SEC`, `--insecure`, and mutually exclusive `--resume` or `--restart`. Listing only. |
| `awsfs index` / `build-index` | `--inventory PATH`, `--out DIR`, `--batch-size N`, `--tree-max-depth N`, `--snapshot-status partial|complete`, `--restart`. Offline. |
| `awsfs fs` / `bucket-fs` | `--db PATH`, `--base-url URL`, `--out DIR`, `--workers N`, `--retries N`, `--timeout SEC`, `--allow-http`. Interactive commands are documented in `help` and [usage.md](usage.md). |
| `awsfs download` / `selective-bucket-download` | Exactly one of `--list-url URL`, `--inventory PATH`, `--index PATH`; `--path KEY` repeatable or explicit `--all`; optional repeatable `--include GLOB`/`--exclude GLOB`; `--download` or `--verify`; `--save-inventory`, `--base-url` (alias `--cdn-base`), `--out`, `--workers`, `--timeout`, `--retries`, `--delay`, `--max-bytes`, `--manifest`, `--allow-http`. Dry run by default. Supply `--base-url` when transferring; the built-in default is a non-live placeholder. |
| `awsfs mirror` / `cdn-mirror` | Requires `--list-url URL`, `--cdn-base URL`; supports `--out DIR`, `--workers N`, `--timeout SEC`, `--retries N`. Legacy full mirror downloads all listed objects. |
| `awsfs stats` / `bucket-stats` | `--list-url URL` and `--timeout SEC`; listing statistics only. The default listing URL is an `.invalid` placeholder. |
| `awsfs manifests` / `parse-manifests` | Optional manifest paths; `--out PATH` selects JSON output (default `manifest_inventory.json`). |
| `awsfs bundles` / `inspect-bundles` | Optional local bundle paths (defaults to `presents` and `intrinsicshop`); writes `<bundle>_inventory.json`; requires the `bundles` extra. |
| `awsfs project` / `object-storage-manager` | `create NAME`, `list`, or `delete NAME [--delete-data --confirm NAME]`. |
| `awsfs cdn` / `object-storage-manager` | `add PROJECT CDN [--base-url URL] [--list-url URL]`, `list PROJECT`, or `remove PROJECT CDN [--delete-data --confirm PROJECT/CDN]`. |
| `awsfs status` / `object-storage-manager` | `status PROJECT CDN` displays workspace and generated-file status. |
| `awsfs run` / `object-storage-manager` | `run PROJECT CDN SCRIPT [-- SCRIPT_ARGS...]` invokes a retained standalone tool inside the workspace. |

The standalone script names shown above remain usable with `python NAME.py`, including `python manager.py project create NAME`. Manager deletion is non-destructive unless both the delete flag and matching confirmation value are supplied.
