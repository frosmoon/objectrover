# Commands

Each command accepts `--help`; the parser output is authoritative for detailed option syntax.

| Script / installed command | Behavior and principal arguments |
| --- | --- |
| `bucket_inventory.py` / `bucket-inventory` | `--list-url` required; `--out`, `--timeout`, `--delay`, `--insecure`, `--resume` or `--restart`. Listing only. |
| `build_index.py` / `build-index` | `--inventory`, `--out`, `--batch-size`, `--tree-max-depth`, `--snapshot-status partial|complete`, `--restart`. Offline. |
| `bucket_fs.py` / `bucket-fs` | `--db`, `--base-url`, `--out`, `--workers`, `--retries`, `--timeout`, `--allow-http`. Interactive commands are documented in `help` and [usage.md](usage.md). |
| `selective_bucket_download.py` / `selective-bucket-download` | Exactly one of `--list-url`, `--inventory`, `--index`; `--path` repeatable or explicit `--all`; optional `--include`/`--exclude`; `--download` or `--verify`; `--out`, `--workers`, `--timeout`, `--retries`, `--delay`, `--max-bytes`, `--manifest`, `--allow-http`. Dry run by default. `--base-url` also accepts alias `--cdn-base`. |
| `manager.py` / `object-storage-manager` | `project create|list|delete`, `cdn add|list|remove`, `status`, and `run`. Destructive deletion requires `--delete-data` plus exact `--confirm`. `run` forwards remaining arguments. |
| `cdn_mirror.py` / `cdn-mirror` | Requires `--list-url`, `--cdn-base`; supports `--out`, `--workers`, `--timeout`, `--retries`. Legacy full mirror downloads all listed objects. |
| `bucket_stats.py` / `bucket-stats` | `--list-url` and `--timeout`; listing statistics only. |
| `parse_manifests.py` / `parse-manifests` | Optional manifest paths; `--out` selects JSON output (default `manifest_inventory.json`). |
| `inspect_bundles.py` / `inspect-bundles` | Optional local bundle paths (defaults to `presents` and `intrinsicshop`); writes `<bundle>_inventory.json`; requires UnityPy extra. |

`manager.py` usage: `manager.py project create NAME`; `project list`; `project delete NAME --delete-data --confirm NAME`; `cdn add PROJECT CDN [--base-url URL] [--list-url URL]`; `cdn list PROJECT`; `cdn remove PROJECT CDN --delete-data --confirm PROJECT/CDN`; `status PROJECT CDN`; `run PROJECT CDN SCRIPT [-- SCRIPT_ARGS...]`.
