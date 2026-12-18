# Agents Instructions

This repository represent the documentation of Luxonis. It covers wide range of topics from software to hardware.

## Folder Structure

 - assets - contains static assets like images, fonts, videos, etc.
 - changelog - is a special resource folder for automatically generated changelogs
 - charts - contains charts for the documentation
 - config - contains configuration files for the documentation
 - docs - contains the documentation itself (folder structure represents the URL structure)
 - faqs - contains frequently asked questions
 - flows - contains flow diagrams that can be used in the documentation
 - partials - contains partials that can be used in the documentation
 - src - contains the source code of the documentation (used to render the documentation)
 - tools - contains tools used to aid with maintaining/generating the documentation
 - `@knowledge/flow-component.md` - practical guidance for authoring and debugging `{% flow %}` diagrams with the shared React Flow component
 - `tools/gen-image.py` - generates images with OpenRouter from a prompt plus optional reference images and always saves WebP output

## Documentation files

Documentation files are written in [Mardoc](https://markdoc.dev) format.
Markdoc is a Markdown-based document format and a framework for content publishing. It was designed internally at Stripe to meet the needs of our user-facing product documentation. Markdoc extends Markdown with a custom syntax for tags and annotations, providing a way to tailor content to individual users and introduce interactive elements.

### Syntax
Markdoc syntax is a superset of Markdown, specifically the CommonMark specification. Markdoc adds a few extensions to the syntax, such as tags and annotations, which we describe below. These extensions enable Markdoc's powerful extensibility model.

```markdoc
# Headers

**Bold**

_Italic_

[Links](/docs/nodes)

![Images](/logo.svg)

Lists
- Item 1
- Item 1
- Item 1

> Quotes

`Inline code`

```
Code fences
```
```

#### Tags
Tags are the main syntactic extension that Markdoc adds on top of Markdown. Each tag is enclosed with {% and %}, and includes the tag name, attributes, and the content body.

```markdoc
{% tag-name attr="value" %}
Content
{% /tag-name %}

{% city
   index=0
   name="San Francisco"
   deleted=false
   coordinates=[1, 4, 9]
   meta={id: "id_123"} 
   color=$color /%}

{% table %}
- Function {% width="25%" %}
- Returns  {% colspan=2 %}
- Example  {% align="right" %}
{% /table %}
```

### Luxonis documentation tags
All tags are defined in the `src/schema/tags` folder.

## Tag reference (AI quick sheet)
Each entry lists the Markdoc tag name, rendered component, allowed children, and notable attributes/defaults.

#### [`accordion.ts`](src/schema/tags/accordion.ts)
- `accordion` → `Accordion`; children: `accordion-item`; attributes: `numbered` (Boolean, default `true`), `expandAll` (Boolean, default `true`).
- `accordion-item` → `AccordionItem`; children: block + inline content; attributes: `title` (String, required).

#### [`alert.ts`](src/schema/tags/alert.ts)
- `alert` → `Alert`; children: block + inline; attributes: `icon` (Boolean, default `true`), `status` (String, default `info`, allowed `error|success|warning|info`), `variant` (String, default `subtle`, allowed `subtle|solid|left-accent|top-accent`), `title` (String, optional).

#### [`assumption.ts`](src/schema/tags/assumption.ts)
- `assumption` → `Assumption`; no children or attributes enforced.

#### [`badge.ts`](src/schema/tags/badge.ts)
- `badge` → `Badge`; inline children; attributes: `variant` (String, default `default`, allowed `default|secondary|destructive|outline`), `kind` (String, optional, allowed `class|function|data`; coloured API-reference member badge readable in light and dark themes, overrides `variant`).

#### [`button.ts`](src/schema/tags/button.ts)
- `link-button` → `LinkButton`; self-closing; attributes: `href` (String, required), `text` (String, required), `colorScheme` (String, default `brand`, Chakra palette options), `isDisabled` (Boolean, default `false`), `newTab` (Boolean, default `false`), `size` (`lg|md|sm|xs`, default `md`), `variant` (`ghost|outline|solid|link|unstyled`, default `solid`).

#### [`card.ts`](src/schema/tags/card.ts)
- `card` → `MarkdocCard`; children: paragraphs, tags, lists; attributes: `size` (`sm|md|lg`, default `md`), `variant` (`elevated|outline|filled|unstyled`, default `elevated`), `bgImage`, `h`, `href` (Strings).
- `large-card` → `LargeCard`; children: transformed block content; attributes: `title`, `titleImageSrc`, `subtitle`, `variant` (`primary|secondary`), `action` ({ text, href }), `image` (image attrs), `noPadding` (Boolean), `quickLink` (Boolean). Validates nested link HREFs.
- `link-card` → `LinkCard`; self-closing; attributes: `href` (String, required, validated), `title`, `badge`, `text`, `image-src`, `image-alt` (Strings, optional; image source auto-translated).
- `large-nav-card` → `LargeNavCard`; self-closing; attributes: `href` (String, required, validated), `primary` (Boolean, default `false`), `icon` (String, required), `title` (String or Array coerced to string array, required), `text` (String, optional).

#### [`changelog-entries.ts`](src/schema/tags/changelog-entries.ts)
- `robot-hub-changelog-entries` → expands partial `changelog-entry.mdoc` per entry; self-closing; attributes: `entries` (Array of changelog metadata, required), `config` (Object mapping component names to `public_name`, required). Injects helper `changelogComponentName` for templates.

#### [`code-examples.ts`](src/schema/tags/code-examples.ts)
- `code-examples` → `CodeExamples`; children: only `code-example`; aggregates fence payloads or fetches remote source via `src-url`; attributes: passthrough (e.g., layout props).
- `code-example` → fenced example descriptor; children: single ````fence````; attributes: `name` (String, required). Fence may declare `src-url` for remote retrieval.

#### [`collapse.ts`](src/schema/tags/collapse.ts)
- `collapse` → `Collapse`; children: block + inline; attributes: `title` (String, required).

#### [`connectors.ts`](src/schema/tags/connectors.ts)
- `connectors` → `Connectors`; self-closing; attributes: `which` (Array of connector identifiers) to filter display.
- `connector` → `Connector`; self-closing; attributes: `which` (String) to target a specific connector depiction.

#### [`depthai-node.ts`](src/schema/tags/depthai-node.ts)
- `depthai-node` → `DepthaiNode`; self-closing; attributes: `titles` (Array), `inputs`/`outputs` (Arrays of { label, url? }). Input/output URLs validated via shared link checker.

#### [`device-pick-panel.ts`](src/schema/tags/device-pick-panel.ts)
- `device-pick-panel` → `DevicePickPanel`; children: `option` / `fallback` pseudo-tags. Each `option` must provide `partial="<file>"` (looked up in configured partials) and optional `match` object; `fallback` supplies default partial. Component receives `options` array + `fallback` content for runtime selection.

#### [`faq.ts`](src/schema/tags/faq.ts)
- `faq-results` → `FaqResults`; children become rendered result entries; optional `fallback` child (tag) captured for empty states.

#### [`features.ts`](src/schema/tags/features.ts)
- `features` → `Features`; children: only `features-item`; attributes: `title`, `subtitle`, `image-src` (auto-translated).
- `features-item` → `FeaturesItem`; self-closing; attributes: `title`, `subtitle`, `link-text`, `link-to` (Strings).

#### [`flow.ts`](src/schema/tags/flow.ts)
- `flow` → `Flow`; attributes: `file` (String, required; resolved under `/flows/<file>.<type>`), `type` (`toml|json`, default `toml`). Parses graph description, generates nodes/edges + `config.height` based on node count; throws if schema validation fails.

#### [`formula.ts`](src/schema/tags/formula.ts)
- `formula` → `Formula`; self-closing; attributes: `latex` (String, required). Children are still transformed to support inline annotations but component renders LaTeX payload.

#### [`header.ts`](src/schema/tags/header.ts)
- `header` → `Header`; children: automatic unwrap if a single wrapper node; attributes: pass-through for layout variants.

#### [`in-sidebar.ts`](src/schema/tags/in-sidebar.ts)
- `in-sidebar` → `InSidebarContent` marker; children captured and later injected into sidebar slot. No attributes.

#### [`inline.ts`](src/schema/tags/inline.ts)
- `inline-device-name` → `InlineDeviceName`; inline + self-closing; attributes: none.

#### [`jupyterNotebook.ts`](src/schema/tags/jupyterNotebook.ts)
- `jupyter-notebook` → `JupyterNotebook`; self-closing; attributes: `src` (String, required, points to rendered notebook resource). Children ignored beyond validation.

#### [`layout.ts`](src/schema/tags/layout.ts)
- `horizontal` → `Horizontal`; children: tags, paragraphs, headings, lists; attributes: `layout` (`equal|start-and-wrap`, default `equal`).
- `vertical` → `Vertical`; children: tags, paragraphs, headings, lists; attributes: `align` (`stretch|center`, default `equal` fallback), `gap` (`small|default|large`, default `default`).
- `grid` → `Grid`; children: transformed block content; attributes: `style` (`6-6|8-4|10-2|4-4-4|3-3-3-3`, required), `gap` (`small|default|large`, default `default`), `fullWidth` (Boolean, default `false`).

#### [`legend.ts`](src/schema/tags/legend.ts)
- `legend` → `LegendBlock`; children: nested legend items; attributes: none.
- `legend-item` → `LegendItem`; children: block + inline; attributes: `for` (Number, required) to associate legend entry with diagram references.

#### [`line-chart.ts`](src/schema/tags/line-chart.ts)
- `line-chart` → `LineChart`; attributes: `file` (String, required; resolves `charts/<file>.json`), `height` (String, optional), plus optional `width`. Validates JSON via `LineChartSchema` and normalizes numeric series.

#### [`marker-size-calculator.ts`](src/schema/tags/marker-size-calculator.ts)
- `marker-size-calculator` → `MarkerSizeCalculator`; self-closing; no attributes. Interactive calibration marker print-size calculator.

#### [`loop.ts`](src/schema/tags/loop.ts)
- `loop` → inline transformer; attributes: `data` (Array/Object, required), `partial` (String, required). Iterates over `data`, instantiates `{% partial file="..." variables={ item } /%}` for each element, flattening the rendered nodes.

#### [`mobile-hidden.ts`](src/schema/tags/mobile-hidden.ts)
- `mobile-hidden` → `MobileHidden`; wraps content hidden on mobile breakpoints. No attributes.

#### [`notFound.ts`](src/schema/tags/notFound.ts)
- `not-found` → `NotFoundPage`; self-closing; no attributes.

#### [`pick-panel.ts`](src/schema/tags/pick-panel.ts)
- `pick-panel` → `PickPanel`; children: general content plus `option` helper tags (captured for config). Attributes: `default` (String, default option title), `autoDetectOs` (Boolean, default `false`). Options store `{ title }` only; actual bodies defined by `pick-panel-content-for` tags elsewhere.
- `pick-panel-content-for` → `PickPanelContentFor`; attributes: `for` (String, required, matches option title); children: block content rendered when corresponding option active.

#### [`procedure.ts`](src/schema/tags/procedure.ts)
- `procedure` → `Procedure`; children: only `procedure-step`; use for nested subflows inside an already-numbered or otherwise primary page flow.
- `procedure-step` → `ProcedureStep`; children: block + inline content; attributes: `title` (String, required), `imageMaxWidth` (Number, optional). Prefer imperative, unnumbered step titles and a single screenshot per step.

#### [`product-catalog.ts`](src/schema/tags/product-catalog.ts)
- `product-catalog` → `ProductCatalog`; self-closing; no attributes.
- `product-detail` → `ProductDetail`; self-closing; attributes: `name` (String, required).
- `product-group` → `ProductGroup`; attributes: `group` (String, required), `current-product-name` (String, optional). No child content allowed.
- `peripheral-detail` → `PeripheralDetail`; self-closing; attributes: `id` (String, required).
- `sensor-header` → `SensorHeader`; wraps the spec table of a sensor page; attributes: `name` (String, required). Shows a panel of camera modules built on that sensor, each with a Shop link, beside the wrapped table.

#### [`release-note.ts`](src/schema/tags/release-note.ts)
- `release-note` → `ReleaseNote`; self-closing; attributes: `data` (Object, required) describing release metadata.

#### [`robot-five.ts`](src/schema/tags/robot-five.ts)
- `robot-five` → `RobotFive`; self-closing; attributes: `width` (Number, default `72`).
- `robot-five-hands-up` → `RobotFiveHandsUp`; self-closing; attributes: `width` (Number, default `280`).

#### [`robothub.ts`](src/schema/tags/robothub.ts)
- `rh-device-row` → `RHDeviceRow`; self-closing; attributes: `device`, `assigned-app` (Strings), `status` (String, allowed `connected|unreachable|managed-by-other`).
- `rh-action-button` → `RHActionButton`; self-closing; attributes: `icon` (String), `text` (String, required), `variant` (`primary|outline`), `color` (`brand`).

#### [`sdk-reference.ts`](src/schema/tags/sdk-reference.ts)
- `library-context` → `LibraryContextProvider`; attributes: `library` (String, required, must exist in libraries service), `daiVersion` (Number, optional), `version` (String, optional). Resolves manifest, picks version (with DepthAI-specific heuristics), injects `libraryContext` into subtree.
- `library-version` → plain text version node; must be inside `library-context`; no attributes, no children.
- `sdk-reference` → renders `PythonApiReference`, `CppApiReference`, or `JavascriptApiReference` depending on library metadata; requires surrounding `library-context`; attributes: `start-with` (String, optional), `only` (Array of String, optional) to narrow schema tree.

#### [`search.ts`](src/schema/tags/search.ts)
- `home-search` → `HomeSearch`; no attributes; renders search hero component.

#### [`section-intro.ts`](src/schema/tags/section-intro.ts)
- `section-intro` → `SectionIntro`; children: `section` tags describing steps. Each `section` must declare `title`, `text`, `key`, `link-to` (validated) and may include nested `link` tags (`title`, `link-to`). Component receives structured `steps` array.

#### [`spacer.ts`](src/schema/tags/spacer.ts)
- `gap` → `Gap`; self-closing; attributes: `height` (Number, optional) controlling spacer height.

#### [`typography.ts`](src/schema/tags/typography.ts)
- `strike` → `Strike`; children: paragraphs; no attributes.
- `headline` → `Headline`; attributes: `variant` (String, required, currently `home`), `text` (String, required).

#### [`variant.ts`](src/schema/tags/variant.ts)
- `variant-content` → `VariantContent`; children: block nodes + accordion tags; attributes: `is` (String identifier, required), `img` (String, optional), `imgPos` (`left|right|center`, default `left`).

#### [`video.ts`](src/schema/tags/video.ts)
- `video` → `Video`; self-closing; attributes: `src` (String, auto-translated), `youtube-id`, `autoplay`, `disable-controls`, `loop`, `start-seconds`, `end-seconds`, `preload`, `playsinline`, `muted` (types enforced, all optional). Children ignored; use attributes to control playback.

## Basic practices
 - Ensure consistency throughout the documentation. Use the same terminology, formatting, and style across all pages.
 - When using components always use them in similar context as they were used previously.
 - Use consistent headings and subheadings to organize content.
 - Use consistent capitalization and punctuation.
 - Maintain only one numeric step series per page/flow. If a subsection needs its own guided sequence inside an existing numbered flow, use `{% procedure %}` / `{% procedure-step %}` instead of restarting `1. 2. 3.`.
 - Always use internal reference links (e.g., `{% link href="article://..." %}`) to reference internal content. This ensures that the link is valid and that the content is available. External links are not validated and should point only to external websites.
   - Example: `article://cloud.hubai.model-registry.concepts` links to `docs/cloud/hubai/model-registry/concepts.mdoc`.
 - Reserve the docs homepage hero stack for `docs/index.mdoc` only: `{% mobile-hidden %}` → nested `{% vertical align="center" %}` with media + `{% headline %}`, followed by `{% home-search /%}` and a CTA `{% link-button %}`. Do not reuse this pattern on other landing pages, including section fronts and `_demo` examples, unless the docs homepage design itself is being changed.
 - Any structural change under `docs/` (adding/moving pages or sections) must be mirrored in the closest `_data.toml` by updating `children_order` and `hidden_children` so navigation stays in sync.
 - Use `{% gap height=<n> /%}` for vertical spacing between sections instead of blank paragraphs to ensure predictable rhythm.
 - Store images in `assets/static/images/` as WebP (GIFs as animated WebP, under 10 MB) and reference them by their path inside that folder, for example `hardware/oak-1.webp`. Do not link images from other sites; `npm run validate` fails on them. Only files in Luxonis GitHub repositories (`raw.githubusercontent.com/luxonis/...`) may stay linked, so examples follow their source.
 - For feature/main section pages, use `layout = "page"` in the frontmatter. Use grid and large-card components for the content.

## Important notes
 - Our cloud product is called Luxonis Hub (not Luxonis Cloud, HubAI, or Hub AI), and its SDK is the Luxonis Hub AI SDK.
 - This repository uses Conventional Commits for commit messages.
