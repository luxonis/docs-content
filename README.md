# Luxonis Docs Content

This repository owns Luxonis documentation content and content-owned assets. Runtime code, React components, Worker deployment code, and shared rendering logic live in [`docs-runtime`](https://github.com/luxonis/docs-runtime).

## What belongs here

Content-owned inputs include:

```text
docs/        authored Markdoc pages and navigation _data.toml files
partials/    reusable Markdoc snippets
assets/      images, fonts, robots.txt, and other content assets
flows/       flow diagrams
charts/      chart data
faqs/        FAQ content
swaggers/    OpenAPI/Swagger inputs
config/      content/site configuration consumed by the bundle builder
```

Do not add runtime React/Worker code here.

## Requirements

- Node.js 22+
- npm
- Docker, for the full website dev server

Install dependencies:

```bash
npm ci
```

## Local checks and bundle build

Validate content and build the content bundle:

```bash
npm run check
```

Equivalent to:

```bash
npm run validate
npm run build
```

The bundle is written to:

```text
dist/content-bundle/
```

The bundle currently includes the copied content tree plus generated runtime artifacts such as navigation, routing/frontmatter metadata, `llms.txt`, and `product-catalog.json`.

## Local authoring / website preview

The current split-repo development flow uses the runtime repo tooling, not a published `ghcr.io/luxonis/docs-runtime-preview` image.

From `docs-content`, run:

```bash
npm run dev:website
```

or, for compatibility with the old docs workflow:

```bash
./start.sh develop
```

Both commands use the `runtime/` submodule. On each start, `./start.sh` initializes it and updates it to `origin/main` when the submodule has no local changes. The effective command is:

```bash
node runtime/tools/dev-website.mjs --content-dir . --scaffold-dir ../docs develop
```

That script creates a Docker sandbox from the sibling legacy `../docs` checkout, live-mounts this content repo into it, live-mounts runtime files from the `runtime/` submodule, installs/caches dependencies in Docker volumes, and serves the site at:

```text
http://localhost:3000
```

Common options:

```bash
PORT=3001 npm run dev:website
npm run dev:website -- --build-markdown
npm run dev:website -- site-check
./start.sh site-check
```

Useful environment variables:

```text
PORT=3000                                 # host port
DEV_WEBSITE_IMAGE=docker.io/library/node:22-alpine
DOCS_DEV_BUILD_MARKDOWN=true             # generate markdown/LLM artifacts in dev
```

The dev server uses the legacy docs watcher and websocket reload path. Edits under mounted content/runtime paths should trigger a document rebuild and browser reload.

## Preview deployments

Pull requests run `.github/workflows/publish-preview.yml`.

The workflow:

1. Installs dependencies.
2. Reads the latest production runtime alias from R2.
3. Builds a preview content bundle.
4. Uploads it to R2 under:

```text
previews/content-pr-<pr-number>-<short-sha>/
```

5. Comments a preview URL:

```text
https://content-pr-<pr-number>-<short-sha>.preview.docs.luxonis.com/
```

The shared production Worker serves the preview bundle; no separate Worker is deployed for content PRs.

## Production publishing

Pushes to `main` and manual workflow runs publish production content via `.github/workflows/publish-production.yml`.

The workflow:

1. Builds the content bundle with `CONTENT_BUNDLE_TYPE=production`.
2. Uploads immutable release files to:

```text
releases/<git-sha>/
```

3. Updates the production alias:

```text
aliases/production.json
```

The Worker reads this alias to resolve production content.

## R2/Cloudflare configuration

Required secrets:

```text
CLOUDFLARE_ACCOUNT_ID
R2_ENDPOINT
R2_ACCESS_KEY_ID
R2_SECRET_ACCESS_KEY
```

The workflows also accept legacy fallback secret names:

```text
R2_ASSETS_ACCESS_KEY_ID
R2_ASSETS_SECRET_ACCESS_KEY
```

Common variables:

```text
DOCS_CONTENT_BUCKET=docs-content
DOCS_PREVIEW_BASE_DOMAIN=preview.docs.luxonis.com
DOCS_PRODUCTION_ALIAS_KEY=aliases/production.json
DOCS_RUNTIME_DATA_BUCKET=docs-runtime-data
DOCS_RUNTIME_PRODUCTION_ALIAS_KEY=aliases/production-runtime.json
R2_UPLOAD_CONCURRENCY=12    # preview default; production uses 24
R2_UPLOAD_RETRIES=5
```

## Development submodule

`docs-runtime` is linked as a convenience submodule at:

```text
runtime/
```

Initialize manually if needed:

```bash
git submodule update --init --recursive
```

CI and production publishing do not depend on this submodule for serving content; they publish R2 bundles consumed by the deployed runtime Worker.
