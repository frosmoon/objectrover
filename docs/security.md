# Security notes

## Intended scope

Use this toolkit for authorized inventory enumeration, metadata inspection, and explicitly requested selective downloads. It does not execute downloaded files. The inventory builder and virtual filesystem metadata commands do not fetch object contents.

## Downloads and paths

The selective downloader previews by default and requires `--download`. The interactive browser prompts before fetching missing content; `-y` is a deliberate per-command bypass. Partial transfers use `.part` files and are renamed after size/integrity checks. Keys with absolute, empty, dot, dot-dot, backslash, or NUL path components are rejected; resolved destination paths must remain under the output root. Existing files may be replaced when their verification fails. Do not run downloads into directories writable by untrusted local users: portable path checks cannot fully eliminate symlink races with a concurrent attacker.

Archives and downloaded bundles are never extracted automatically. Treat all downloaded bytes and metadata as untrusted. The `cat`, `grep`, and related content commands read bytes as text or identify formats; they do not execute content.

## Network

Selective downloads require HTTPS unless `--allow-http` is set. Inventory listing accepts HTTP and HTTPS for compatibility. `bucket_inventory.py --insecure` disables certificate and hostname verification. Use explicit, authorized endpoints. The tools do not intentionally attach credentials, but endpoint URLs can contain sensitive query parameters; avoid logging or publishing such URLs. The legacy `cdn_mirror.py` performs a full mirror after invocation and should be used only when that entire transfer is intended.

`objectrover fs --host HOST` is a live, read-only browser for S3-compatible ListObjectsV2 endpoints that allow unauthenticated listing. It requests listing metadata with a delimiter and does not fetch object bodies or write the `--out` path. It does not sign AWS requests or supply credentials; private endpoints requiring authentication are unsupported in live mode.

The downloader has connection timeouts, retries, bounded worker count, and streamed writes. It does not impose a universal maximum object size unless `--max-bytes` is set for the selected set. Redirect behavior follows Python's standard urllib handling; this toolkit does not implement a custom redirect allowlist.

## Local state

Project configs, inventories, SQLite indexes, download manifests, and downloaded objects can reveal targets or investigation findings. Keep them out of Git. `.gitignore` covers common workspace and generated-data paths, but inspect `git status` before every publication. The current tracked tree and visible commit path list had no workspace, SQLite, JSONL, or download paths at audit time. That check does not prove historical content has no sensitive text; review history before release.
