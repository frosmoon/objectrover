# Commands

The primary interface is `objectrover COMMAND`. Each command accepts `--help`; parser output is authoritative for detailed option syntax. Manager commands use the manager's existing parser directly, so help invocations are `objectrover project --help`, `objectrover cdn --help`, `objectrover status --help`, and `objectrover run --help`.

`awsfs` remains available as a compatibility alias for `objectrover`. The dedicated commands in the table remain available as well.

```text
objectrover inventory | index | fs | web | stats | download | mirror | manifests | bundles
objectrover project | cdn | status | run
```

`objectrover --version` prints the installed version. Unknown commands return status 2.

| Script / installed command | Behavior and principal arguments |
| --- | --- |
| `objectrover inventory` / `bucket-inventory` | `--list-url URL` required; `--out PATH`, `--timeout SEC`, `--delay SEC`, `--insecure`, and mutually exclusive `--resume` or `--restart`. Listing only. |
| `objectrover index` / `build-index` | `--inventory PATH`, `--out DIR`, `--batch-size N`, `--tree-max-depth N`, `--snapshot-status partial|complete`, `--restart`. Offline. |
| `objectrover fs` / `bucket-fs` | Indexed mode: `--db PATH`, `--base-url URL`, `--out DIR`, `--workers N`, `--retries N`, `--timeout SEC`, `--allow-http`, `--insecure`. Live mode: `--host HOST[:PORT]` plus `--timeout`, `--retries`, `--allow-http`, and `--insecure`; `--out` is accepted but untouched. Live mode uses metadata-only `ls`, `cd`, `pwd`, `tree`, `find`, and `stat`; it never downloads object contents. |
| `objectrover web` | `--bucket-url URL` required; `--bind` defaults to `127.0.0.1`, `--port` to `8080`; supports `--timeout`, `--cors-origin`, `--allow-http`, `--tls-cert`, `--tls-key`, `--auth-user`, `--auth-password-env`, and `--private-network-only`. Proxies only the configured bucket. |
| `objectrover download` / `selective-bucket-download` | Exactly one of `--list-url URL`, `--inventory PATH`, `--index PATH`; `--path KEY` repeatable or explicit `--all`; optional repeatable `--include GLOB`/`--exclude GLOB`; `--download` or `--verify`; `--save-inventory`, `--base-url` (alias `--cdn-base`), `--out`, `--workers`, `--timeout`, `--retries`, `--delay`, `--max-bytes`, `--manifest`, `--allow-http`. Dry run by default. Supply `--base-url` when transferring; the built-in default is a non-live placeholder. |
| `objectrover mirror` / `cdn-mirror` | Requires `--list-url URL`, `--cdn-base URL`; supports `--out DIR`, `--workers N`, `--timeout SEC`, `--retries N`. Legacy full mirror downloads all listed objects. |
| `objectrover stats` / `bucket-stats` | `--list-url URL` and `--timeout SEC`; listing statistics only. The default listing URL is an `.invalid` placeholder. |
| `objectrover manifests` / `parse-manifests` | Optional manifest paths; `--out PATH` selects JSON output (default `manifest_inventory.json`). |
| `objectrover bundles` / `inspect-bundles` | Optional local bundle paths (defaults to `presents` and `intrinsicshop`); writes `<bundle>_inventory.json`; requires the `bundles` extra. |
| `objectrover project` / `object-storage-manager` | `create NAME`, `list`, or `delete NAME [--delete-data --confirm NAME]`. |
| `objectrover cdn` / `object-storage-manager` | `add PROJECT CDN [--base-url URL] [--list-url URL]`, `list PROJECT`, or `remove PROJECT CDN [--delete-data --confirm PROJECT/CDN]`. |
| `objectrover status` / `object-storage-manager` | `status PROJECT CDN` displays workspace and generated-file status. |
| `objectrover run` / `object-storage-manager` | `run PROJECT CDN SCRIPT [-- SCRIPT_ARGS...]` invokes a retained standalone tool inside the workspace. |

The standalone script names shown above remain usable with `python NAME.py`, including `python manager.py project create NAME`. Manager deletion is non-destructive unless both the delete flag and matching confirmation value are supplied.
