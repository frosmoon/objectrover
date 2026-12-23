# Configuration and data formats

The manager stores one UTF-8 JSON file per CDN workspace at `.cdn-project.json`, with `project`, `cdn`, optional `base_url` and `list_url`, and `created_at`. It contains endpoint locations only. Do not put credentials in these fields or commit real workspace configuration. Installed manager users can set `OBJECT_STORAGE_PROJECTS`; otherwise workspaces are created under `./projects`.

Inventory snapshots use JSON Lines with `key` and optional `size`, `etag`, and `last_modified`. `build_index.py` produces SQLite `metadata`, `objects`, and `directories` tables. Existing schema names and columns are retained. A resumed index requires matching source path, size, and modification time. Restart explicitly with `--restart` after changing the source.

Downloader results are JSONL records under the output directory by default. Inventory state is stored beside the JSONL inventory as `.state.json`. Generated outputs may contain investigation details and should remain local.
