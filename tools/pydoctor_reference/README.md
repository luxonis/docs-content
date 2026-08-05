# Python API reference export

`export_pydoctor_reference.py` converts a Python package's pydoctor model
into native docs-content `.mdoc` pages and `_data.toml` navigation files. It is
designed for CI: provide a checked-out package release as input, generate into
an explicit staging directory, then create a pull request only when that
generated tree differs from the repository.

### Install dependencies

From the repository root:

```bash
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -r tools/pydoctor_reference/requirements.txt
```

### General usage

The exporter does not infer source or destination paths. Every invocation
provides the package source and the exact directory that will contain the
generated reference tree:

```bash
python3 tools/pydoctor_reference/export_pydoctor_reference.py \
  --package example_sdk \
  --source-root /work/example-sdk \
  --source-path /work/example-sdk/example_sdk \
  --project-name "Example SDK" \
  --article-root cloud.example.example-sdk \
  --output-dir /tmp/example-sdk-reference \
  --strict
```

Required options:

- `--package`: the package's dotted import name.
- `--source-root`: root of the cloned package release.
- `--source-path`: package directory or module file inside `--source-root`.
- `--project-name`: display name for the generated reference landing page.
- `--article-root`: article route prefix used for generated internal links.
- `--output-dir`: exact output directory. Its existing contents are removed
  before generation, so use a package-specific staging directory or the
  package's dedicated docs destination.

`--strict` is recommended for CI. It makes pydoctor diagnostics and unresolved
internal API links fail the job. Without it, the exporter logs those issues and
still produces the available pages.

Pass `--source-ref` and `--source-sha` when they are known to record the exact
release and commit on the generated API-reference landing page. The automated
workflow supplies both values; they are optional for one-off local exports.

Public modules are exported automatically. Add private modules explicitly when
they contain useful user-facing APIs, such as a CLI in `__main__.py`:

```bash
  --include-module example_sdk.__main__ \
  --page-title 'example_sdk.__main__=CLI'
```

Repeat `--include-module` for each private module. `--page-title` can target
any module within `--package`; it does not need a matching
`--include-module` option. This lets a package keep its CLI in `__main__.py`,
`main.py`, `_cli.py`, or another layout without exporter-specific logic.

The exporter handles PEP 593 `Annotated` types so that framework metadata (for
example Cyclopts CLI parameters) remains metadata instead of being parsed as a
type annotation.

### LuxonisML example

```bash
python3 tools/pydoctor_reference/export_pydoctor_reference.py \
  --package luxonis_ml \
  --source-root /work/luxonis-ml \
  --source-path /work/luxonis-ml/luxonis_ml \
  --project-name LuxonisML \
  --article-root software-v3.ai-inference.model-source.training.luxonis-ml \
  --output-dir /tmp/luxonis-ml-reference \
  --include-module luxonis_ml.__main__ \
  --include-module luxonis_ml.data.__main__ \
  --include-module luxonis_ml.nn_archive.__main__ \
  --include-module luxonis_ml.utils.__main__ \
  --page-title 'luxonis_ml.__main__=CLI' \
  --page-title 'luxonis_ml.data.__main__=Data CLI' \
  --page-title 'luxonis_ml.nn_archive.__main__=NN Archive CLI' \
  --page-title 'luxonis_ml.utils.__main__=Filesystem CLI' \
  --strict
```

### Automated release exports

[`packages.toml`](./packages.toml) is
the source of truth for packages exported by
[`update-pydoctor-references.yml`](../../.github/workflows/update-pydoctor-references.yml).
Each entry declares the upstream GitHub repository, source version/ref, Python
package and source path, docs destination, and any private modules or display
title overrides.

The workflow runs one isolated export job per manifest entry. Each job resolves
the latest GitHub release, records the checked-out commit SHA, generates
strictly into a temporary directory, compares the result with its own
`{id}-api-reference` child directory, and opens or updates a dedicated bot PR
only when it changed. One package's strict export failure therefore does not
prevent other packages from updating.

Every generated reference landing page identifies the selected release tag (or
configured commit ref) and its immutable checked-out SHA.

`destination_dir` is always a repository-relative directory below `docs/`.
It is not passed directly to the exporter: the matrix job uses a temporary
`--output-dir` first, so failed or incomplete exports cannot modify the docs
checkout. On success, the generated tree is written to
`{destination_dir}/{id}-api-reference/` and that parent directory's
`_data.toml` gains the generated child in `children_order`.

For private upstream repositories, configure the `DOCS_REFERENCE_SOURCE_TOKEN`
repository secret with read access to those source repositories. Public sources
fall back to the workflow `GITHUB_TOKEN`.

#### Adding a package

Add one `[[packages]]` table to
[`packages.toml`](./packages.toml) for
each independently updated API reference. The workflow creates or updates a
separate PR for each entry.

```toml
version = 1

[[packages]]
id = "example-sdk"
source = "example-org/example-sdk"
release = "latest"
python_version = "3.10"
package = "example_sdk"
source_path = "src/example_sdk"
project_name = "Example SDK"
article_root = "cloud.example.example-sdk"
destination_dir = "docs/cloud/example/example-sdk"

# Optional: export a private user-facing module, commonly a CLI.
include_modules = ["example_sdk.__main__"]

# Optional: display-title overrides for exported package or module pages.
[packages.page_titles]
"example_sdk.__main__" = "Example CLI"
```

This entry produces the following generated subtree:

```text
docs/cloud/example/example-sdk/
  _data.toml
  example-sdk-api-reference/
    _data.toml
    _index.mdoc
    __main__.mdoc
    models.mdoc
    data/
      _index.mdoc
```

Place a package's `[packages.page_titles]` table immediately after that
package's `[[packages]]` table. Omit both optional sections when they are not
needed.

| Field | Required | Values and purpose |
| --- | --- | --- |
| `version` | Yes, once | Manifest format version. Use the integer `1`. |
| `id` | Yes | Unique lower-case identifier using letters, numbers, and hyphens, for example `example-sdk`. It names the workflow matrix entry and its bot branch. |
| `source` | Yes | GitHub repository in `owner/repository` form. The workflow checks out the selected `release` from this repository. |
| `release` | Yes | Use `latest` to resolve GitHub's latest release, or provide an exact Git tag or commit SHA to pin the exported reference to that revision. |
| `python_version` | No | Python version passed to `actions/setup-python` for this package export. Defaults to `3.10`; set it to a version that can parse the package source. |
| `package` | Yes | Root dotted Python import path passed to the exporter, for example `example_sdk` or `company.sdk`. |
| `source_path` | Yes | Clean relative path from the upstream checkout to the package directory or module file, for example `example_sdk` or `src/example_sdk`. It must not be absolute or contain `.` / `..`. |
| `project_name` | Yes | Human-readable name used in generated page titles and the reference landing page. |
| `article_root` | Yes | Parent docs-content article route prefix, without `article://`. The exporter appends `{id}-api-reference` and module paths when generating internal links. |
| `destination_dir` | Yes | Unique repository-relative parent directory below `docs/`, for example `docs/cloud/example/example-sdk`. The workflow replaces only its `{id}-api-reference` child after a successful strict export, then adds that child to the parent `_data.toml` navigation. |
| `include_modules` | No | List of private modules to include in addition to public modules. Use it for user-facing CLIs in `__main__.py`, `_cli.py`, or similar modules. |
| `[packages.page_titles]` | No | TOML map from a package/module dotted name to its display title. It can target public modules or modules listed in `include_modules`. |

Before committing a new entry, verify that the manifest produces the expected
matrix:

```bash
python3 tools/pydoctor_reference/workflow.py matrix \
  --manifest tools/pydoctor_reference/packages.toml
```

Then use the general exporter command above with a checkout of the target
release and the values from the new manifest entry.

### Tests

Run the exporter test suite from the repository root:

```bash
python3 -m pytest tools/pydoctor_reference/tests
```
