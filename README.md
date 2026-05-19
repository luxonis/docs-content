# Luxonis Docs Content

This repository owns authored documentation content and content-owned assets.

The current source snapshot was copied from the existing production docs content tree.

## Local authoring

Docs authors should not need host Node.js. Use Docker:

```bash
./start.sh develop
```

By default this uses:

```text
ghcr.io/luxonis/docs-runtime-preview:latest
```

Pin another runtime image with:

```bash
DOCS_RUNTIME_PREVIEW_IMAGE=ghcr.io/luxonis/docs-runtime-preview:<version> ./start.sh develop
```

## Content bundle

For local validation/build with host Node.js available:

```bash
npm run check
```

This writes a first-pass bundle to:

```text
dist/content-bundle/
```

The bundle currently preserves the existing content paths and includes an inventory manifest. Markdoc static analysis and translated/pre-rendered artifacts will be wired in through `docs-runtime`/`docs-core` tooling as the split progresses.

## Full website dev mode

When `docs-content` and `docs-runtime` are siblings in the same workspace, preview the actual website with live reload via:

```bash
npm run dev:website
```

This starts the current docs website dev server in Docker, but live-mounts this content repo and the sibling runtime repo into it. Open:

```text
http://localhost:3000
```

Edits to content and mounted runtime files should trigger the existing docs watcher/reload behavior.

Dev startup is cached with Docker named volumes for `node_modules` and npm cache. If `package.json` / `package-lock.json` did not change, npm install is skipped on later starts.

Markdown/LLM artifact generation is skipped by default in dev for faster content reloads. Enable it only when needed:

```bash
npm run dev:website -- --build-markdown
# or
DOCS_DEV_BUILD_MARKDOWN=true npm run dev:website
```

## Preview deployments

Pull requests publish content bundles to R2 under:

```text
previews/pr-<pull-request-number>-<git-sha>/
```

The preview URL posted to the PR uses the shared runtime Worker and preview hostname routing:

```text
https://pr-<pull-request-number>-<git-sha>.preview.docs.luxonis.com/
```

No separate Worker is deployed per PR. Paths after the hostname should match production paths.

Required GitHub secrets:

```text
CLOUDFLARE_API_TOKEN
CLOUDFLARE_ACCOUNT_ID
```

Optional GitHub variables:

```text
DOCS_CONTENT_BUCKET=docs-content
DOCS_PREVIEW_BASE_DOMAIN=preview.docs.luxonis.com
R2_UPLOAD_CONCURRENCY=16
```

`R2_UPLOAD_CONCURRENCY` controls parallel R2 uploads for preview bundles. Increase it if uploads are still too slow, or lower it if Cloudflare/npm starts rate limiting.

## Runtime submodule

`docs-runtime` is linked as a development submodule at `runtime/`:

```bash
git submodule update --init --recursive
```

Release builds should use pinned published runtime/core artifacts or a pinned runtime preview image.
