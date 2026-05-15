# Prompting Guide

This guide is for human operators working with coding/documentation agents in this repo.

It is optimized for Codex-style GPT agents that can inspect the local repo, edit files, run shell commands, and verify rendered output locally.

## Operator setup

Before using an agent heavily in this repo, set up the local environment in the recommended way.

### Install `agent-browser`

Install:

- `https://agent-browser.dev/`

This repo works best when the agent can inspect rendered pages with `agent-browser`.

### Preferred dev-server workflow

Do not use `./start.sh`.

That path is not recommended because it can mess up file permissions and make the agent less effective when reading, editing, and verifying files locally.

Use this workflow instead:

1. Install `nvm`:
   - `https://github.com/nvm-sh/nvm`
2. In the repo root, run:

```bash
nvm use
```

3. Enable Corepack once on the machine:

```bash
corepack enable
```

4. Build the CLI once, or again when TypeScript code changes:

```bash
yarn run build-cli
```

5. Run the local dev server:

```bash
yarn cli develop
```

When prompting agents for visual checks, assume the local dev server is running at:

- `http://127.0.0.1:3000`

The working style in this docs repo is:

- short prompts
- exact page references
- concrete complaints or goals
- repeated grounding in `_demo`
- local verification in `agent-browser`
- a local dev server already running when visual checks matter

The more your prompt looks like that, the better the result.

## Core rules

- Always point to the exact page or file.
- Say what feels wrong in plain language.
- Tell the agent to use `_demo` pages as the pattern source.
- Tell the agent to verify in `agent-browser` when layout or visuals matter.
- Keep prompts direct. Do not write long speculative briefs unless you actually want a brainstorm.
- For existing pages, prefer edit-first prompts.
- For new pages or major rewrites, require a brainstorm and PRD first.

## Default repo assumptions

When prompting, assume the agent should:

- inspect local files first
- use `_demo` pages and `docs/_demo/docs-ux-playbook.mdoc` as the pattern authority
- use `/home/filip/.cargo/bin/agent-browser`
- use `http://127.0.0.1:3000` for rendered-page checks
- keep changes aligned with existing components instead of inventing new ones

If any of those assumptions are not true for the session, say so explicitly.

## How to prompt for modifying existing content

Use this flow when the page already exists and you want the agent to improve or fix it.

### Good prompt shape

Include:

- exact route or file
- what is wrong
- what direction to take instead
- `_demo` as the reference set
- `agent-browser` if rendering matters

### Example prompts

```text
on the page /cloud/features/application-management/ we have large banner `Deployment scope today`, thats not good idea imo
use `_demo` patterns and make it more public-facing
verify in agent-browser
```

```text
on `cloud/features/application-management/manage-applications/`
fix the screenshot usage on the top image
then assess the `Installing Applications` section based on `_demo`
use `agent-browser` on http://127.0.0.1:3000
```

```text
on `cloud/features/event-storage/snaps/`
fix screenshot usage / missing caption
then refactor the page so it matches established `_demo` concept-page patterns
verify rendered result
```

### What to ask for explicitly

- `fix screenshot usage`
- `remove this section`
- `rewrite this intro`
- `make this more public-facing`
- `assess against _demo patterns`
- `refactor this into a task guide / concept page / reference page`
- `verify in agent-browser`

### What works well

- Name the visible problem, not just the component.
- If something feels internally worded, say that.
- If hierarchy is wrong, say which heading or block is competing.
- If a page mixes jobs, tell the agent which job should dominate.

### When to ask for recommendations first

If the change is structural but you are not sure about the target shape, ask:

```text
look at the content of this page and based on established `_demo` patterns, suggest what you would change
```

Then, once you agree:

```text
go ahead
```

That two-step flow works well for bigger page refactors.

## How to prompt for writing new content

New content should not start with direct implementation.

It must start with a brainstorm session, then a PRD/plan file, then a separate implementation session.

This is the main workflow difference from editing existing pages.

## Required workflow for new pages

### Session 1: Brainstorm and plan

Ask the agent to:

- review relevant local context
- identify the correct `_demo` page type
- ask any necessary clarifying questions
- produce a PRD/plan as a Markdown file in the repo
- stop after the PRD is written

Use the `prompts/` directory for these planning files.

Recommended filename:

```text
prompts/YYYY-MM-DD-<slug>-prd.md
```

Example:

```text
prompts/2026-04-12-hubai-model-cards-prd.md
```

### Session 2: Implement from PRD

Start a new agent session.

Tell the agent to:

- read the PRD file first
- treat it as the implementation source of truth
- use `_demo` as the pattern reference
- implement the page content
- verify rendering in `agent-browser`

### Why split it

This avoids two common failures:

- the agent improvises page structure while writing
- the operator and agent disagree late, after too much content is already written

## Example prompts for new content

### Brainstorm / PRD session

```text
we need a new page for /cloud/hubai/<new-page>/
the page should explain <what the page is about> and help readers <what they should be able to do or understand>
do not write the page yet

first, inspect local context and relevant `_demo` patterns
then brainstorm the right page type and structure
ask me anything important that is unclear
write a PRD as markdown to `prompts/2026-04-12-<slug>-prd.md`
stop after the PRD is written
```

### Implementation session

```text
implement the new page from `prompts/2026-04-12-<slug>-prd.md`
use `_demo` as the pattern authority
verify the rendered result with `/home/filip/.cargo/bin/agent-browser` on http://127.0.0.1:3000
```

## What a good PRD should contain

For docs pages, the PRD should usually include:

- page goal
- target reader
- page type
- recommended `_demo` references
- exact section outline
- component plan
- content boundaries
- known open questions
- illustration/media needs, if any

Keep it practical. It does not need product-management theater.

## Page-type framing to use in prompts

When useful, tell the agent which of these shapes you think the page should resemble:

- `concept page`
- `task guide`
- `reference page`
- `tool page`
- `landing page`
- `troubleshooting page`

If you are unsure, ask the agent to decide from `_demo`.

## `_demo` should be treated as the style authority

Say this directly when needed:

```text
use `_demo` as the reference set
```

Useful anchor files:

- `docs/_demo/docs-ux-playbook.mdoc`
- `docs/_demo/reference.mdoc`
- `docs/_demo/procedure.mdoc`
- `docs/_demo/moonbase-device-onboarding.mdoc`
- `docs/_demo/nebula-console.mdoc`
- `docs/_demo/snack-cannon-reference.mdoc`
- `docs/_demo/banana-peel-slam.mdoc`

Use those names in prompts when you want a specific shape.

## Visual verification prompts

If the page has layout, hierarchy, screenshots, cards, sidebars, or spacing issues, require a rendered check.

Example:

```text
use `/home/filip/.cargo/bin/agent-browser` to inspect http://127.0.0.1:3000/cloud/features/application-management/manage-applications/
compare it against `_demo`
then recommend changes and implement them
```

If you already have the local dev server running, say so once near the start.

## Guidance for screenshot fixes

When asking for screenshot cleanup, be explicit:

```text
fix screenshot usage / missing caption
```

That should usually lead to:

- `screenshot=true`
- `preview=true` when appropriate
- `alt`
- `caption`

For product UI captures, that is the default expectation in this repo.

## Guidance for illustration generation

Use this workflow when the page needs a new docs-style illustration.

Do not ask the agent to jump straight into an image prompt.

Start with a visual concept plan.

### Required references

The local illustration references already exist in `prompts/`.

Start with:

- `prompts/2026-04-12-1148-docs-illustration-playbook.md`
- `prompts/2026-04-12-1220-demo-illustrations.md`

Those files show:

- the preferred docs illustration aesthetic
- the concept-planning process
- prompt structure
- negative constraints
- successful command examples

### Required tool

Use:

```text
tools/gen-image.py
```

It:

- sends a prompt to OpenRouter
- accepts optional reference images via `-i`
- always saves WebP output

### Required command shape

Use the local pattern from the illustration playbook:

```bash
hven run luxonis-openrouter -- python3 tools/gen-image.py --aspect-ratio 16:9 --quality 2K "<PROMPT>" /tmp/generated.webp -i <style-ref> -i <shape-ref>
```

### Illustration prompting rules

Tell the agent to:

- write a mini visual concept plan first
- use existing prompt references from `prompts/`
- attach style references and hardware-shape references
- keep prompts visually concrete
- avoid broad conceptual wording with no visible shapes
- copy the asset into the repo only after review

### Example operator prompt for illustrations

```text
we need a new docs illustration for /cloud/<section>/
do not start with the final prompt

first read:
- `prompts/2026-04-12-1148-docs-illustration-playbook.md`
- `prompts/2026-04-12-1220-demo-illustrations.md`

then write a short visual concept plan in markdown under `prompts/`
after that, generate 1-2 candidate prompts and run `tools/gen-image.py` with the right reference images
show me the chosen output and wire it into the page only after review
```

## Prompt patterns that usually work badly

Avoid prompts like:

- `make this page better`
- `improve docs`
- `rewrite this`
- `make it nicer`
- `fix the design`

These are too vague unless the page is tiny.

Also avoid asking for brand-new component invention unless you really want that. In this repo, the better move is usually:

```text
use existing `_demo` patterns and existing components
```

## Practical operator checklist

Before sending a prompt, check:

- Did I name the exact page?
- Did I describe the visible problem?
- Did I say whether I want suggestions first or implementation now?
- Did I mention `_demo`?
- Did I mention `agent-browser` if rendering matters?
- If this is new content, did I require a brainstorm + PRD first?
- If this is an illustration task, did I point to the local `prompts/` references and `tools/gen-image.py`?

## Short prompt templates

### Existing page, direct fix

```text
on `<page>`
<what is wrong>
use `_demo` patterns
verify in agent-browser
```

### Existing page, recommend then implement

```text
look at `<page>`
based on established `_demo` patterns, suggest what you would change
verify in agent-browser
```

Then:

```text
go ahead
```

### New page, PRD first

```text
we need a new page for `<page>`
do not write content yet
brainstorm first, use `_demo`, and write a PRD to `prompts/YYYY-MM-DD-<slug>-prd.md`
stop after the PRD
```

### New page, implementation from PRD

```text
implement `<page>` from `prompts/YYYY-MM-DD-<slug>-prd.md`
use `_demo` as the reference set
verify with agent-browser
```

### New illustration

```text
we need a new illustration for `<page>`
use the local `prompts/` illustration references
write a concept plan first
then generate with `tools/gen-image.py`
do not wire it into the page until reviewed
```
