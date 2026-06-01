# Flow Component Knowledge

Use this note when you need to add or edit a `{% flow %}` diagram

## What the flow component is

- Markdoc tag: `{% flow file="..." /%}` or `{% flow file="..." type="json" /%}`
- Tag implementation: [src/schema/tags/flow.ts](../src/schema/tags/flow.ts:1)
- Shared schema: [src/types/flow.types.ts](../src/types/flow.types.ts:1)
- Renderer: [src/site/components/Flow.tsx](../src/site/components/Flow.tsx:1)
- Source files live under [`flows/`](../flows)

## When to use it

- Use `flow` when the diagram is the main mental model of the page, not just decoration.
- It works well for architecture diagrams, lane diagrams, and compact system relationships.
- Do not reach for it automatically for every concept page. If short prose or a static image would communicate faster, prefer that.

## Authoring model

- `toml` flow files are hand-authored layout definitions.
- `json` flow files are mostly used for generated pipeline diagrams.
- The schema supports node types: `default`, `input`, `output`, `text`, `standalone`, `custom_handles`, `custom_handels_with_labels`, and `group`.
- For most docs diagrams, `default`, `text`, and `standalone` are enough.

## Practical diagram rules

- Keep labels short. React Flow scales the whole diagram to fit the article column, so verbose node copy becomes unreadable quickly.
- Prefer 3-6 nodes for conceptual docs diagrams.
- Use lane/container nodes (`standalone`) as background columns for architecture diagrams.
- Put the important reading order in the diagram geometry, not only in the prose around it.
- If a diagram is meant to reinforce prose, keep it simpler than the prose.

## Handles and edge routing

- `sourcePosition` and `targetPosition` matter more than people expect. Wrong side selection is the fastest way to get arrows running through card content.
- For left-to-right flows, default nodes often want `sourcePosition = "right"` and `targetPosition = "left"`.
- For return paths or nested flows, use `top`/`left` or `top`/`right` deliberately so the connector runs in gutters instead of through labels.
- Use `straight` for simple directional links.
- Use `smoothstep` when you need elbow-like routing to avoid overlapping nodes.

## Arrow stacking and React Flow behavior

- This repo now uses `@xyflow/react` v12.
- Edges render below nodes by default unless stacking is controlled.
- The shared renderer currently sets manual edge stacking in [Flow.tsx](../src/site/components/Flow.tsx:344). Check that before debugging a specific diagram.
- If arrows appear behind cards, first inspect:
  - edge `zIndex`
  - `ReactFlow` `defaultEdgeOptions`
  - `zIndexMode="manual"`
  - node handle positions
- Do not assume a stacking bug is only a renderer bug. In this repo, several “arrow behind content” problems were actually caused by bad handle placement that routed connectors through nodes.

## Visual verification workflow

- Always inspect real rendering after adding or changing a flow.
- Preferred workflow in this repo:
  1. open the page in the dev server
  2. use `agent-browser` to capture a screenshot
  3. inspect the screenshot before making more edits
- Do not trust the TOML alone. Small coordinate or handle changes can produce very different rendered paths.

## Stripe-style architecture diagrams

- If you want a Stripe-like lane diagram:
  - create 3 broad `standalone` lane backgrounds
  - add short `text` headings
  - use compact `default` nodes inside each lane
  - keep node labels under roughly 2 lines
  - use muted connector strokes and proper arrowheads
- The closest in-repo example from this session is:
  - page: [docs/cloud/api/guides/integration-architecture.mdoc](../docs/cloud/api/guides/integration-architecture.mdoc:1)
  - flow file: [flows/cloud.api.integration-architecture.toml](../flows/cloud.api.integration-architecture.toml:1)

## Common mistakes

- Overfilling the diagram with paragraph-length labels.
- Putting frontend libraries or rendering primitives into the wrong ownership lane.
- Using identical left/right handles for all nodes and then wondering why arrows cut through boxes.
- Fixing every visual problem with `zIndex` instead of first fixing routing.
- Making a diagram wide enough that React Flow scales it down to unreadable text.

## Fast checklist

- Is `flow` the right component for this page?
- Are the labels short enough to survive scaling?
- Do the lanes reflect real product ownership?
- Do the edge handles match the intended arrow direction?
- Do arrows stay in gutters instead of crossing node text?
- Did you check the rendered page with `agent-browser`?
