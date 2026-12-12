---
name: depthai-docs-style
description: House style for DepthAI concept and message pages in docs-content (the style of the ImgTransformations and Boxes Across Frames pages). Use when writing or reviewing a page under docs/software-v3/depthai, especially messages and nodes, or when asked to "write it like the ImgTransformations page".
---

# DepthAI docs style

Reference pages that show this style:

- `docs/software-v3/depthai/depthai-components/messages/img_transformations/_index.mdoc` (overview)
- `docs/software-v3/depthai/depthai-components/messages/img_transformations/boxes_across_frames.mdoc` (child page)

Read both before you write. `AGENTS.md` still applies: Markdoc tags, `article://` links, and `_data.toml` updates.

## Workflow

1. **Read the source first.** Find the API in `depthai-core` (headers in `include/depthai/...`, Python bindings in `bindings/python`). Document only what the code does in a released version. Hide features that are not released yet behind an HTML comment: `<!-- TODO: uncomment when depthai-core PR #NNNN is in a release. ... -->`.
2. **Measure every number.** Run each example with the `depthai` Python package and copy the printed values into the page. Do not estimate or round in your head. Put the version you measured with in the PR description.
3. **Write the page** with the structure and sentence rules below.
4. **Make the figures** from the same measured data (see Figures).
5. **Check it.** Run `npm run validate` and `npm run build`. Open the page in the PR preview that the bot posts.

## Page structure

### Overview page (one concept or message)

1. Frontmatter `title` and `description`. The description is one sentence on what the thing lets the user do.
2. `# Title`, the same as `title`.
3. **Problem first.** Open with what the user actually receives and why that is a problem. Then introduce the concept as the answer, with one mental model in bold (for example, "the **virtual camera** of the image").
4. One figure of the mental model.
5. "With it you can:" followed by bullets. Each bullet starts with a **bold task**, then "for example ..." with concrete sizes or devices.
6. A "What X stores" table with the columns Data | Read with | Meaning, then a short Python snippet that reads each field.
7. One `##` section per task. Name each section after what the user does ("Moving points and boxes between cameras"), not after an API. Inside each section, use this order: the problem in 1–2 sentences, the figure, what the figure shows (with numbers), the code, and an alert for the caveats.
8. `{% partial file="software/footer-short" /%}` at the end.

### Child page (deep dive)

Use a child page when a detail is too long for the overview. Turn the page into a folder: move it to `<name>/_index.mdoc`, add the child, and create `<name>/_data.toml` with `sidebar_name` and the child in `children_order`. Link to the child from the matching alert on the overview page.

1. Open by continuing the overview's example ("On the X page, the network found ..."), and reuse its figure.
2. Say what the page covers and when the details matter.
3. Add an "In short:" bullet list with the rules a reader needs if they stop reading there.
4. Reference sections, each with a table, a figure and the measured numbers.
5. Known wrong results go in `warning` alerts. Each warning names the safe call to use instead.
6. End with "Good practices" as a **Do:** list and an **Avoid:** list.

### Scope

- Keep one concept per page. When another message uses the concept, add a short "Where X is used" table that links to the other page (Message | one-line description). Do not document the other message here. Its own page owns those details.
- Do not mention internal tooling, generator scripts or debugging history on the page.

## Running example

- Pick one concrete scene and reuse it on every page of the topic, for example a person in a preview or a 200 × 100 px parcel in an 800 × 500 image.
- Give the example object features that make orientation and mirroring visible, such as a tape stripe and a label sticker.
- Every figure and every number on the page comes from that scene.

## Terminology

- Define each term once and do not switch to a synonym. If a word could mean two things, pick one meaning and state it. Example: the **parcel** is the object, and a **rectangle** is the `RotatedRect` that describes it. "Bounding box" means only the detection field.
- Use the API name in backticks for API objects (`RotatedRect`, `getOuterRectInFrame(W, H)`). Use plain words for concepts.
- Use the same verbs throughout a topic. The ImgTransformations pages use "turn" (not rotate/spin), "map" (move a point or rectangle to another image) and "image" (not frame, except in API names and in existing page titles such as "Boxes Across Frames").
- Follow product names from `AGENTS.md` (Luxonis Hub, Hub AI).

## Sentences

Write in simplified technical English for a reader whose first language is not English.

- Keep sentences short and put one idea in each. Prefer under 20 words.
- Use the present tense, active voice and "you".
- Write "A turn of 60° gives −30°", not "It should be noted that rotating by 60 degrees will result in ...".
- Explain math in words first. Add a formula or pseudo-code only if the words are not enough.
- Bold only the one fact per paragraph that readers must not miss.
- Cut filler: "simply", "just", "easily", "powerful", "seamless", "note that", "in order to".
- No em dashes in prose. Use a period or a colon.

## Numbers and units

- Use real symbols: `×` for sizes (800 × 500), `−` for negative numbers (−20°), `°` for degrees, `≤` and `≠`.
- Always give a unit: px, mm, °. State whether a value is normalized or in pixels.
- Quote measured values with the precision the API returns (223.21 × 186.60 px), and give both the right and the wrong result when you document a pitfall.

## Tables

- Use `{% table %}` for any list of API calls, fields or messages. Use 2–3 columns with short headers: Field | Meaning, Function | Behavior, Message | Rectangles.
- Put one sentence or fragment in each cell. Link node and message names with `{% link href="article://..." %}`.

## Alerts

- `warning`: a result that is wrong or surprising. The title names the problem in plain words ("The width side is not kept"). The body explains why, then names the safe call.
- `info`: a side note or a pointer to a child page.
- Use at most one alert per `##` section. Merge related caveats into one alert.

## Code

- Python first. Keep a snippet to 3–15 lines and show only the calls that the section explains.
- Align the trailing comments in a column. Each comment states a unit or what the value is (`# normalized`, `# depth in mm`).
- Use only calls that exist in the released Python bindings. Check them in `depthai-core` and run them.

## Figures

- Use WebP only, in `assets/static/images/software/depthai/<topic>/<kebab-name>.webp`. Render at 2× with quality 90.
- Draw figures from the measured data, not by hand. Keep the generator script out of this repo: attach it to the PR (description or a linked gist) so the next author can rerun it.
- Keep a consistent visual language across a topic: the same background scene, the same colors for the same meaning (for example, orange for the width side, a dashed outline for the source, blue for the result), and a legend when there are more than two marks.
- After every figure, add one sentence that says what to look at, with its numbers.
- Leave out a figure that needs a paragraph to explain. A table or a set of small tiles is often clearer than a chart.

## Review checklist

- [ ] Every number was measured, and the version is in the PR description.
- [ ] Each term keeps one meaning on the whole page.
- [ ] Each warning names the safe call.
- [ ] No details that belong to another message's page.
- [ ] No references to tools, scripts or history that readers cannot see.
- [ ] Images are WebP and all `article://` links resolve.
- [ ] `_data.toml` lists every new page.
- [ ] `npm run validate` and `npm run build` pass.
