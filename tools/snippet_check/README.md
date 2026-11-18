# Docs snippet check

Weekly, non-blocking check that the inline code snippets in the docs still match
the DepthAI API. It runs in
[`.github/workflows/cron-snippet-check.yml`](../../.github/workflows/cron-snippet-check.yml)
and reports to one rolling GitHub issue labelled `docs-snippets`, which the
docs team triages.

The checker jobs always pass so their results reach the report. The **report job
fails (red run) whenever a snippet is broken or a check did not run**, after it
has written the run summary and the issue. Each broken line gets an error
annotation on the run. It does not block anything else (it is a scheduled
workflow), but the run stays red until the docs are fixed. GitHub shows at
most 10 error annotations per step; the run summary always has the full list.

Nothing runs on a device. Snippets are checked statically against two targets:

| Target | Python | C++ |
|---|---|---|
| `release` | latest `depthai` wheel on PyPI | depthai-core tag `v<version>` |
| `develop` | snapshot wheel of the newest depthai-core `develop` commit that has one | the same commit |

The issue has two sections:

- **Broken by depthai-core develop**: fails on `develop` but not on the release.
  An API change is coming and the docs will have to follow at the next release.
  The issue links the depthai-core commit range since the previous report.
- **Broken against the latest release**: wrong for users today. Fix these.
  Entries marked *passes on develop* usually document an API that is not
  released yet.

### Reading the report

Each section starts with a summary (problems, lines, pages, and a table by kind),
then lists **problems**, not raw checker messages, most widespread first. The
grouping is done by [`explain.py`](explain.py):

- **One problem per cause.** The same missing API on ten lines is one entry that
  says it *repeats on 10 lines*, also across Python and C++ and across pages.
  Consecutive lines collapse into one range, and the symbol check and pyright
  reporting the same line count once.
- **A plain title and kind**: *API doesn't exist*, *Wrong call or usage* (for example,
  `NeuralNetwork.build(...)` called on the class, `.` used on a pointer), or
  *Syntax error* (Python syntax in a C++ tab, an invisible character).
- **Fix**, when the checker can tell: the closest existing name (`getRGBFrame`
  for `getRgbFrame`), the valid values of an enum, a `dai.node.` path, or the
  compiler's own suggestion.
- **Where**, per location: the published page and the section heading it is under
  (a snippet in a partial is listed under every page that includes it), the
  source line on GitHub, and the code. When a page repeats a heading, the page
  link opens its first occurrence; the source link is always exact.
- **Checker output**: the original pyright or compiler messages, collapsed.

## What is checked

Inline ` ```python ` / ` ```py ` / ` ```cpp ` fences in `docs/software-v3/**` and
`partials/**` that use DepthAI (`dai.` / `dai::`). Fences with `src-url` are
skipped: they are depthai-core examples, built by depthai-core CI. v2 docs are
not checked.

**Python** (`check_python.py`), per snippet:

1. **syntax**: `ast.parse`. Bodyless blocks (a lone `def f():` signature) get a
   `...` body first.
2. **symbol**: every `dai.*` path (`dai.node.IMU`, `dai.ImgFrame.Type.NV12`)
   must resolve on the installed wheel. This is the source of truth for
   removed or renamed nodes, classes and enum values.
3. **types**: pyright with the stubs bundled in the wheel, limited to attribute,
   call and argument errors. It catches removed or renamed methods and changed
   signatures on variables (`imu.setFoo(...)`). Fragments that use `pipeline`
   or `device` without defining them get a typed declaration prepended. Known
   stub limitations are filtered (see `ignore_messages` in `config.toml`).
   Findings are also cross-checked against the runtime module: the stubs miss
   some pybind11 overloads (e.g. `NeuralNetwork.build(camera, modelDesc, fps)`,
   `RGBD.build(camera, depth)`, most parsers' `build`), so a call or argument
   error on a method whose stub has fewer overloads than the runtime is
   dropped, as is a "missing" attribute that exists at runtime. This trades a
   few missed argument errors on those methods for no false alarms.

**C++** (`check_cpp.py`): depthai-core is only *configured* (dependencies and
generated headers), not built. Each snippet is wrapped into a translation unit
(`#include <depthai/depthai.hpp>`, top-level declarations, the rest inside
`main()` with `pipeline` and `device` predeclared) and compiled with
`-fsyntax-only` using the compile flags of a depthai-core source file.
Errors about unqualified names the fragment never declares are dropped, since
the fragment relies on the surrounding text, and so are errors on lines that
use variables derived from such names. Errors about `dai::` names, members and
signatures are kept. A compiler that dies without a diagnostic (e.g. killed
when out of memory) is retried once; if it fails again the C++ check is marked
incomplete instead of reporting the snippet as broken.

When reusing your own build with `--build-dir`, it must be configured by the
depthai-core version you check; an older configuration may hide `dai::beta`
APIs (the checker warns). `SNIPPET_CHECK_EXTRA_CXXFLAGS` adds compiler flags.

## Excluding content

Fix the snippet if you can. If a snippet is pseudo-code or must stay
incomplete, add it to `config.toml`:

- `exclude`: a whole file or glob.
- `[[skip]]`: one snippet, matched by file and a unique piece of its code.

## Running locally

CI and local runs use the same script, `tools/snippet_check/run.sh` (`--help` for
all options). Venvs, depthai-core checkouts and results go to
`.cache/snippet-check/` (gitignored); the report is
`.cache/snippet-check/results/report.md`.

```bash
# Python, both targets (~1 min the first time, then ~15 s)
tools/snippet_check/run.sh python

# C++ against a depthai-core build you already configured (fastest, ~2-4 min)
tools/snippet_check/run.sh cpp --target develop --build-dir ~/code/depthai-core/build

# C++ from scratch: clones depthai-core at the target's commit and configures it.
# The first configure builds the vcpkg dependencies (long); later runs reuse them.
tools/snippet_check/run.sh cpp --target release

# Report of what has been checked so far; exits 1 if anything is broken
tools/snippet_check/run.sh report            # --no-fail to always exit 0

# Everything, like CI
tools/snippet_check/run.sh all
```

For C++ you need cmake, a C++17 compiler and the packages depthai-core needs to
configure (Ubuntu: `libopencv-dev libudev-dev libusb-1.0-0-dev`, optionally
`ninja-build`). A target that was not checked shows up as "incomplete" in the
report.

Unit tests: `python -m pytest tools/snippet_check/tests`.

## Notes

- Snapshot wheels are not built for every `develop` commit. `resolve.py` walks
  back from `develop` HEAD to the newest commit that has one, and the C++ check
  uses the same commit. The issue shows how far behind HEAD that is.
- The vcpkg binary cache is stored with `actions/cache`, keyed by depthai-core's
  vcpkg manifest and saved only when that changes. GitHub evicts caches that go
  unused for 7 days, so with a weekly schedule some runs build the dependencies
  from scratch. That is slower (the job allows 150 minutes) but works. Running
  the cron twice a week would keep the cache warm.
- The issue body is edited in place, which notifies nobody. When the set of
  "broken by develop" findings changes, the workflow also adds a comment, so
  people watching the issue get notified.
- If a check job fails or times out, the report says which comparison is
  missing instead of reporting it as clean.
- The release/develop comparison matches findings by file, line, language and
  check, not by message. Stub and compiler wording changes between versions
  would otherwise make old problems look new.
