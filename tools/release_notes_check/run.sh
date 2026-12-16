#!/usr/bin/env bash
# Release notes check: one entry point for CI and local runs.
#
#   tools/release_notes_check/run.sh             # exits 1 if a release has no notes
#   tools/release_notes_check/run.sh --no-fail   # report only
#   tools/release_notes_check/run.sh --out report.md
#
# Products, release sources and docs pages are configured in config.toml.
# Set GH_TOKEN (or be logged in with `gh`) to avoid GitHub's anonymous API rate limit.
set -euo pipefail

REPO_ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
cd "$REPO_ROOT"
if [[ -z "${GH_TOKEN:-}${GITHUB_TOKEN:-}" ]] && command -v gh >/dev/null && gh auth status >/dev/null 2>&1; then
  GH_TOKEN=$(gh auth token)
  export GH_TOKEN
fi
exec "${PYTHON:-python3}" -m tools.release_notes_check.check "$@"
