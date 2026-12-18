#!/usr/bin/env bash
# Docs snippet check: one entry point for CI and local runs.
#
#   tools/snippet_check/run.sh all                 # everything, both targets, then the report
#   tools/snippet_check/run.sh python              # Python snippets, both targets
#   tools/snippet_check/run.sh cpp --target develop --build-dir ~/depthai-core/build
#   tools/snippet_check/run.sh report              # report from the results so far
#   tools/snippet_check/run.sh resolve             # print the DepthAI versions that would be used
#
# Commands
#   resolve   Print release/develop versions (key=value). CI writes this to $GITHUB_OUTPUT.
#   python    Check Python snippets. Installs depthai + pyright into a venv per target.
#   cpp       Check C++ snippets. Needs a *configured* depthai-core build (no compile).
#   report    Combine results into report.md. Exits 1 if anything is broken (see --no-fail).
#   all       python + cpp + report.
#
# Options
#   --target release|develop   Only this target (repeatable). Default: both.
#   --core-dir DIR             depthai-core source checkout to configure (cpp). Default: clone
#                              the target's ref into the cache dir.
#   --build-dir DIR            depthai-core build dir (cpp). If it already has
#                              compile_commands.json it is used as is, without configuring.
#                              Fastest local option: point it at your own core build. The
#                              result is then labelled with that checkout's commit.
#   --jobs N                   Parallel compiler processes (cpp). Default: CPU count.
#   --results DIR              Where result JSONs and report.md go. Default: .cache/snippet-check/results
#   --update-issue             (report) Create/update the rolling GitHub issue. CI on main only.
#   --no-fail                  (report/all) Exit 0 even if snippets are broken.
#
# Environment
#   RELEASE_VERSION RELEASE_REF DEVELOP_VERSION DEVELOP_SHA DEVELOP_BEHIND SNAPSHOT_INDEX
#       Versions to check. CI passes the values of its resolve job so every job checks
#       the same commits. Locally they are resolved automatically when unset.
#   SNIPPET_CHECK_CACHE   Cache dir for venvs, core checkouts and builds (default .cache/snippet-check).
#   PYTHON                Python 3.11+ used to create venvs (default python3).
#
# C++ needs cmake, ninja (optional), a C++17 compiler and the system packages depthai-core
# needs to configure (Ubuntu: libopencv-dev libudev-dev libusb-1.0-0-dev). The first configure
# builds depthai-core's vcpkg dependencies, which takes a while; later runs reuse vcpkg's cache.

set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
REPO_ROOT=$(cd "$SCRIPT_DIR/../.." && pwd)
CACHE_DIR=${SNIPPET_CHECK_CACHE:-$REPO_ROOT/.cache/snippet-check}
RESULTS_DIR=$CACHE_DIR/results
PYTHON=${PYTHON:-python3}
PYRIGHT_VERSION=1.1.414
CORE_REPO=https://github.com/luxonis/depthai-core

TARGETS=()
CORE_DIR=""
BUILD_DIR=""
JOBS=$(nproc 2>/dev/null || sysctl -n hw.ncpu 2>/dev/null || echo 2)
UPDATE_ISSUE=0
NO_FAIL=0

log() { printf '\033[1m==> %s\033[0m\n' "$*" >&2; }
die() { printf 'error: %s\n' "$*" >&2; exit 2; }
usage() { sed -n '2,/^$/p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }

COMMAND=${1:-}
[[ -z "$COMMAND" || "$COMMAND" == -h || "$COMMAND" == --help ]] && usage
shift
while [[ $# -gt 0 ]]; do
  case "$1" in
    --target) [[ "${2:-}" == release || "${2:-}" == develop ]] || die "--target must be release or develop"
              TARGETS+=("$2"); shift 2 ;;
    --core-dir) CORE_DIR=$(cd "$2" && pwd); shift 2 ;;
    --build-dir) mkdir -p "$2"; BUILD_DIR=$(cd "$2" && pwd); shift 2 ;;
    --jobs) JOBS=$2; shift 2 ;;
    --results) mkdir -p "$2"; RESULTS_DIR=$(cd "$2" && pwd); shift 2 ;;
    --update-issue) UPDATE_ISSUE=1; shift ;;
    --no-fail) NO_FAIL=1; shift ;;
    -h|--help) usage ;;
    *) die "unknown option $1 (see --help)" ;;
  esac
done
[[ ${#TARGETS[@]} -eq 0 ]] && TARGETS=(release develop)
if [[ ( -n "$CORE_DIR" || -n "$BUILD_DIR" ) && ${#TARGETS[@]} -gt 1 && "$COMMAND" != python && "$COMMAND" != report ]]; then
  die "--core-dir/--build-dir point at one depthai-core commit; add --target release or --target develop"
fi

cd "$REPO_ROOT"
mkdir -p "$CACHE_DIR" "$RESULTS_DIR"

# --- versions ----------------------------------------------------------------

resolve_versions() {
  if [[ -n "${DEVELOP_SHA:-}" && -n "${RELEASE_VERSION:-}" ]]; then
    return  # provided by CI (or the caller)
  fi
  log "Resolving DepthAI versions"
  local key value
  while IFS='=' read -r key value; do
    [[ -z "$key" ]] && continue
    key=$(printf '%s' "$key" | tr '[:lower:]' '[:upper:]')
    [[ -z "${!key:-}" ]] && export "$key=$value"
  done < <("$PYTHON" -m tools.snippet_check.resolve)
}

version_for() { [[ $1 == release ]] && echo "$RELEASE_VERSION" || echo "$DEVELOP_VERSION"; }
core_ref_for() { [[ $1 == release ]] && echo "$RELEASE_REF" || echo "$DEVELOP_SHA"; }
core_sha_for() { [[ $1 == develop ]] && echo "$DEVELOP_SHA" || echo ""; }

# --- python ------------------------------------------------------------------

check_python() {
  local target=$1 version venv
  version=$(version_for "$target")
  venv=$CACHE_DIR/venv-$target
  [[ -x "$venv/bin/python" ]] || "$PYTHON" -m venv "$venv"
  if [[ "$("$venv/bin/python" -c 'import importlib.metadata as m; print(m.version("depthai"))' 2>/dev/null)" != "$version" ]]; then
    log "Installing depthai $version and pyright into $venv"
    local extra=()
    [[ $target == develop ]] && extra=(--extra-index-url "$SNAPSHOT_INDEX")
    "$venv/bin/python" -m pip install --quiet --upgrade pip
    "$venv/bin/python" -m pip install --quiet "${extra[@]}" "depthai==$version" "pyright==$PYRIGHT_VERSION"
  fi
  log "Checking Python snippets against $target ($version)"
  "$venv/bin/python" -m tools.snippet_check.check_python --target "$target" \
    --core-sha "$(core_sha_for "$target")" --out "$RESULTS_DIR/python-$target.json"
}

# --- c++ ---------------------------------------------------------------------

checkout_core() {
  local ref=$1 dir=$2
  if [[ ! -d "$dir/.git" ]]; then
    log "Cloning depthai-core into $dir"
    git clone --quiet --filter=blob:none "$CORE_REPO" "$dir"
  fi
  if ! git -C "$dir" rev-parse --verify --quiet "$ref^{commit}" >/dev/null; then
    git -C "$dir" fetch --quiet --tags origin "$ref" || git -C "$dir" fetch --quiet --tags origin
  fi
  git -C "$dir" -c advice.detachedHead=false checkout --quiet "$ref"
  git -C "$dir" submodule update --quiet --init --recursive
}

check_cpp() {
  local target=$1 src build label sha
  build=${BUILD_DIR:-$CACHE_DIR/core-build-$target}
  sha=$(core_sha_for "$target")
  label=$(version_for "$target")

  if [[ -n "$BUILD_DIR" && -f "$BUILD_DIR/compile_commands.json" && -z "$CORE_DIR" ]]; then
    # User-provided, already configured build: report the commit it was configured from.
    src=$(sed -n 's/^CMAKE_HOME_DIRECTORY:INTERNAL=//p' "$BUILD_DIR/CMakeCache.txt" 2>/dev/null || true)
    if [[ -n "$src" ]] && git -C "$src" rev-parse HEAD >/dev/null 2>&1; then
      sha=$(git -C "$src" rev-parse HEAD)
      label="local build $(git -C "$src" describe --tags --always --dirty 2>/dev/null)"
    else
      label="local build $BUILD_DIR"
    fi
    log "Using configured build $BUILD_DIR ($label)"
  else
    if [[ -n "$CORE_DIR" ]]; then
      src=$CORE_DIR
    else
      src=$CACHE_DIR/depthai-core-$target
      checkout_core "$(core_ref_for "$target")" "$src"
    fi
    local generator=()
    command -v ninja >/dev/null && generator=(-G Ninja)
    if [[ -f "$build/CMakeCache.txt" ]] && ! grep -q "CMAKE_HOME_DIRECTORY:INTERNAL=$src\$" "$build/CMakeCache.txt"; then
      die "$build was configured from a different source dir; use another --build-dir"
    fi
    [[ -f "$build/CMakeCache.txt" ]] && generator=()  # keep the generator of an existing build dir
    log "Configuring depthai-core ($target) in $build (dependencies and headers only, no build)"
    cmake -S "$src" -B "$build" "${generator[@]}" \
      -D CMAKE_BUILD_TYPE=Release \
      -D DEPTHAI_DEVICE_RVC4_FWP_CONFIGURE=OFF \
      -D CMAKE_EXPORT_COMPILE_COMMANDS=ON 2>&1 | tee "$build.configure.log" \
      || die "configure failed, full log: $build.configure.log"
  fi

  log "Checking C++ snippets against $target ($label)"
  "$PYTHON" -m tools.snippet_check.check_cpp --target "$target" --build-dir "$build" \
    --core-sha "$sha" --version "$label" --jobs "$JOBS" --out "$RESULTS_DIR/cpp-$target.json"
}

# --- report ------------------------------------------------------------------

report() {
  local args=(--results "$RESULTS_DIR" --out "$RESULTS_DIR/report.md" --develop-behind "${DEVELOP_BEHIND:-}")
  [[ $UPDATE_ISSUE == 1 ]] && args+=(--update-issue)
  [[ $NO_FAIL == 0 ]] && args+=(--fail-on-findings)
  log "Building report in $RESULTS_DIR/report.md"
  "$PYTHON" -m tools.snippet_check.report "${args[@]}"
}

case "$COMMAND" in
  resolve)
    "$PYTHON" -m tools.snippet_check.resolve ;;
  python)
    resolve_versions
    for t in "${TARGETS[@]}"; do check_python "$t"; done ;;
  cpp)
    resolve_versions
    for t in "${TARGETS[@]}"; do check_cpp "$t"; done ;;
  report)
    report ;;
  all)
    resolve_versions
    for t in "${TARGETS[@]}"; do check_python "$t"; done
    for t in "${TARGETS[@]}"; do check_cpp "$t"; done
    report ;;
  *)
    die "unknown command $COMMAND (see --help)" ;;
esac
