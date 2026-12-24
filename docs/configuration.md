# Configuration and data formats

The manager stores one UTF-8 JSON file per CDN workspace at `.cdn-project.json`, with `project`, `cdn`, optional `base_url` and `list_url`, and `created_at`. It contains endpoint locations only. Do not put credentials in these fields or commit real workspace configuration. Installed manager users can set `OBJECT_STORAGE_PROJECTS`; otherwise workspaces are created under `./projects`.

The web proxy takes its upstream endpoint and listener settings on the command line. Basic Auth passwords are read from the environment variable named by `--auth-password-env`; the password itself is never accepted as a command-line argument. The web server does not persist browsing state or object contents.

Inventory snapshots use JSON Lines with `key` and optional `size`, `etag`, and `last_modified`. `build_index.py` produces SQLite `metadata`, `objects`, and `directories` tables. Existing schema names and columns are retained. A resumed index requires matching source path, size, and modification time. Restart explicitly with `--restart` after changing the source.

Downloader results are JSONL records under the output directory by default. Inventory state is stored beside the JSONL inventory as `.state.json`. Generated outputs may contain investigation details and should remain local.
