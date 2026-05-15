# Luxonis Docs Content

This repository owns authored documentation content and content-owned assets.

The current source snapshot was copied from the legacy monolithic `docs/` tree.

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

The bundle currently preserves the legacy content paths and includes an inventory manifest. Markdoc static analysis and translated/pre-rendered artifacts will be wired in through `docs-runtime`/`docs-core` tooling as the split progresses.

## Full website dev mode

When `docs-content` and `docs-runtime` are siblings in the same workspace, preview the actual website with live reload via:

```bash
npm run dev:website
```

This starts the legacy docs dev server in Docker, but live-mounts this content repo and the sibling runtime repo into it. Open:

```text
http://localhost:3000
```

Edits to content and mounted runtime files should trigger the existing docs watcher/reload behavior.

## Bundle inspection dev mode

For debugging only, this repo also has a lightweight bundle inspector:

```bash
npm run dev:runtime
```

It builds `dist/content-bundle/` and exposes `/__bundle/manifest.json`, but it does not render the website.

For editor convenience, create a local symlink to the sibling runtime repo:

```bash
npm run dev:link-runtime
```

This creates `runtime -> ../docs-runtime`. It is ignored by git and is only for local development.

## Optional development submodule

`docs-runtime` can be checked out as an optional development submodule at `runtime/`, but release builds must use pinned published runtime/core artifacts or a pinned runtime preview image.

Example setup after remotes exist:

```bash
git submodule add <docs-runtime-remote> runtime
git submodule update --init --recursive
```
