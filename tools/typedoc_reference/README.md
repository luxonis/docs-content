# TypeDoc API reference export

`export_typedoc_reference.mjs` converts a TypeDoc JSON API model into native
`docs-content` `.mdoc` pages and `_data.toml` navigation files.

The upstream source of truth is TSDoc comments in the TypeScript library
source. TypeDoc produces the JSON model, and this exporter turns that model into
static Markdoc pages that can be reviewed, indexed, and published by
`docs-content`.

## Local usage

From the `docs-content` repository root:

```bash
node tools/typedoc_reference/export_typedoc_reference.mjs \
  --input ../depthai-web-viewer/dist/docs-api/depthai-pipeline-lib.json \
  --project-name "DepthAI Pipeline Lib" \
  --package-name "@luxonis/depthai-pipeline-lib" \
  --article-root software-v3.depthai.depthai-components.depthai-pipeline-lib-api-reference \
  --output-dir docs/software-v3/depthai/depthai-components/depthai-pipeline-lib-api-reference
```

The output directory is replaced on every run.

## Manifest workflow

[`packages.toml`](./packages.toml) is the source of truth for generated
frontend library references. Each entry declares the upstream repository and
ref, package display names, the command that produces TypeDoc JSON, the JSON
path, and the docs destination. Currently `viewer-common` is placed under
`DepthAI > Tools`, while `depthai-pipeline-lib` is placed under
`DepthAI Components`.

The Node-based automated workflow is
[`update-typedoc-references.yml`](../../.github/workflows/update-typedoc-references.yml).
It follows the same model as the Python API reference exporter:

1. Read the manifest and build a GitHub Actions matrix.
2. Check out the configured frontend source repository and ref.
3. Install source dependencies with `npm ci`.
4. Run the optional package-specific `prepare_command`, such as building workspace dependencies.
5. Run the package-specific TypeDoc JSON command.
6. Generate `.mdoc` pages into a temporary reference tree.
7. Apply the generated tree to the package-specific docs destination.
8. Update the parent `_data.toml` when needed.
9. Open or update a bot PR only when generated files changed.

For `viewer-common`, the manifest runs `npm run build:workspace-libs` before TypeDoc so workspace dependencies expose their generated `dist` type declarations in a fresh clone.

Useful local checks:

```bash
node tools/typedoc_reference/workflow.mjs matrix \
  --manifest tools/typedoc_reference/packages.toml

node tools/typedoc_reference/workflow.mjs export \
  --manifest tools/typedoc_reference/packages.toml \
  --package-id depthai-pipeline-lib \
  --source-root ../depthai-web-viewer \
  --output-dir /tmp/depthai-pipeline-lib-api-reference \
  --source-ref local \
  --source-sha <source-sha>
```

## GitHub Actions source access

The workflow checks out the private frontend source repository with a read-only
SSH deploy key. Add the public key to `luxonis/depthai-web-viewer` deploy keys
and store the full private key, including the `BEGIN` and `END` lines, as the
`TYPEDOC_REFERENCE_SOURCE_SSH_KEY` secret in `luxonis/docs-content`.

`packages.toml` pins both frontend library references to `main`, so generated
API docs are built from comments merged into the main frontend branch.

## Current limitations

- The exporter renders static `.mdoc` pages and does not use the runtime
  `{% sdk-reference %}` tag.
- Type rendering is intentionally conservative and optimized for readable API
  reference pages, not exact TypeScript re-printing.
- Internal cross-links from TSDoc `{@link ...}` are rendered as text in this
  first version.
- Page grouping is currently inferred from TypeScript source paths. Add manifest
  overrides later if we want friendlier titles for acronyms such as CTA or API.