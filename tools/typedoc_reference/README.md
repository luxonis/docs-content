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
  --article-root software-v3.depthai.tools.frontend-libraries.depthai-pipeline-lib.api-reference \
  --output-dir docs/software-v3/depthai/tools/frontend-libraries/depthai-pipeline-lib/api-reference
```

The output directory is replaced on every run.

## Legacy source export

The standalone command above remains available for source-checkout exports.
`packages.toml` records package metadata and the `workflow.mjs` CLI can still
export and apply those source models. Generated reference directories are
restricted to each package's `api-reference/` subtree.

The manual `update-typedoc-references.yml` workflow now imports published R2
models with `generate_frontend_references.mjs`. It verifies both packages and
opens one reference-update PR. It does not check out or expose links to the
private source repository, and it needs no credentials beyond the existing R2
repository secrets.

## Frontend Libraries: published R2 models

The Frontend Libraries section lives under `Software v3 → DepthAI → Tools`.
Its homepage, guides, and package homepages are handwritten. Only each package's
`api-reference/` directory is replaced by regeneration.

To regenerate both reference trees from the bucket, from the `docs-content`
repository root:

```bash
infisical run --env=prod --path=/repo/docs-runtime -- \
  node tools/typedoc_reference/generate_frontend_references.mjs
```

Set `DOCS_CONTENT_DIR` to write into another content checkout. The importer uses
existing `R2_ENDPOINT`, `R2_ACCESS_KEY_ID` / `R2_ASSETS_ACCESS_KEY_ID`, and
`R2_SECRET_ACCESS_KEY` / `R2_ASSETS_SECRET_ACCESS_KEY` configuration. It reads
`docs-content/release.json` and verifies both JSON reflection models under
`library-cache/schemas/depthai-viewer/<version>/` for every listed version before
replacing either reference tree. It applies semantic-version ordering, including
prerelease identifiers. It never uploads artifacts or changes the release index.

`typedoc_renderer.mjs` is a copy of `docs-runtime` `src/reference/typedoc.mjs`,
which renders these references on the live site. The copy only writes the
searchable snapshot and heading IDs into the generated pages, so the site stays
correct if the two drift. Keep `symbolSlug` identical to the runtime's: it names
the pages that the runtime's API cross-links point to.

The exporter uses stable public export names for page paths rather than private
source directories. Each generated page wraps a searchable Markdown snapshot in
`library-context` / `sdk-reference`. The runtime replaces that snapshot with the
selected immutable TypeDoc model, using the existing `?version=` selector. HTML,
`.md`, negotiated Markdown, and agent responses use the same transformed tree.
The importer also writes `config/frontend-libraries-release.json` for content
builds; selectors read the live bucket-root index rather than that snapshot.

For isolated local tests, `FRONTEND_ARTIFACTS_DIR` can point to a directory with
`release.json` and the same `library-cache/...` layout. Fixture-based runs print
that they do not constitute bucket verification. Do not publish fixture output.
The generator's tests use such fixtures:

```bash
node --test tools/typedoc_reference/tests/generate_frontend_references.test.mjs
```

Viewer Common's model covers the main entry point. `/visualizer` and `/vite` are
not separately configured documentation entry points. The models are uploaded by
the "Upload TypeDoc references" workflow in `depthai-web-viewer`, which also
adds each version to the bucket's `release.json`.

To retain the verified models for Worker integration tests, set
`FRONTEND_ARTIFACTS_CACHE_DIR` to an ignored local directory during the R2 import.
This writes exactly the downloaded bytes, using the bucket object layout.
