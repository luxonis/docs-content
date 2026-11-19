# Release notes check

Weekly check (`.github/workflows/cron-release-notes-check.yml`) that the docs
have release notes for the latest releases of each product. It only reports:
release notes are written and reviewed by hand, because some changes (for
example for unreleased devices) have to be left out.

| Product | Released versions from | Docs page |
| --- | --- | --- |
| DepthAI v3 | GitHub releases of `luxonis/depthai-core` | `docs/software-v3/depthai/release-notes.mdoc` |
| DepthAI v2 | GitHub releases of `luxonis/depthai-python` | `docs/software-v3/depthai/release-notes.mdoc` |
| Luxonis OS | public OTA packages (`full_update_luxonis_ext4-<version>.zip`) | `docs/software-v3/sw-stack/luxonis-os.mdoc` |
| oakctl | `https://oakctl-releases.luxonis.com/version` (used by the installer) | `docs/software-v3/oak-apps/oakctl.mdoc` |

oak-agent is not checked separately: it ships with Luxonis OS.

How the released versions are found, per source in [`config.toml`](config.toml):

- `github`: every GitHub release (drafts and pre-releases skipped).
- `latest_url`: only the latest version; its `Last-Modified` is the release date.
- `probe_url`: the OS packages can't be listed, so the versions that could follow
  the three newest documented versions are requested (next patches, next four
  minors, next major). A package that exists is a release, dated by `Last-Modified`.

Then, per product:

- A release older than `grace_days` (3) without a version heading on the page is
  **missing**: the run goes red, the page gets an error annotation and the run
  summary lists it.
- A younger release is **pending** and does not fail the run.
- A product whose source can't be read is reported as **could not check** and
  also turns the run red.
- Versions are compared normalised (`v3.0.0-rc.4` == `3.0.0rc4`,
  `2.30.0.0` == `2.30`). Releases older than `min_version` and versions in
  `ignore` are skipped. Use `ignore` for a release that is deliberately left
  without public notes.

On `main`, the run also keeps one rolling GitHub issue, labelled
`docs-release-notes`. It is opened when release notes go missing, mentions the
users in `notify` when it opens and whenever another release goes missing, and is
closed automatically when the docs catch up.

## Running locally

```bash
tools/release_notes_check/run.sh             # exits 1 if notes are missing
tools/release_notes_check/run.sh --no-fail   # report only
python -m pytest tools/release_notes_check/tests
```

Uses `GH_TOKEN`, or your `gh` login, for the GitHub API (anonymous access is
rate limited to 60 requests per hour). Local runs never touch the issue.

See also [`tools/snippet_check`](../snippet_check/README.md), which checks the code snippets in the docs.
