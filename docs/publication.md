# Publication checklist

- Keep the `frosmoon` copyright notice limited to project-owned work; do not claim rights over third-party code.
- Keep the official core under LGPL-3.0-or-later. Review outside contributions for provenance and license compatibility before merging.
- The PyPI distribution is `objectrover`. Configure trusted publishing at PyPI for owner `frosmoon`, repository `objectrover`, workflow `publish.yml`, and GitHub environment `pypi`.
- In PyPI account publishing settings, add a pending publisher with project `objectrover`, owner `frosmoon`, repository `objectrover`, workflow filename `publish.yml`, and environment `pypi`. Create the GitHub `pypi` environment before release.
- For the first release, push and verify the release commit, then push the matching `v0.1.0` tag. The workflow builds and checks both archives before requesting an OIDC token and publishing. No API token is needed.
- Review UnityPy's current license and its dependency terms before recommending or bundling the optional `bundles` extra. This audit did not fetch or independently validate upstream license texts.
- Review Git history for sensitive content before release. The current tracked tree and visible commit path list contained no `projects/`, SQLite, JSONL, or download paths during this audit; this path-name check does not establish that every historical blob is free of sensitive text.
- The current source uses generic case-directory defaults. Earlier commits include a target-like local default path; do not make those commits public without resolving that history exposure. History has not been rewritten.
- Review every commit and all examples for investigation targets, endpoint query secrets, personal paths, and downloaded samples.
- Check `git status --ignored` and staged changes. Ignore rules are not a substitute for archive inspection.
- Confirm package metadata, README, command docs, and security notes reflect the release version.
- Complete the history/content review before publishing.
