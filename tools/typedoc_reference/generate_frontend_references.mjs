#!/usr/bin/env node
import { spawnSync } from 'node:child_process';
import { cp, mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { GetObjectCommand, S3Client } from '@aws-sdk/client-s3';
import { FRONTEND_PACKAGES, reflectionIndex, sortVersions } from './typedoc_renderer.mjs';

const tools = path.dirname(fileURLToPath(import.meta.url));
const content = path.resolve(process.env.DOCS_CONTENT_DIR ?? path.join(tools, '../..'));
const fixtureDir = process.env.FRONTEND_ARTIFACTS_DIR;
const cacheDir = process.env.FRONTEND_ARTIFACTS_CACHE_DIR;
const e = process.env;
const client = fixtureDir
  ? null
  : new S3Client({
      region: 'auto',
      endpoint:
        e.R2_ENDPOINT ??
        (e.CLOUDFLARE_ACCOUNT_ID || e.CF_ACCOUNT_ID
          ? `https://${e.CLOUDFLARE_ACCOUNT_ID ?? e.CF_ACCOUNT_ID}.r2.cloudflarestorage.com`
          : undefined),
      credentials: {
        accessKeyId: e.R2_ACCESS_KEY_ID ?? e.R2_ASSETS_ACCESS_KEY_ID,
        secretAccessKey: e.R2_SECRET_ACCESS_KEY ?? e.R2_ASSETS_SECRET_ACCESS_KEY,
      },
    });
const get = async (key) => {
  if (fixtureDir) return readFile(path.join(fixtureDir, key), 'utf8');
  try {
    const object = await client.send(
      new GetObjectCommand({ Bucket: e.DOCS_CONTENT_BUCKET ?? 'docs-content', Key: key }),
    );
    const text = await object.Body.transformToString();
    if (cacheDir) {
      const cached = path.join(cacheDir, key);
      await mkdir(path.dirname(cached), { recursive: true });
      await writeFile(cached, text);
    }
    return text;
  } catch (error) {
    throw new Error(
      `Cannot verify r2://${e.DOCS_CONTENT_BUCKET ?? 'docs-content'}/${key}: ${error.name}`,
      { cause: error },
    );
  }
};
// Verify every advertised pair before generating or modifying any content.
const release = JSON.parse(await get('release.json'));
const versions = sortVersions(release.versions);
const modelsByVersion = {};
for (const version of versions) {
  const models = {};
  for (const library of FRONTEND_PACKAGES) {
    const key = `library-cache/schemas/depthai-viewer/${version}/${library}.json`;
    models[library] = JSON.parse(await get(key));
    reflectionIndex(models[library], library, version);
    console.log(`Verified ${key}: ${models[library].children.length} exports`);
  }
  modelsByVersion[version] = models;
}
const temp = await mkdtemp(path.join(os.tmpdir(), 'frontend-references-'));
try {
  // Render both trees successfully before touching either generated destination.
  const version = versions[0];
  const models = modelsByVersion[version];
  const catalogPath = path.join(temp, 'catalog.json');
  await writeFile(catalogPath, JSON.stringify(modelsByVersion));
  const modelsPath = path.join(temp, 'models.json');
  await writeFile(modelsPath, JSON.stringify(models));
  for (const library of FRONTEND_PACKAGES) {
    const input = path.join(temp, `${library}.json`);
    await writeFile(input, JSON.stringify(models[library]));
    const result = spawnSync(
      process.execPath,
      [
        path.join(tools, 'export_typedoc_reference.mjs'),
        '--input',
        input,
        '--output-dir',
        path.join(temp, library),
        '--frontend',
        '--models',
        modelsPath,
        '--catalog',
        catalogPath,
        '--library',
        library,
        '--version',
        version,
        '--package-name',
        `@luxonis/${library}`,
        '--project-name',
        library === 'depthai-viewer-common' ? 'Viewer Common' : 'Pipeline Library',
        '--article-root',
        `software-v3.depthai.tools.frontend-libraries.${library}.api-reference`,
      ],
      { stdio: 'inherit' },
    );
    if (result.status !== 0) throw new Error(`Reference export failed for ${library}`);
  }
  for (const library of FRONTEND_PACKAGES) {
    const destination = path.join(
      content,
      'docs/software-v3/depthai/tools/frontend-libraries',
      library,
      'api-reference',
    );
    await rm(destination, { recursive: true, force: true });
    await cp(path.join(temp, library), destination, { recursive: true });
  }
  // Build-time release snapshot; runtime selectors always read bucket-root release.json.
  await mkdir(path.join(content, 'config'), { recursive: true });
  await writeFile(
    path.join(content, 'config/frontend-libraries-release.json'),
    `${JSON.stringify({ versions }, null, 2)}\n`,
  );
  console.log(
    `Generated references from ${fixtureDir ? 'LOCAL FIXTURES (not bucket verification)' : 'verified R2 artifacts'}; latest ${version}`,
  );
} finally {
  await rm(temp, { recursive: true, force: true });
}
