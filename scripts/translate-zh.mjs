#!/usr/bin/env node
import { createHash } from 'node:crypto';
import fs from 'node:fs/promises';
import { existsSync } from 'node:fs';
import path from 'node:path';
import { glob } from 'glob';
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
const SHOULD_USE_REMOTE_CACHE = Boolean(
  process.env.R2_ENDPOINT &&
  process.env.R2_ASSETS_ACCESS_KEY_ID &&
  process.env.R2_ASSETS_SECRET_ACCESS_KEY &&
  process.env.TRANSLATION_R2_BUCKET,
);
const SYSTEM_PROMPT = `You are a professional translator specializing in technical documentation. Translate the following Markdoc content from English to Simplified Chinese.

Rules:
- Preserve all Markdoc tags exactly: {% ... %}, {% /... %}, {% ... /%}
- Preserve all attribute names and values exactly
- Preserve all partial references and paths exactly
- Preserve frontmatter keys and non-human-readable values exactly
- Translate only human-readable prose
- Never translate code, file paths, identifiers, URLs, or command flags
- Keep the output as valid Markdoc
- Return only the translated document with no explanation.`;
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
  const allFiles = (await glob('**/*.mdoc', { cwd: sourceRoot })).filter(rel => !rel.startsWith(skipPrefix));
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
  try {
    const object = await s3.send(new GetObjectCommand({
      Bucket: process.env.TRANSLATION_R2_BUCKET,
      Key: `${process.env.TRANSLATION_R2_PREFIX ?? 'v1'}/${TARGET_LANGUAGE}/${cacheKey}.json`,
    }));
    const body = await streamToString(object.Body);
    const entry = JSON.parse(body);
    return entry.sourceHash === sourceHash ? entry : null;
  } catch {
    return null;
  }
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

function sha256(value) {
  return createHash('sha256').update(value).digest('hex');
}
