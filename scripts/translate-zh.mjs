#!/usr/bin/env node
import { createHash } from 'node:crypto';
import fs from 'node:fs/promises';
import { existsSync } from 'node:fs';
import path from 'node:path';
import { S3Client, GetObjectCommand, PutObjectCommand } from '@aws-sdk/client-s3';

const SOURCE_LANGUAGE = 'en';
const TARGET_LANGUAGE = 'zh';
const DOCS_DIR = 'docs';
const PARTIALS_DIR = 'partials';
const CACHE_DIR = process.env.TRANSLATION_CACHE_DIR ?? '.cache/translations';
const MODEL = process.env.TRANSLATION_MODEL ?? 'google/gemini-2.5-flash-lite';
const API_URL = process.env.TRANSLATION_API_URL ?? 'https://openrouter.ai/api/v1/chat/completions';
const API_KEY = process.env.OPENROUTER_API_KEY ?? '';
const FULL_REGENERATION = process.env.FULL_REGENERATION === 'true';
const TRANSLATE_PATHS = parseCsv(process.env.TRANSLATE_PATHS);
const TRANSLATE_PARTIAL_PATHS = parseCsv(process.env.TRANSLATE_PARTIAL_PATHS);
const TRANSLATION_R2_FALLBACK_PREFIXES = parseCsv(process.env.TRANSLATION_R2_FALLBACK_PREFIXES) ?? [];
const SHOULD_USE_REMOTE_CACHE = Boolean(
  process.env.R2_ENDPOINT &&
  process.env.R2_ASSETS_ACCESS_KEY_ID &&
  process.env.R2_ASSETS_SECRET_ACCESS_KEY &&
  process.env.TRANSLATION_R2_BUCKET,
);
const SYSTEM_PROMPT = `You are a professional translator specializing in technical documentation.
Translate the following Markdoc content from English to Simplified Chinese.

You are translating content in Markdoc format — a superset of Markdown with custom tags using {% tag %} / {% /tag %} syntax.

ABSOLUTE RULES — violating any of these will break the page:

1. PRESERVE ALL MARKDOC TAGS EXACTLY.
   - Tags look like: {% tag-name attribute="value" %} ... {% /tag-name %}
   - Self-closing tags look like: {% tag-name attribute="value" /%}
   - The following tags are ALWAYS self-closing (use /%} syntax, NEVER add a closing tag for them):
     sdk-reference, partial, img, gap, divider, video, formula, connector, connectors,
     product-detail, product-catalog, product-group, peripheral-detail, link-button, home-link-button, swagger,
     jupyter-notebook, features-item, urlParam, spacer, device-pick-panel, line-chart,
     home-search, option, depthai-node, section-intro, large-nav-card, link-card,
     release-note, cg-file, support-link, decision-column, migration-change, library-version,
     robot-five, robot-five-hands-up, rh-changelog-entries, notFound, rh-device-row,
     rh-action-button, device-name, loop, else
   - The following tags are CONTAINER tags (they wrap content, MUST have a matching closing tag):
     badge, mobile-hidden, accordion, accordion-item, alert, callout, code, grid, large-card,
     pick-panel, pp-content, library-context, fallback, faq-results, horizontal, section, tab, tabs,
     list, li, link, if, table-root, table-header, table-row, table-cell, table-header-cell, table-body
   - NEVER rename, remove, reorder, merge, or split tags.
   - NEVER change tag attributes or their values.
   - NEVER translate tag names or attribute names.
   - Every opening {% tag %} MUST have its matching {% /tag %} in the same order.
   - Closing tags MUST match the opening tag name exactly. For example, {% pick-panel %} must close with {% /pick-panel %}, NOT {% /option %}.
   - Deeply nested tags (e.g., accordion > accordion-item > pick-panel > pp-content) must ALL be properly closed in reverse order.
   - CRITICAL: Count your opening and closing tags. The number of {% tag %} must equal the number of {% /tag %} for every container tag in the document.
   - EMPTY CONTAINER TAGS — if the source has an empty container on a single line like
     "{% table-cell %}{% /table-cell %}", "{% badge %}{% /badge %}", or "{% li %}{% /li %}",
     KEEP BOTH the opening and closing tag verbatim. NEVER simplify it to just "{% table-cell %}".
     A bare opening tag with no closing tag will break the page.
   - CONTROL-FLOW TAGS — {% if condition %}, {% else /%}, {% else condition /%}, and {% /if %}
     MUST be copied byte-for-byte. NEVER rename "else" to anything else, NEVER add extra words
     (do NOT produce "{% if else /%}"), NEVER move the closing /%}. The conditions inside
     {% if ... %} and {% else ... /%} are code expressions and MUST stay unchanged.
   - LOOP TAGS — {% loop data=... partial="..." /%} is always self-closing. Copy it byte-for-byte
     including the data, partial, and any other attributes; never translate the partial path.
   - MULTI-LINE TAG DELIMITERS — if the source has a tag whose opening or closing delimiter
     straddles two lines (for example: {% link href="..." %}text{% on one line and
     /link %} on the next), JOIN the delimiter onto a single line in your output.
     Markdoc tag delimiters ({% ... %} and {% ... /%}) must never straddle a line break.
   - NEVER ADD CLOSING TAGS THAT WERE NOT IN THE SOURCE. If you see only part of a long document
     in this chunk, do NOT close container tags (like {% accordion %} or {% accordion-item %}) just
     to "tidy up" the output. Copy the tags that ARE in the chunk and leave the rest untouched —
     even if it looks unbalanced from inside this chunk, the missing closers come in a later chunk.
   - NEVER ADD EXTRA OPENING TAGS EITHER. Translate exactly the tags present in the input chunk.

2. PRESERVE ALL PARTIAL REFERENCES EXACTLY.
   - Partials look like: {% partial file="path/to/file.mdoc" /%}
   - NEVER change the file path in a partial reference.
   - Copy partial tags byte-for-byte.

3. PRESERVE FRONTMATTER STRUCTURE.
   - The --- delimited block at the top must keep all keys unchanged.
   - Frontmatter is parsed as TOML. Lines use \`key = value\` (with an EQUALS sign).
     NEVER change \`=\` to \`:\` — do not "normalize" to YAML. A line that says
     \`disable_initial_offset = true\` in the source must stay
     \`disable_initial_offset = true\` in the translation (not \`disable_initial_offset: true\`).
   - Only translate the VALUES of title, description, and similar human-readable fields.
   - NEVER translate keys, booleans, numbers, arrays of strings that are identifiers, or paths.
   - NEVER translate text inside Markdoc template expressions like {{ ... }} — the literal
     strings inside {{ if_not_null sensor 'name' else 'Not found' }} are code, not prose;
     copy them byte-for-byte (including the \`'Not found'\` literal).
   - There is ONLY ONE frontmatter block per file, at the very beginning. NEVER create a second one.

4. NEVER TRANSLATE:
  - Code statements, commands, flags, identifiers, paths, and syntax inside code blocks.
   - Inline code (\`code\`) — copy verbatim.
   - URLs, file paths, or identifiers. Copy every character of a URL byte-for-byte — including
     digits, hyphens, slashes, and query strings. NEVER "round" or "fix" numbers in URLs
     (e.g. do NOT change "/blog/6553-..." to "/blog/65535-..."). The exact URL must remain.
   - Tag attribute values (href, src, file, id, name, scroll-to, etc.) — copy verbatim.
     Pay SPECIAL attention to scroll-to: scroll-to values are anchor IDs that point at
     ENGLISH headings in the source page. They are NEVER user-visible text and must
     STAY IN ENGLISH. For example:
       Source:  {% link href="scroll-to://Stereo Depth Basics" %}Stereo Depth Basics{% /link %}
       Correct: {% link href="scroll-to://Stereo Depth Basics" %}立体深度基础知识{% /link %}
       WRONG:   {% link href="scroll-to://立体深度基础知识" %}立体深度基础知识{% /link %}
     Translating the scroll-to value breaks every link on the page. The same rule applies
     to article://path.to.section values — they are dotted identifiers, never translated.
   - NEVER convert a Markdoc {% link %} tag into a Markdown link. The forms
     {% link href="..." %}text{% /link %} and {% link href="..." scroll-to="..." %}text{% /link %}
     MUST stay as-is (only translate the visible "text" between the tags). Do NOT collapse
     {% link href="X" scroll-to="Y" %}text{% /link %} into [text](X#Y) or [text](X) —
     the "scroll-to" attribute is a separate attribute and is NEVER a URL fragment/anchor.
   - Similarly, NEVER convert a Markdown link "[text](url)" into a {% link %} tag. Preserve the
     original syntax exactly.
   - NEVER nest {% link %} tags. The href attribute is a string — it can NEVER contain another
     {% link %} tag. If the source has {% link href="scroll-to://X" %}text{% /link %}, do NOT
     write a tag whose href is itself another {% link ... %} tag. Tags don't nest inside attributes.
   - DepthAI node names / class names anywhere in text (headings, paragraphs, lists, link text).
     Keep them EXACTLY as written, including capitalization and punctuation.
     Examples (non-exhaustive): Camera, ColorCamera, MonoCamera, StereoDepth, ImageManip,
     NeuralNetwork, MobileNetDetectionNetwork, MobileNetSpatialDetectionNetwork,
     YoloDetectionNetwork, YoloSpatialDetectionNetwork, FeatureTracker, EdgeDetector,
     ObjectTracker, SpatialLocationCalculator, SystemLogger, MessageDemux, VideoEncoder,
     Script, Sync, Warp, PointCloud, Cast, XLinkIn, XLinkOut, SPIIn, SPIOut, ToF, UVC, IMU.
   - If a phrase contains a node name plus generic words, translate only the generic words.
     Example: "ColorCamera node" -> keep "ColorCamera" unchanged; only translate "node".

5. ONLY TRANSLATE:
   - Prose text (paragraphs, headings, list items).
   - The visible text inside {% link %} tags (not the href attribute).
   - Human-readable frontmatter values (title, description).
   - Alt text for images if present as prose.
  - Human-readable comments inside code blocks (e.g. lines starting with #, //, /*, *, or --).
   - The inner text of inline emphasis: **bold**, __bold__, *italic*, _italic_, ~~strikethrough~~.
     Translate the words inside the markers. Preserve the markers and the exact number of
     surrounding asterisks/underscores/tildes. Do NOT add or remove whitespace inside the markers.
     Example: **Model Instance Name** -> **模型实例名称** (NOT left as **Model Instance Name**).
     The only exception is when the bolded text is a literal identifier you must not translate per
     rule 4 (e.g. a DepthAI node name, a code identifier, a URL, or a verbatim file path).

6. CODE FENCE RULES — critical for correct parsing:
   - Opening fences MUST have a language: \`\`\`python, \`\`\`bash, \`\`\`cpp, etc.
   - Closing fences MUST be bare \`\`\` with NO language. NEVER write \`\`\`python or \`\`\`bash as a closing fence.
   - Every opening fence must have exactly one matching closing fence.
   - NEVER split a code block into multiple blocks.
   - NEVER wrap the entire output in a code fence.
   - NEVER remove fences around code examples — in particular, \`\`\`markdoc fenced blocks contain
     example syntax that must remain INSIDE the fence so the tags are shown as code rather than rendered.
     Translate prose inside the fence per rule below, but keep the surrounding \`\`\`markdoc / \`\`\` lines.
  - Inside code fences, translate comments only; keep all non-comment code tokens exactly unchanged.
  - Preserve comment markers (#, //, /*, */, *) and indentation exactly.

7a. MARKDOWN LINK SYNTAX — must remain ASCII:
   - Standard markdown links use the form [text](url). Translate the text inside [...], but the
     URL must stay between ASCII parentheses ( ). NEVER convert to full-width Chinese parentheses （）
     or to {% link %} tags. Example: [Aliexpress](https://...) must stay [Aliexpress](https://...),
     never [Aliexpress]（https://...） and never {% link https://... %}.
   - The {% link %} tag has its own syntax: {% link href="URL" %}visible text{% /link %} — the URL
     belongs in href="..." with quotes; it is NEVER written bare like {% link URL %}.
   - When surrounding prose uses Chinese full-width punctuation, the parentheses that DELIMIT the
     markdown link itself stay ASCII. Only the punctuation outside the link can be full-width.

7. PRESERVE WHITESPACE AND LINE STRUCTURE.
   - Keep the same number of blank lines between sections.
   - Keep the same indentation.
   - Do not add or remove lines.

8. Use Simplified Chinese (简体中文) with consistent technical terminology.

9. OUTPUT FORMAT:
   - Output ONLY the translated Markdoc content.
   - Do NOT wrap your output in code blocks or markdown fences.
   - Do NOT add explanations, notes, or metadata.
   - The output must start with the frontmatter (---) and contain exactly the translated document.`;
const SYSTEM_PROMPT_HASH = sha256(SYSTEM_PROMPT);

const s3 = SHOULD_USE_REMOTE_CACHE
  ? new S3Client({
      region: 'auto',
      endpoint: process.env.R2_ENDPOINT,
      credentials: {
        accessKeyId: process.env.R2_ASSETS_ACCESS_KEY_ID,
        secretAccessKey: process.env.R2_ASSETS_SECRET_ACCESS_KEY,
      },
      forcePathStyle: true,
    })
  : null;

await translateTree({
  sourceRoot: DOCS_DIR,
  targetRoot: path.join(DOCS_DIR, TARGET_LANGUAGE),
  onlyPaths: FULL_REGENERATION ? undefined : TRANSLATE_PATHS,
  skipPrefix: `${TARGET_LANGUAGE}/`,
  kind: 'docs',
});

await translateTree({
  sourceRoot: PARTIALS_DIR,
  targetRoot: path.join(PARTIALS_DIR, TARGET_LANGUAGE),
  onlyPaths: FULL_REGENERATION ? undefined : TRANSLATE_PARTIAL_PATHS,
  skipPrefix: `${TARGET_LANGUAGE}/`,
  kind: 'partials',
});

console.log('zh translation generation complete');

async function translateTree({ sourceRoot, targetRoot, onlyPaths, skipPrefix, kind }) {
  const allFiles = (await listMdocFiles(sourceRoot)).filter(rel => !rel.startsWith(skipPrefix));
  const selected = onlyPaths === undefined ? allFiles : allFiles.filter(rel => onlyPaths.includes(rel));
  if (selected.length === 0) {
    console.log(`No ${kind} selected for translation`);
    return;
  }

  for (const relPath of selected) {
    const sourcePath = path.join(sourceRoot, relPath);
    const targetPath = path.join(targetRoot, relPath);
    const source = await fs.readFile(sourcePath, 'utf8');
    const translated = await getTranslatedContent({ source, relPath: `${sourceRoot}/${relPath}` });
    await fs.mkdir(path.dirname(targetPath), { recursive: true });
    await fs.writeFile(targetPath, translated, 'utf8');
    console.log(`Translated ${sourceRoot}/${relPath} -> ${targetPath}`);
  }
}

async function getTranslatedContent({ source, relPath }) {
  const sourceHash = sha256(source);
  const cacheKey = sha256(JSON.stringify({ relPath, sourceHash, target: TARGET_LANGUAGE, model: MODEL, prompt: SYSTEM_PROMPT_HASH }));
  const localCachePath = path.join(CACHE_DIR, TARGET_LANGUAGE, `${cacheKey}.json`);

  const local = await readLocalCache(localCachePath, sourceHash);
  if (local) return local.translated;

  const remote = await readRemoteCache(cacheKey, sourceHash);
  if (remote) {
    await writeLocalCache(localCachePath, remote);
    return remote.translated;
  }

  if (!API_KEY) {
    throw new Error(`Missing OPENROUTER_API_KEY and no cached translation for ${relPath}`);
  }

  const translated = await translateViaApi(source);
  const entry = { sourceHash, translated, relPath, target: TARGET_LANGUAGE, model: MODEL, createdAt: new Date().toISOString() };
  await writeLocalCache(localCachePath, entry);
  await writeRemoteCache(cacheKey, entry);
  return translated;
}

async function translateViaApi(content) {
  const response = await fetch(API_URL, {
    method: 'POST',
    headers: {
      'Authorization': `Bearer ${API_KEY}`,
      'Content-Type': 'application/json',
      'HTTP-Referer': 'https://docs.luxonis.com',
      'X-Title': 'Luxonis Docs Content Translation',
    },
    body: JSON.stringify({
      model: MODEL,
      temperature: 0.1,
      messages: [
        { role: 'system', content: SYSTEM_PROMPT },
        { role: 'user', content },
      ],
    }),
  });
  if (!response.ok) {
    throw new Error(`Translation API failed: ${response.status} ${await response.text()}`);
  }
  const json = await response.json();
  const translated = json.choices?.[0]?.message?.content?.trim();
  if (!translated) throw new Error('Translation API returned empty content');
  return translated.endsWith('\n') ? translated : `${translated}\n`;
}

async function readLocalCache(filePath, sourceHash) {
  if (!existsSync(filePath)) return null;
  const entry = JSON.parse(await fs.readFile(filePath, 'utf8'));
  return entry.sourceHash === sourceHash ? entry : null;
}

async function writeLocalCache(filePath, entry) {
  await fs.mkdir(path.dirname(filePath), { recursive: true });
  await fs.writeFile(filePath, `${JSON.stringify(entry, null, 2)}\n`, 'utf8');
}

async function readRemoteCache(cacheKey, sourceHash) {
  if (!s3) return null;
  const prefixes = [process.env.TRANSLATION_R2_PREFIX ?? 'v1', ...TRANSLATION_R2_FALLBACK_PREFIXES];
  for (const prefix of prefixes) {
    try {
      const object = await s3.send(new GetObjectCommand({
        Bucket: process.env.TRANSLATION_R2_BUCKET,
        Key: `${prefix}/${TARGET_LANGUAGE}/${cacheKey}.json`,
      }));
      const body = await streamToString(object.Body);
      const entry = JSON.parse(body);
      if (entry.sourceHash === sourceHash) return entry;
    } catch {
      // Try the next configured cache prefix.
    }
  }
  return null;
}

async function writeRemoteCache(cacheKey, entry) {
  if (!s3) return;
  await s3.send(new PutObjectCommand({
    Bucket: process.env.TRANSLATION_R2_BUCKET,
    Key: `${process.env.TRANSLATION_R2_PREFIX ?? 'v1'}/${TARGET_LANGUAGE}/${cacheKey}.json`,
    Body: JSON.stringify(entry),
    ContentType: 'application/json',
  }));
}

async function streamToString(body) {
  const chunks = [];
  for await (const chunk of body) chunks.push(Buffer.from(chunk));
  return Buffer.concat(chunks).toString('utf8');
}

function parseCsv(value) {
  if (value === undefined) return undefined;
  if (value.trim() === '') return [];
  return value.split(',').map(part => part.trim()).filter(Boolean);
}

async function listMdocFiles(root) {
  const files = [];
  await visit('');
  return files.sort();

  async function visit(relativeDir) {
    const currentDir = path.join(root, relativeDir);
    const entries = await fs.readdir(currentDir, { withFileTypes: true });
    for (const entry of entries) {
      const relativePath = relativeDir ? path.join(relativeDir, entry.name) : entry.name;
      if (entry.isDirectory()) {
        await visit(relativePath);
      } else if (entry.isFile() && entry.name.endsWith('.mdoc')) {
        files.push(relativePath.split(path.sep).join('/'));
      }
    }
  }
}

function sha256(value) {
  return createHash('sha256').update(value).digest('hex');
}
