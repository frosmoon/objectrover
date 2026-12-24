# Architecture

## Modules and dependencies

The installable code is in `object_storage_toolkit/`; root-level scripts retain the historical file names and delegate to package modules.

| Module | Responsibility |
| --- | --- |
| `bucket_inventory` | Paginated XML listing and page-committed resumable JSONL snapshots |
| `build_index` | Offline JSONL parsing, resumable SQLite index, CSV/tree/summary exports |
| `selective_bucket_download` | Inventory loading, selection, safe output path checks, transfer, retry, integrity and manifest |
| `bucket_fs` | Read-only SQLite virtual filesystem and on-demand content commands; calls downloader APIs for `get` |
| `manager` | Workspace configuration, project management, subprocess selection and argument forwarding |
| `cdn_mirror` | Legacy complete mirror workflow, retained for compatibility |
| `bucket_stats` | Read-only paginated listing statistics |
| `parse_manifests` | Local text-manifest parsing |
| `inspect_bundles` | Local Unity bundle inspection; UnityPy is optional |

The dependency direction is CLI/module → reusable functions in the same module. `bucket_fs` depends on the selective downloader. `manager` invokes the root compatibility scripts as child processes; no child shares database connections or mutable state. Network activity is limited to explicit inventory/download commands and the legacy mirror.

## Main data flow

1. `bucket_inventory.py` requests listing pages, writes each page as JSONL, fsyncs it, then atomically updates a sidecar state file. Resume truncates an uncommitted tail to the last committed byte offset.
2. `build_index.py` reads the JSONL offline, committing object and directory records in batches. Its metadata table stores source identity and byte offset for resumption.
3. The `objects` table stores key, size, ETag, modification time, parent directory, basename, extension, and a directory-marker flag. The `directories` table stores inferred prefixes and direct/recursive counts and bytes. Duplicate keys do not double-count.
4. `bucket_fs.py` opens the index read-only. Metadata commands query SQLite. Content commands only read local files; missing content prompts for download. `get` passes selected object records to the downloader.
5. `selective_bucket_download.py` defaults to a dry run. It writes to `.part`, checks size and an ETag MD5 when available, fsyncs, then atomically replaces the final path. Each result is appended to `download-results.jsonl`.
6. `web.py` serves the bundled `web/index.html` page and proxies a single configured S3-style endpoint. Listing XML is converted to JSON; object responses are streamed, including byte ranges. It does not create local inventory or download files.

## Workspace layout

The manager creates `projects/<project>/cdns/<cdn>/` with `.cdn-project.json` plus `downloads/`, `reports/`, and `index/`. It does not rewrite source tools. Existing direct-script workflows remain supported. Installed manager users can set `OBJECT_STORAGE_PROJECTS` to a private workspace directory; the default is `./projects` when installed.
