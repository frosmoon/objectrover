# Changelog

## 0.2.1

- Add a single-bucket phone-friendly web UI and streaming proxy.
- Support paginated folder browsing, metadata search, inline previews, explicit downloads, Range requests, CORS, TLS, and Basic Auth or VPN-only binding.
- Keep the UI and proxy stateless; preview responses use no-store cache headers.

## 0.1.0 — initial release candidate

- Package the object storage inventory, index, virtual filesystem, download,
  mirror, statistics, manifest, bundle, and workspace manager tools.
- Add the unified `objectrover` command while retaining standalone scripts and
  dedicated console commands.
- Keep Unity bundle inspection in the optional `bundles` extra.
- License the project under LGPL version 3 or later.
- Make `objectrover` the canonical CLI and retain `awsfs` as a compatibility alias.
- Replace investigation-specific default output names with generic case paths.
- No PyPI upload has been made.
