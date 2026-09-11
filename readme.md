# Documentation Contribution Guidelines

Keep additions and updates consistent with the existing documentation. These guidelines help developers and AI agents decide where content belongs and how to write it.

## What belongs in public documentation

Include content intended for public use that helps users understand and use our devices and software. Internal workflows and team-only instructions belong in agent skills or internal GitHub documentation.

## Where content belongs

Extend the relevant existing page or section before creating a new one.

| Section | Content |
|---|---|
| **Hardware** | Mechanical design, mounting, power, connectors, interfaces, voltage levels, sensor and optical specifications, IMU, indicator lights, synchronization, strobe, calibration, operating limits, safety, and certifications. RVC2/RVC4 architecture and hardware capabilities also belong here. |
| **Software** | DepthAI functionality outside the hardware topics above, OAK API, oakctl, OS usage, AI model conversion and integration, and agents that help users work with the software. |

Device deployment placement remains open. For now, update existing deployment guides rather than creating a new entry point. If placement is unclear, ask the **documentation owner**.

## How to write a page

1. **Explain what it is and why it matters.** Describe the problem it solves and when a user would use it. Assume the reader is new to the topic.
2. **Check the surrounding documentation.** Read neighboring pages and sections before adding content. Make sure your addition fits their scope, structure, terminology, and level of detail.
3. **Show how to use it.** Examples are required. Prefer small, practical code samples or clear steps for hardware tasks.
4. **Include visual aids where useful.** Use diagrams, charts, images, GIFs, videos, or demonstrations to clarify the content and engage the reader.
5. **Then provide technical detail.** API references should support the explanation and examples, not replace them.

Write a clear **description** beneath the title: state what the page covers and what the reader can accomplish. An AI agent reading **llms.txt** should be able to identify the right page from this description.

Link to related guides and reference pages instead of duplicating their content. Where relevant, link to individual posts from the [Luxonis Blog on Discuss](https://discuss.luxonis.com/t/blog) for supporting explanations and demonstrations.

## Images and videos

- Use **WebP (`.webp`)** for images.
- Keep each **GIF under 10 MB** to limit documentation repository growth.
- Prefer hosting videos on the **Luxonis YouTube channel** and linking or embedding them in the documentation. Coordinate uploads with the channel owner.

## Versions

Documentation targets the **latest version**; there is no version-selection dropdown. When useful, state the minimum version required for a new feature, for example: “Available from DepthAI X.Y.Z.” Identify RVC platform support where relevant.

---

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

- Docker, for local website preview (`npm run dev:website` / `./start.sh develop`)
- Node.js 22+ and npm, for local content checks and bundle builds outside Docker

Install content dependencies when running checks/builds locally:

```bash
npm ci
```

## Checking external links

Validate that external (`http`/`https`) links in the content are not dead (HTTP 404/410):

```bash
npm run check:links
# or directly:
node scripts/check-external-links.mjs
```

With no arguments it scans the main content directories (`docs`, `partials`, `faqs`, `changelog`); pass file or directory paths to check a subset or to include other folders. The same check runs automatically on every PR (against the files the PR changes) and as a weekly full sweep, via `.github/workflows/external-links.yml`.

## Local authoring / website preview

The local preview uses the `runtime/` submodule from this repo. It does **not** require a sibling checkout of the legacy `luxonis/docs` repository.

From `docs-content`, run:

```bash
npm run dev:website
```

On Windows, run:

```powershell
npm run dev:website:win
```

or, for compatibility with the old docs workflow:

```bash
./start.sh develop
```

The Unix dev wrapper runs the runtime Worker in Docker. The Windows wrapper runs the same local Worker with Node.js, using `runtime/`, `DOCS_RUNTIME_DIR`, or a sibling `../docs-runtime` checkout. Both paths mount this content repo, build a file-backed local content bundle, and serve it at:

```text
http://127.0.0.1:3000
```

Local R2 upload is skipped. On the first run or after structural changes, the full content bundle is rebuilt. When a single `docs/**/*.mdoc` page changes, the dev server updates only that page in the local bundle and reloads connected browser clients over a dev WebSocket.

Useful environment variables:

```text
PORT=3000                                 # host/dev server port
DOCS_RUNTIME_DIR=runtime                  # runtime submodule path
CONTENT_RELEASE_ID=local                  # local content release id
DOCS_DEV_IMAGE=docker.io/library/node:22-alpine
DOCS_DEV_NO_DOCKER=1                      # run with local Node instead of Docker
DOCS_SKIP_RUNTIME_UPDATE=1                # do not update/checkout runtime submodule
DOCS_DEV_PROGRESS_MS=5000                 # progress log interval while builds run
```

Pressing `Ctrl+C` stops and removes the Docker container so the port is released.

## Syntax

__Markdoc__ (https://markdoc.dev/docs/syntax)

If using VSCode - install the extension from the marketplace: [VS Marketplace Link](https://marketplace.visualstudio.com/items?itemName=Stripe.markdoc-language-support)

It supports many things
->
 - [Nodes (aka components)](https://markdoc.dev/docs/nodes)
 - [Tags](https://markdoc.dev/docs/tags)
 - [Variables](https://markdoc.dev/docs/variables)
 - [Functions](https://markdoc.dev/docs/functions)


Runtime Markdoc schema and custom nodes live in the runtime submodule, mainly under [`runtime/packages/docs-core/src/schema/`](./runtime/packages/docs-core/src/schema/).

## Doing Screenshots

### Website
- use Chrome DevTools
- Toggle Device Toolbar
- set DPR to 3.0
- ensure all you are interested in is visible
- (three dots) - Capture full size screenshot

## Images

Convert to webp (which is widely supported except by IE). Use `cwebp` in `tools/`.

## Diagrams

Some of the diagrams are drawn with [Excalidraw VS Code plugin](https://marketplace.visualstudio.com/items?itemName=pomdtr.excalidraw-editor). If a file has a `.excalidraw.png` ending, you can edit it after installing this plugin. Its a preferred way of editing and adding diagrams.

## Naming conventions
 - All OAK camera names in docs should be written in "short marketing" naming style. All names in this style can be found in [this](https://docs.google.com/spreadsheets/d/10E2V1Di6QByx-1RaXrfumk7kdZ_nvTlmMeeoumW3bnM/edit?gid=0#gid=0) table. 

## Technical Details

### UI library

[Chakra UI](https://chakra-ui.com/docs/)

### API reference generator (doxygen)

-> generates Python & C++ API reference

Needs to be manually triggered in [Github Actions](https://github.com/luxonis/docs/actions/workflows/cron-libraries.yml) -> `Run Workflow`. After triggering you'll have to **wait at least for half an hour** before changes are deployed.

### Syntax
To see full syntax reference of Markdoc: https://app.clickup.com/9015044440/v/dc/8cndaar-5895/8cndaar-7295


### Full-Text search

https://github.com/wilsonzlin/edgesearch

### Translation Cache

On-demand translations are handled by the runtime Worker and runtime data buckets. Runtime translation code and configuration live in [`docs-runtime`](https://github.com/luxonis/docs-runtime), not in this content repository.

## Productivity

### Markdoc VSCode snippets

Use [Markdoc VSCode snippets](https://app.clickup.com/9015044440/v/dc/8cndaar-5895/8cndaar-16315) for faster development

### Open the current page in your browser

If the docs site is running on `http://localhost:3000` and you have a documentation file open in VS Code, you can open the corresponding page in your default browser by running the `Open current doc in browser` task from [`.vscode/tasks.json`](./.vscode/tasks.json).

To bind it to a keyboard shortcut, press `F1` and write and select `Open Keyboard Shortcuts (JSON)` and then add :

```json
  {
    "key": "ctrl+alt+o",
    "command": "workbench.action.tasks.runTask",
    "args": "Open current doc in browser"
  }
```

##  Test data

Create a folder `test-data` under `assets`.

Place there:
  - `agent-releases.json`
    - to mock list of agent versions
    - format is available at [robothub.luxonis.com/api/software-v3/depthai/agent](https://robothub.luxonis.com/api/software-v3/depthai/agent)
  - `robothub-frontend-components.json`
    - in `controller` repo, obtain by running
      ```bash
      yarn workspace @luxonis/agent run gen-doc:frontend-sdk-components
      ```
      output can be found at
      `agent/dist/analyzed_frontend-sdk-components.json`
  - `robothub-frontend-api.json`
    - in `controller` repo, obtain by running
      ```bash
      yarn workspace @luxonis/agent run gen-doc:frontend-sdk
      ```
      output can be found at
      `agent/dist/analyzed_frontend-sdk.json`
  - `robothub.json`
    - in `controller` repo, obtain by running
      ```bash
      yarn workspace @luxonis/agent run gen-doc:robothub
      ```
      output can be found at
      `agent/dist/robothub.json`

## Typesense Service

This repository uses Typesense for documentation search indexing, and the service is also retained because it supports embeddings generation for the AI chat product.

Run the local Typesense service by executing the following steps (Docker must be installed and running):

1. **Create Docker Volume (if not already created):**
   ```sh
   docker volume create typesense-db
   ```

2. **Set API Key:**
   The default API key is `xyz`, but it can be overridden by setting the `TYPESENSE_API_KEY` environment variable.

   To generate a random API key and store it in a `.env` file, run:
   ```sh
   echo "TYPESENSE_API_KEY=$(openssl rand -base64 32)" >> .env 
   ```

3. **Run the Typesense Server:**
   Replace `<YOUR_API_KEY>` with your actual API key in the following command:
   ```sh
   docker run --name typesense-db -d -p 8108:8108 --mount type=volume,src=typesense-db,target=/data typesense/typesense:0.25.0 --data-dir /data --api-key=<YOUR_API_KEY> --restart=always
   ```

4. **Check Server Status:**
   You can check the status of the server by visiting [http://localhost:8108/health](http://localhost:8108/health) in your browser.

5. **Build Search Indexes:**
   Search indexing is owned by the runtime/build pipeline. Use the runtime repository tooling for search index development.
