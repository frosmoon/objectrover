# Publication checklist

- Replace the copyright-holder placeholder in the GPLv3-or-later `LICENSE` with an authorized holder before publication; do not claim rights over third-party code.
- Keep the official core under GPL-3.0-or-later. Review outside contributions for provenance and license compatibility before merging.
- Review UnityPy's current license and its dependency terms before recommending or bundling the optional `bundles` extra. This audit did not fetch or independently validate upstream license texts.
- Review Git history for sensitive content before release. The current tracked tree and visible commit path list contained no `projects/`, SQLite, JSONL, or download paths during this audit; this path-name check does not establish that every historical blob is free of sensitive text.
- Review every commit and all examples for investigation targets, endpoint query secrets, personal paths, and downloaded samples.
- Check `git status --ignored` and staged changes. Ignore rules are not a substitute for archive inspection.
- Confirm package metadata, README, command docs, and security notes reflect the release version.
- Replace the license placeholder and complete the history/content review before publishing.
