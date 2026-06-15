#!/usr/bin/env sh
set -eu

# Compatibility wrapper for the old docs authoring command.
# Use the runtime/ submodule so content development is pinned to the runtime
# version recorded by this repo. The runtime tool creates a Docker sandbox from
# ../docs, mounts this content repo, and serves http://localhost:3000 by default.

git submodule update --init runtime

if [ -n "$(git -C runtime status --porcelain)" ]; then
  echo "runtime submodule has local changes; skipping automatic update" >&2
else
  git submodule update --remote --checkout runtime
fi

exec node runtime/tools/dev-website.mjs --content-dir . --scaffold-dir ../docs "$@"
