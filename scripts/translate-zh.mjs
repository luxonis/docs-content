#!/usr/bin/env node
import { createHash } from 'node:crypto';
import fs from 'node:fs/promises';
import { existsSync } from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { S3Client, GetObjectCommand, PutObjectCommand } from '@aws-sdk/client-s3';

// True when run directly; false when imported (e.g. by tests), so import stays side-effect free.
const IS_MAIN = import.meta.url === pathToFileURL(process.argv[1] ?? '').href;

const SOURCE_LANGUAGE = 'en';
const TARGET_LANGUAGE = 'zh';
const DOCS_DIR = 'docs';
const PARTIALS_DIR = 'partials';
const CACHE_DIR = process.env.TRANSLATION_CACHE_DIR ?? '.cache/translations';
const MODEL = process.env.TRANSLATION_MODEL ?? 'google/gemini-3.5-flash-lite';
// Model name in the cache key, not the model that runs. It stays at the previous default so that
// existing translations are reused. Changing it looks up every page under a new key.
const CACHE_KEY_MODEL = process.env.TRANSLATION_MODEL ?? 'google/gemini-2.5-flash';
const API_URL = process.env.TRANSLATION_API_URL ?? 'https://openrouter.ai/api/v1/chat/completions';
const API_KEY = process.env.OPENROUTER_API_KEY ?? '';
const FULL_REGENERATION = process.env.FULL_REGENERATION === 'true';
const TRANSLATE_PATHS = parseCsv(process.env.TRANSLATE_PATHS);
const TRANSLATE_PARTIAL_PATHS = parseCsv(process.env.TRANSLATE_PARTIAL_PATHS);
const TRANSLATION_R2_FALLBACK_PREFIXES = parseCsv(process.env.TRANSLATION_R2_FALLBACK_PREFIXES) ?? [];
// Serve translations from cache only; a miss leaves the page in English instead of calling the API.
const CACHE_ONLY = process.env.TRANSLATION_CACHE_ONLY === 'true';
const SHOULD_USE_REMOTE_CACHE = Boolean(
  process.env.R2_ENDPOINT &&
  process.env.R2_ASSETS_ACCESS_KEY_ID &&
  process.env.R2_ASSETS_SECRET_ACCESS_KEY &&
  process.env.TRANSLATION_R2_BUCKET,
);
// Part of the cache key; bump to invalidate cached translations after pipeline changes.
const PIPELINE_VERSION = 'v3-frontmatter-validation';
// Retries when the model's output breaks Markdoc structure.
const MAX_TRANSLATION_ATTEMPTS = Number(process.env.TRANSLATION_MAX_ATTEMPTS ?? '4');
// Total attempts per API call for transient failures (network drops, 429, 5xx).
const NETWORK_MAX_RETRIES = Number(process.env.TRANSLATION_NETWORK_RETRIES ?? '5');
// English -> Chinese nav title map, consumed by build-bundle.mjs.
const NAV_TITLES_FILE = path.join(CACHE_DIR, TARGET_LANGUAGE, 'nav-titles.json');
const NAV_TITLES_SYSTEM_PROMPT = `You translate short UI navigation labels for technical documentation from English to Simplified Chinese.
Return ONLY a JSON object that maps each exact English input string to its Simplified Chinese translation.
Rules:
- Keep product names, acronyms, and identifiers unchanged: RVC, RVC2, RVC3, RVC4, IMU, USB, PoE, OAK, ToF, CCM, CCMs, FFC, SoM, API, SDK, AI, CV, LED, IP.
- Translate only the generic/prose words; leave the identifiers above verbatim.
- Do NOT add, remove, or reorder keys. Every input string must appear as a key, spelled exactly as given.
- Output strictly valid JSON with no markdown fences, comments, or extra text.`;

// Files that failed structure validation after retries (reported at the end).
const failedFiles = [];
// Counts cache hits vs live API translations for the end-of-run summary.
const cacheStats = { hits: 0, api: 0, misses: 0 };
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
     jupyter-notebook, features-item, urlParam, spacer, device-pick-panel, line-chart, marker-size-calculator,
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

export { validateMarkdocStructure, validateFrontmatter, tagSignature, extractMarkdocTags, stripCodeForValidation };

async function main() {
  if (CACHE_ONLY && !s3) {
    // Without the remote cache every page would silently ship in English.
    throw new Error('TRANSLATION_CACHE_ONLY=true requires the R2 translation cache (R2_ENDPOINT, R2_ASSETS_ACCESS_KEY_ID, R2_ASSETS_SECRET_ACCESS_KEY, TRANSLATION_R2_BUCKET)');
  }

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

  await translateNavTitles();

  console.log(`Cache summary: ${cacheStats.hits} served from cache, ${cacheStats.api} translated via API, ${cacheStats.misses} not cached (English fallback).`);

  if (failedFiles.length > 0) {
    console.warn(`\n${failedFiles.length} file(s) failed Markdoc structure validation and were NOT written:`);
    for (const failure of failedFiles) console.warn(`  - ${failure.path} (${failure.reason})`);
    console.warn('These pages fall back to English until a later run translates them cleanly.');
    console.log('zh translation generation complete (with fallbacks)');
  } else {
    console.log('zh translation generation complete');
  }
}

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
    const displayPath = `${sourceRoot}/${relPath}`;
    let result;
    try {
      result = await getTranslatedContent({ source, relPath: displayPath });
    } catch (error) {
      if (error.problem) {
        // Don't overwrite the existing file with broken Markdoc; report it at the end.
        console.error(`  ✗ ${displayPath}: ${error.message} — leaving existing translation untouched.`);
        failedFiles.push({ path: displayPath, reason: error.problem.summary });
        continue;
      }
      throw error;
    }
    await fs.mkdir(path.dirname(targetPath), { recursive: true });
    if (!result) {
      // The zh site is built only from files under the zh tree, so write the English source to keep the page.
      await fs.writeFile(targetPath, source, 'utf8');
      console.log(`Not cached ${displayPath} (cache-only mode, English copy -> ${targetPath})`);
      continue;
    }
    await fs.writeFile(targetPath, result.translated, 'utf8');
    console.log(`${result.fromCache ? 'Cached    ' : 'Translated'} ${displayPath}${result.fromCache ? '' : ` -> ${targetPath} (API)`}`);
  }
}

// Translate every `sidebar_name` from docs/**/_data.toml into an English -> Chinese map.
// These group headers aren't part of any .mdoc page, so build-bundle.mjs applies this map.
async function translateNavTitles() {
  const names = await collectSidebarNames(DOCS_DIR);
  if (names.length === 0) return;

  let map;
  try {
    map = await getTranslatedNavTitles(names);
  } catch (error) {
    console.error(`  ✗ nav titles: ${error.message} — keeping existing nav-titles map.`);
    failedFiles.push({ path: `${DOCS_DIR}/**/_data.toml (sidebar_name)`, reason: error.message });
    return;
  }
  if (!map) {
    console.log('Not cached navigation titles (cache-only mode, fall back to English)');
    return;
  }

  await fs.mkdir(path.dirname(NAV_TITLES_FILE), { recursive: true });
  await fs.writeFile(NAV_TITLES_FILE, `${JSON.stringify(map, null, 2)}\n`, 'utf8');
  console.log(`Translated ${names.length} navigation title(s) -> ${NAV_TITLES_FILE}`);
}

async function collectSidebarNames(root) {
  const names = new Set();
  const dataFiles = await listFilesNamed(root, '_data.toml');
  for (const file of dataFiles) {
    const source = await fs.readFile(file, 'utf8');
    const match = source.match(/sidebar_name\s*=\s*["']([^"']+)["']/m);
    if (match) names.add(match[1]);
  }
  return [...names].sort();
}

async function getTranslatedNavTitles(names) {
  const cacheKey = sha256(JSON.stringify({ kind: 'nav-titles', names, target: TARGET_LANGUAGE, model: CACHE_KEY_MODEL, pipeline: PIPELINE_VERSION }));
  const localCachePath = path.join(CACHE_DIR, TARGET_LANGUAGE, `nav-${cacheKey}.json`);
  const namesHash = sha256(JSON.stringify(names));

  const local = await readLocalCache(localCachePath, namesHash);
  if (local) return local.map;

  const remote = await readRemoteCache(`nav-${cacheKey}`, namesHash);
  if (remote) {
    await writeLocalCache(localCachePath, remote);
    return remote.map;
  }

  if (CACHE_ONLY) return null;

  if (!API_KEY) {
    throw new Error('Missing OPENROUTER_API_KEY and no cached nav-title translations');
  }

  const messages = [
    { role: 'system', content: NAV_TITLES_SYSTEM_PROMPT },
    { role: 'user', content: JSON.stringify(names, null, 2) },
  ];
  let lastError = null;
  for (let attempt = 1; attempt <= MAX_TRANSLATION_ATTEMPTS; attempt++) {
    const text = await callChatCompletion(messages, { json: true });
    let parsed;
    try {
      parsed = JSON.parse(text);
    } catch {
      lastError = 'response was not valid JSON';
      messages.push({ role: 'assistant', content: text });
      messages.push({ role: 'user', content: 'That was not valid JSON. Return ONLY a valid JSON object mapping each exact English input string to its Chinese translation.' });
      continue;
    }
    const missing = names.filter((name) => typeof parsed[name] !== 'string' || parsed[name].trim() === '');
    if (missing.length === 0) {
      const map = Object.fromEntries(names.map((name) => [name, parsed[name]]));
      const entry = { sourceHash: namesHash, map, target: TARGET_LANGUAGE, model: MODEL, createdAt: new Date().toISOString() };
      await writeLocalCache(localCachePath, entry);
      try {
        await writeRemoteCache(`nav-${cacheKey}`, entry);
      } catch (error) {
        console.warn(`  ⚠ nav titles: failed to upload to remote cache (${error.message}); using the translated map anyway.`);
      }
      return map;
    }
    lastError = `missing/empty translations for: ${missing.slice(0, 8).join(', ')}${missing.length > 8 ? '…' : ''}`;
    console.warn(`  ⚠ nav titles: ${lastError} (attempt ${attempt}/${MAX_TRANSLATION_ATTEMPTS})`);
    messages.push({ role: 'assistant', content: text });
    messages.push({ role: 'user', content: `Your JSON was missing translations for these keys: ${JSON.stringify(missing)}. Return the COMPLETE JSON object with every input string as a key.` });
  }
  throw new Error(`nav-title translation failed after ${MAX_TRANSLATION_ATTEMPTS} attempts: ${lastError}`);
}

async function getTranslatedContent({ source, relPath }) {
  const sourceHash = sha256(source);
  const cacheKey = sha256(JSON.stringify({ relPath, sourceHash, target: TARGET_LANGUAGE, model: CACHE_KEY_MODEL, prompt: SYSTEM_PROMPT_HASH, pipeline: PIPELINE_VERSION }));
  const localCachePath = path.join(CACHE_DIR, TARGET_LANGUAGE, `${cacheKey}.json`);

  const local = await readLocalCache(localCachePath, sourceHash);
  if (local) { cacheStats.hits++; return { translated: local.translated, fromCache: true }; }

  const remote = await readRemoteCache(cacheKey, sourceHash);
  if (remote) {
    cacheStats.hits++;
    await writeLocalCache(localCachePath, remote);
    return { translated: remote.translated, fromCache: true };
  }

  if (CACHE_ONLY) {
    cacheStats.misses++;
    return null;
  }

  if (!API_KEY) {
    throw new Error(`Missing OPENROUTER_API_KEY and no cached translation for ${relPath}`);
  }

  cacheStats.api++;
  const translated = await translateViaApi(source, relPath);
  const entry = { sourceHash, translated, relPath, target: TARGET_LANGUAGE, model: MODEL, createdAt: new Date().toISOString() };
  await writeLocalCache(localCachePath, entry);
  await writeRemoteCache(cacheKey, entry);
  return { translated, fromCache: false };
}

async function translateViaApi(content, relPath = 'content') {
  const messages = [
    { role: 'system', content: SYSTEM_PROMPT },
    { role: 'user', content },
  ];
  let lastTranslated = null;
  let lastProblem = null;

  for (let attempt = 1; attempt <= MAX_TRANSLATION_ATTEMPTS; attempt++) {
    const translated = await callChatCompletion(messages);
    const problem = validateMarkdocStructure(content, translated) ?? validateFrontmatter(content, translated);
    if (!problem) {
      return translated.endsWith('\n') ? translated : `${translated}\n`;
    }

    lastTranslated = translated;
    lastProblem = problem;
    console.warn(`  ⚠ ${relPath}: Markdoc structure mismatch (attempt ${attempt}/${MAX_TRANSLATION_ATTEMPTS}): ${problem.summary}`);
    if (attempt < MAX_TRANSLATION_ATTEMPTS) {
      messages.push({ role: 'assistant', content: translated });
      messages.push({ role: 'user', content: correctiveMessage(problem) });
    }
  }

  const error = new Error(
    `Markdoc structure validation failed after ${MAX_TRANSLATION_ATTEMPTS} attempts: ${lastProblem?.summary}`,
  );
  error.lastTranslated = lastTranslated;
  error.problem = lastProblem;
  throw error;
}

async function callChatCompletion(messages, { json = false } = {}) {
  const body = JSON.stringify({
    model: MODEL,
    temperature: 0.1,
    ...(json ? { response_format: { type: 'json_object' } } : {}),
    messages,
  });
  const headers = {
    'Authorization': `Bearer ${API_KEY}`,
    'Content-Type': 'application/json',
    'HTTP-Referer': 'https://docs.luxonis.com',
    'X-Title': 'Luxonis Docs Content Translation',
  };

  // Retry transient failures (network drops, 429, 5xx) with exponential backoff; fail fast
  // on permanent errors (4xx other than 429).
  let lastError = null;
  for (let attempt = 1; attempt <= NETWORK_MAX_RETRIES; attempt++) {
    try {
      const response = await fetch(API_URL, { method: 'POST', headers, body });
      if (response.ok) {
        const payload = await response.json();
        const text = payload.choices?.[0]?.message?.content?.trim();
        if (text) return text;
        lastError = new Error('Translation API returned empty content');
      } else if (response.status === 429 || response.status >= 500) {
        lastError = new Error(`Translation API ${response.status}: ${(await response.text()).slice(0, 200)}`);
      } else {
        throw new Error(`Translation API failed: ${response.status} ${await response.text()}`);
      }
    } catch (error) {
      if (error.message?.startsWith('Translation API failed:')) throw error; // permanent
      lastError = error; // network / transient
    }
    if (attempt < NETWORK_MAX_RETRIES) {
      const delayMs = 1000 * 2 ** (attempt - 1);
      console.warn(`  … API call failed (${lastError?.message ?? 'unknown'}); retry ${attempt}/${NETWORK_MAX_RETRIES - 1} in ${delayMs}ms`);
      await new Promise((resolve) => setTimeout(resolve, delayMs));
    }
  }
  throw new Error(`Translation API unreachable after ${NETWORK_MAX_RETRIES} attempts: ${lastError?.message ?? 'unknown error'}`);
}

// Markdoc structural validation: compare a signature of every {% ... %} tag between source
// and translation. Translated string values (title, alt, ...) are blanked so they don't count,
// but changes to tag names, attribute keys, self-closing, or code expressions are caught.
const CONTROL_FLOW_TAGS = new Set(['if', 'else', 'elseif', 'loop', 'for']);

function stripCodeForValidation(text) {
  return text
    .replace(/```[\s\S]*?```/g, '\n') // fenced code blocks (example markdoc etc.)
    .replace(/`[^`\n]*`/g, ''); // inline code
}

function extractMarkdocTags(text) {
  const re = /\{%\s*([\s\S]*?)\s*%\}/g;
  const tags = [];
  let match;
  while ((match = re.exec(text)) !== null) {
    tags.push(match[1].replace(/\s+/g, ' ').trim());
  }
  return tags;
}

function tagSignature(body) {
  if (body.startsWith('/')) return `CLOSE:${body.replace(/\s+/g, '')}`;
  const name = body.split(/[\s/]/)[0];
  const withoutStrings = body.replace(/"[^"]*"/g, '""').replace(/'[^']*'/g, "''");
  const isControlFlow = CONTROL_FLOW_TAGS.has(name);
  const hasFunctionCall = /[A-Za-z_]\w*\s*\(/.test(withoutStrings);
  if (isControlFlow || hasFunctionCall) {
    // Pure code expression — nothing translatable, so compare it verbatim.
    return `CODE:${body.replace(/\s+/g, ' ')}`;
  }
  const selfClosing = /\/\s*$/.test(body);
  const attrKeys = [...withoutStrings.matchAll(/([A-Za-z_][\w-]*)\s*=/g)].map((m) => m[1]).sort();
  const bareValues = [...withoutStrings.matchAll(/=\s*([^"'\s%/]+)/g)].map((m) => m[1]).sort();
  return `TAG:${name}|self=${selfClosing}|keys=${attrKeys.join(',')}|bare=${bareValues.join(',')}`;
}

// Frontmatter validation: the leading --- … --- block must survive translation with the same
// TOML keys and [[table]] headers (only their VALUES may be translated). Catches the model
// dropping the block, splitting it, or mangling arrays-of-tables so it leaks into the page body.
function frontmatterBlock(text) {
  const match = text.match(/^---\r?\n([\s\S]*?)\r?\n---/);
  return match ? match[1] : null;
}

function frontmatterSignature(block) {
  const sig = [];
  for (const line of block.split('\n')) {
    const trimmed = line.trim();
    if (trimmed === '' || trimmed.startsWith('#')) continue;
    if (/^\[\[?[A-Za-z0-9_.-]+\]?\]$/.test(trimmed)) sig.push(`TBL:${trimmed}`); // [table] / [[table]]
    else {
      const key = trimmed.match(/^([A-Za-z0-9_-]+)\s*=/);
      if (key) sig.push(`KEY:${key[1]}`);
    }
  }
  return sig;
}

function validateFrontmatter(source, translated) {
  const sourceBlock = frontmatterBlock(source);
  if (sourceBlock === null) return null; // no frontmatter in source → nothing to check
  const translatedBlock = frontmatterBlock(translated);
  if (translatedBlock === null) {
    return { kind: 'frontmatter', summary: 'translation is missing the leading frontmatter block (--- … ---)' };
  }
  const sourceSig = frontmatterSignature(sourceBlock);
  const translatedSig = frontmatterSignature(translatedBlock);
  if (sourceSig.length !== translatedSig.length || sourceSig.some((v, i) => v !== translatedSig[i])) {
    return {
      kind: 'frontmatter',
      summary: `frontmatter keys/tables changed [${sourceSig.join(' ')}] → [${translatedSig.join(' ')}]`,
    };
  }
  return null;
}

function validateMarkdocStructure(source, translated) {
  const sourceTags = extractMarkdocTags(stripCodeForValidation(source));
  const translatedTags = extractMarkdocTags(stripCodeForValidation(translated));
  const sourceSigs = sourceTags.map(tagSignature);
  const translatedSigs = translatedTags.map(tagSignature);

  if (sourceSigs.length !== translatedSigs.length) {
    const countBySignature = (sigs, raws) => {
      const map = new Map();
      sigs.forEach((sig, i) => {
        if (!map.has(sig)) map.set(sig, { count: 0, raw: raws[i] });
        map.get(sig).count++;
      });
      return map;
    };
    const sourceMap = countBySignature(sourceSigs, sourceTags);
    const translatedMap = countBySignature(translatedSigs, translatedTags);
    const missingTags = [];
    for (const [sig, info] of sourceMap) {
      const have = translatedMap.get(sig)?.count ?? 0;
      for (let k = 0; k < info.count - have; k++) missingTags.push(info.raw);
    }
    return {
      kind: 'count',
      summary: `Markdoc tag count ${sourceSigs.length} → ${translatedSigs.length}`,
      sourceTags,
      translatedTags,
      missingTags,
    };
  }
  for (let i = 0; i < sourceSigs.length; i++) {
    if (sourceSigs[i] !== translatedSigs[i]) {
      return {
        kind: 'tag',
        index: i,
        summary: `tag #${i + 1}: {% ${sourceTags[i]} %} → {% ${translatedTags[i]} %}`,
        sourceTag: sourceTags[i],
        translatedTag: translatedTags[i],
      };
    }
  }
  return null;
}

function correctiveMessage(problem) {
  const preserve =
    'Reproduce EVERY Markdoc {% ... %} tag EXACTLY as in the source — identical tag names, ' +
    'attribute names, self-closing markers, and code expressions such as first(...), equals(...), ' +
    'and/or/notNull(...), {% else /%}, {% loop ... /%}. Only human-readable prose and the VALUES of ' +
    'human-readable attributes (title, default, alt, label) may be in Chinese. Do not add, drop, ' +
    'merge, split, rename, or reorder any tag.';
  if (problem.kind === 'frontmatter') {
    return (
      `Your previous translation broke the frontmatter block: ${problem.summary}.\n` +
      `The document MUST start with a single --- … --- block containing the exact same TOML keys and ` +
      `[[table]] headers as the source, each on its own line (e.g. keep "[[variant_options]]" and ` +
      `"name = " and "default = true" as separate lines). Only translate human-readable VALUES ` +
      `(title, description, describe). Never merge frontmatter lines, never drop the closing ---, ` +
      `never create a second frontmatter block. Re-output the ENTIRE translated document again.`
    );
  }
  if (problem.kind === 'count') {
    const dropped = (problem.missingTags ?? []).map((raw) => `  {% ${raw} %}`).join('\n');
    const droppedBlock = dropped
      ? `\nYou DROPPED these exact Markdoc tags — put every one of them back, unchanged:\n${dropped}\n`
      : '';
    return (
      `Your previous translation changed the number of Markdoc tags ` +
      `(source has ${problem.sourceTags.length}, your output had ${problem.translatedTags.length}). ` +
      `This will break the page.${droppedBlock}` +
      `A common mistake is converting a {% link href="URL" %}text{% /link %} tag into a Markdown ` +
      `link like [text](URL) — NEVER do that; keep it as a {% link %} … {% /link %} tag and only ` +
      `translate the visible text. Re-output the ENTIRE translated document again. ${preserve}`
    );
  }
  return (
    `Your previous translation corrupted a Markdoc tag and will break the page.\n` +
    `  SOURCE (correct):    {% ${problem.sourceTag} %}\n` +
    `  YOUR OUTPUT (wrong): {% ${problem.translatedTag} %}\n` +
    `Re-output the ENTIRE translated document again. ${preserve}`
  );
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
    } catch (error) {
      // In cache-only mode an unreachable cache must fail loudly, not look like a cache miss.
      if (CACHE_ONLY && !(error instanceof SyntaxError) && !isMissingObjectError(error)) {
        throw new Error(`Translation cache read failed for ${prefix}/${TARGET_LANGUAGE}/${cacheKey}.json: ${error.name ?? 'Error'}: ${error.message}`);
      }
      // Try the next configured cache prefix.
    }
  }
  return null;
}

function isMissingObjectError(error) {
  if (error?.name === 'NoSuchBucket') return false;
  return error?.name === 'NoSuchKey' || error?.name === 'NotFound' || error?.$metadata?.httpStatusCode === 404;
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

// Recursively find files with an exact basename, skipping the generated zh/ subtree.
async function listFilesNamed(root, basename) {
  const files = [];
  await visit(root);
  return files.sort();

  async function visit(dir) {
    const entries = await fs.readdir(dir, { withFileTypes: true });
    for (const entry of entries) {
      if (entry.name === TARGET_LANGUAGE && entry.isDirectory()) continue;
      const full = path.join(dir, entry.name);
      if (entry.isDirectory()) await visit(full);
      else if (entry.isFile() && entry.name === basename) files.push(full);
    }
  }
}

function sha256(value) {
  return createHash('sha256').update(value).digest('hex');
}

if (IS_MAIN) await main();
