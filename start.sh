#!/usr/bin/env sh
set -eu

# Compatibility wrapper for local docs authoring.
# Uses the runtime/ submodule and this content checkout. It does not depend on
# the legacy luxonis/docs scaffold checkout.

DOCS_RUNTIME_DIR="${DOCS_RUNTIME_DIR:-runtime}"
CONTENT_DIR="$(pwd)"
COMMAND="${1:-develop}"
PORT="${PORT:-3000}"
IMAGE="${DOCS_DEV_IMAGE:-docker.io/library/node:22-alpine}"

if [ "$COMMAND" != "develop" ]; then
  echo "Unsupported command: $COMMAND" >&2
  echo "This wrapper currently supports: ./start.sh develop" >&2
  exit 1
fi

if [ "$DOCS_RUNTIME_DIR" = "runtime" ]; then
  if [ "${DOCS_SKIP_RUNTIME_UPDATE:-}" = "1" ]; then
    echo "DOCS_SKIP_RUNTIME_UPDATE=1; skipping runtime submodule update" >&2
  else
    RUNTIME_TOPLEVEL=""
    if [ -d runtime ]; then
      RUNTIME_TOPLEVEL="$(git -C runtime rev-parse --show-toplevel 2>/dev/null || true)"
    fi

    if [ "$RUNTIME_TOPLEVEL" != "$CONTENT_DIR/runtime" ]; then
      if [ -e runtime ]; then
        echo "runtime exists but is not an initialized submodule; removing stale directory before submodule init" >&2
        rm -rf runtime
      fi
      git submodule update --init --depth 1 runtime
    fi

    if [ -n "$(git -C runtime status --porcelain)" ]; then
      echo "runtime submodule has local changes; skipping automatic update" >&2
    else
      git submodule update --remote --checkout --depth 1 runtime
    fi
  fi
fi

if ! git -C "$DOCS_RUNTIME_DIR" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  echo "Missing docs runtime repo: $DOCS_RUNTIME_DIR" >&2
  exit 1
fi

RUNTIME_DIR="$(cd "$DOCS_RUNTIME_DIR" && pwd)"
UID_VALUE="$(id -u)"
GID_VALUE="$(id -g)"
CACHE_KEY="$(printf '%s' "$RUNTIME_DIR" | cksum | awk '{print $1}')"
RUNTIME_LOCK_HASH="$(cksum "$RUNTIME_DIR/package-lock.json" | awk '{print $1}')"
CONTENT_LOCK_HASH="$(cksum "$CONTENT_DIR/package-lock.json" | awk '{print $1}')"
RUNTIME_NODE_MODULES_VOLUME="${DOCS_RUNTIME_NODE_MODULES_VOLUME:-luxonis-docs-runtime-node-modules-$CACHE_KEY-$RUNTIME_LOCK_HASH}"
CONTENT_NODE_MODULES_VOLUME="${DOCS_CONTENT_NODE_MODULES_VOLUME:-luxonis-docs-content-node-modules-$CACHE_KEY-$CONTENT_LOCK_HASH}"
NPM_CACHE_VOLUME="${DOCS_NPM_CACHE_VOLUME:-luxonis-docs-npm-cache-$CACHE_KEY}"
CONTAINER_NAME="${DOCS_DEV_CONTAINER_NAME:-luxonis-docs-dev-$CACHE_KEY}"

run_local() {
  if [ ! -d "$RUNTIME_DIR/node_modules/@shadow-panda/preset" ]; then
    echo "Installing runtime dependencies..." >&2
    npm ci --prefix "$RUNTIME_DIR"
  fi
  # The content bundle build (scripts/build-bundle.mjs) imports content dependencies.
  if [ ! -f "$CONTENT_DIR/node_modules/.package-lock.json" ]; then
    echo "Installing content dependencies..." >&2
    npm ci --prefix "$CONTENT_DIR"
  fi

  cd "$RUNTIME_DIR"
  exec env DOCS_CONTENT_DIR="$CONTENT_DIR" PORT="$PORT" node tools/dev-worker-local-files.mjs
}

if [ "${DOCS_DEV_NO_DOCKER:-}" = "1" ]; then
  run_local
fi

if ! command -v docker >/dev/null 2>&1; then
  echo "Docker is required for the default dev server path." >&2
  echo "Install Docker or run with DOCS_DEV_NO_DOCKER=1 if Node is installed locally." >&2
  exit 1
fi

docker run --rm \
  -v "$RUNTIME_NODE_MODULES_VOLUME:/runtime-node-modules" \
  -v "$CONTENT_NODE_MODULES_VOLUME:/content-node-modules" \
  -v "$NPM_CACHE_VOLUME:/npm-cache" \
  docker.io/library/alpine:3.20 \
  sh -lc "chown -R $UID_VALUE:$GID_VALUE /runtime-node-modules /content-node-modules /npm-cache && chmod -R u+rwX /runtime-node-modules /content-node-modules /npm-cache"

cleanup_container() {
  docker rm -f "$CONTAINER_NAME" >/dev/null 2>&1 || true
}

trap cleanup_container INT TERM EXIT
cleanup_container

docker run \
  --name "$CONTAINER_NAME" \
  --rm \
  -u "$UID_VALUE:$GID_VALUE" \
  -w /runtime \
  -e HOME=/tmp \
  -e npm_config_cache=/npm-cache \
  -e npm_config_update_notifier=false \
  -e npm_config_fund=false \
  -e npm_config_audit=false \
  -e DOCS_CONTENT_DIR=/content \
  -e HOST=0.0.0.0 \
  -e PORT="$PORT" \
  -e CONTENT_RELEASE_ID="${CONTENT_RELEASE_ID:-local}" \
  -p "$PORT:$PORT" \
  -v "$RUNTIME_DIR:/runtime" \
  -v "$CONTENT_DIR:/content" \
  -v "$RUNTIME_NODE_MODULES_VOLUME:/runtime/node_modules" \
  -v "$CONTENT_NODE_MODULES_VOLUME:/content/node_modules" \
  -v "$NPM_CACHE_VOLUME:/npm-cache" \
  "$IMAGE" \
  sh -lc 'if [ ! -d node_modules/@shadow-panda/preset ]; then npm ci; fi; if [ ! -f /content/node_modules/.package-lock.json ]; then echo "Installing content dependencies..." >&2; npm ci --omit=dev --prefix /content; fi; node tools/dev-worker-local-files.mjs'

STATUS="$?"
trap - INT TERM EXIT
cleanup_container
exit "$STATUS"
