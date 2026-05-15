#!/usr/bin/env sh
set -eu

IMAGE="${DOCS_RUNTIME_PREVIEW_IMAGE:-ghcr.io/luxonis/docs-runtime-preview:latest}"
PORT="${PORT:-3000}"

exec docker run -ti --rm \
  -w /content \
  -v "$(pwd):/content" \
  -p "${PORT}:3000" \
  "$IMAGE" \
  "${@:-develop}"
