# Publication checklist

- Choose and apply a license only after confirming maintainers have authority to grant it. No license is included yet.
- Review and, if needed, rewrite Git history. Earlier commits contain local workspace material; current ignore rules do not remove historical blobs.
- Review every commit and all examples for investigation targets, endpoint query secrets, personal paths, and downloaded samples.
- Check `git status --ignored` and staged changes. Existing ignored workspace files are intentionally left on disk.
- Confirm package metadata, README, command docs, and security notes reflect the release version.
- Do not publish from this checkout until the human review is complete.
