# Release notes check

Weekly check (`.github/workflows/cron-release-notes-check.yml`) that every
release of a product has release notes in the docs. The source of truth is the
product's GitHub releases (drafts and pre-releases skipped); the docs side is the
version headings on its release notes page. Products are listed in
[`config.toml`](config.toml).

- A release older than `grace_days` (3) without a heading is **missing**: the
  run goes red, the page gets an error annotation and the run summary lists it.
- A younger release is **pending** and does not fail the run.
- Versions are compared normalised (`v3.0.0-rc.4` == `3.0.0rc4`,
  `2.30.0.0` == `2.30`). Releases older than `min_version` and versions in
  `ignore` are skipped.

Currently checked: DepthAI v3 (`luxonis/depthai-core`) and DepthAI v2
(`luxonis/depthai-python`) against `docs/software-v3/depthai/release-notes.mdoc`.
Other products (Web Viewer, oakctl, ...) can be added to `config.toml` once
they have a release notes page.

## Running locally

```bash
tools/release_notes_check/run.sh             # exits 1 if notes are missing
tools/release_notes_check/run.sh --no-fail   # report only
python -m pytest tools/release_notes_check/tests
```

Uses `GH_TOKEN`, or your `gh` login, for the GitHub API (anonymous access is
rate limited to 60 requests per hour).

See also [`tools/snippet_check`](../snippet_check/README.md), which checks the code snippets in the docs.
