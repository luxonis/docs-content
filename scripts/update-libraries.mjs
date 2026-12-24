#!/usr/bin/env node
import { readFile } from "node:fs/promises";
import { HeadObjectCommand, PutObjectCommand, S3Client } from "@aws-sdk/client-s3";
import * as TOML from "@ltd/j-toml";
import semver from "semver";

const bucket = process.env.DOCS_ASSETS_BUCKET ?? "docs-assets";
const configPath = process.env.LIBRARIES_CONFIG_PATH ?? "config/libraries.toml";
// Safety cap: on a fresh bucket every version is "missing", which could queue
// hundreds of heavy analysis builds. Raise via env to backfill in batches.
const maxAnalyzeDispatch = Number(process.env.MAX_ANALYZE_DISPATCH ?? "25");
// Sources we know how to generate an API schema for (see analyze-library.mjs).
const ANALYZABLE_SOURCES = new Set(["pypi", "github-releases"]);

function env(...names) {
  for (const name of names) {
    if (process.env[name]) return process.env[name];
  }
  return undefined;
}

function buildR2Client() {
  const endpoint = env("R2_ENDPOINT");
  const accessKeyId = env("R2_ASSETS_ACCESS_KEY_ID", "R2_ACCESS_KEY_ID");
  const secretAccessKey = env("R2_ASSETS_SECRET_ACCESS_KEY", "R2_SECRET_ACCESS_KEY");

  if (!endpoint || !accessKeyId || !secretAccessKey) {
    throw new Error("R2_ENDPOINT and R2 asset credentials are required");
  }

  return new S3Client({
    region: "auto",
    endpoint,
    credentials: { accessKeyId, secretAccessKey },
  });
}

function libraryLanguage(library) {
  if (library.source === "pypi") return "python";
  return library.language;
}

function sortVersionsDescending(versions) {
  return Array.from(new Set(versions))
    .map((version) => ({ version, coerced: semver.coerce(version) }))
    .filter(({ coerced }) => coerced !== null)
    .sort((a, b) => semver.rcompare(a.coerced, b.coerced))
    .map(({ version }) => version);
}

function isAtLeast(version, minVersion) {
  if (!minVersion) return true;
  const coercedVersion = semver.coerce(version);
  const coercedMin = semver.coerce(minVersion);
  if (!coercedVersion || !coercedMin) return true;
  return semver.gte(coercedVersion, coercedMin);
}

async function fetchJson(url, init) {
  const response = await fetch(url, init);
  if (!response.ok) {
    throw new Error(`Failed to fetch ${url}: ${response.status} ${response.statusText}`);
  }
  return response.json();
}

async function pypiVersions(packageName, minVersion) {
  const data = await fetchJson(`https://pypi.org/pypi/${packageName}/json`);
  return sortVersionsDescending(
    Object.keys(data.releases ?? {}).filter((version) => isAtLeast(version, minVersion)),
  );
}

async function githubReleaseVersions(repoName, minVersion) {
  const headers = {
    Accept: "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
  };
  const githubToken = env("GITHUB_TOKEN");
  if (githubToken) headers.Authorization = `Bearer ${githubToken}`;

  const releases = await fetchJson(
    `https://api.github.com/repos/${repoName}/releases?per_page=100`,
    { headers },
  );
  return sortVersionsDescending(
    releases
      .filter((release) => !release.draft)
      .map((release) => release.tag_name)
      .filter((tag) => isAtLeast(tag, minVersion)),
  );
}

async function robotHubAgentVersions(minVersion) {
  const data = await fetchJson("https://robothub.luxonis.com/api/software-v3/depthai/agent");
  return data
    .filter((entry) => !minVersion || Number(entry.version) > Number(minVersion))
    .map((entry) => String(entry.version));
}

async function versionsForLibrary(library) {
  const minVersion = library["oldest-shown-version"] ?? null;
  switch (library.source) {
    case "pypi":
      return pypiVersions(library["package-name"], minVersion);
    case "github-releases":
      return githubReleaseVersions(library.repo.name, minVersion);
    case "robothub-agent":
      return robotHubAgentVersions(minVersion);
    default:
      throw new Error(`Unsupported library source: ${library.source}`);
  }
}

async function schemaExists(client, libraryKey, version) {
  try {
    await client.send(
      new HeadObjectCommand({ Bucket: bucket, Key: `libs/${libraryKey}/${version}/schema` }),
    );
    return true;
  } catch (error) {
    if (error?.name === "NotFound" || error?.$metadata?.httpStatusCode === 404) return false;
    throw error;
  }
}

// Trigger the task-library-analyze workflow for one {library, version}. Uses
// workflow_dispatch, which fires even when authenticated with GITHUB_TOKEN.
async function dispatchAnalysis(libraryKey, version) {
  if (dryRun) {
    console.log(`  (dry run) would dispatch analysis for ${libraryKey}@${version}`);
    return true;
  }
  const repo = env("GITHUB_REPOSITORY") ?? "luxonis/docs-content";
  const ref = env("GITHUB_REF_NAME") ?? "main";
  const token = env("GITHUB_TOKEN");
  if (!token) {
    console.warn(`  skipping dispatch for ${libraryKey}@${version}: GITHUB_TOKEN not set`);
    return false;
  }
  const response = await fetch(
    `https://api.github.com/repos/${repo}/actions/workflows/task-library-analyze.yml/dispatches`,
    {
      method: "POST",
      headers: {
        Accept: "application/vnd.github+json",
        Authorization: `Bearer ${token}`,
        "X-GitHub-Api-Version": "2022-11-28",
      },
      body: JSON.stringify({ ref, inputs: { library: libraryKey, version } }),
    },
  );
  if (!response.ok) {
    console.warn(
      `  failed to dispatch analysis for ${libraryKey}@${version}: ${response.status} ${response.statusText}`,
    );
    return false;
  }
  console.log(`  dispatched analysis for ${libraryKey}@${version}`);
  return true;
}

// For each library: versions missing a schema in R2, plus configured branches
// (which are moving targets and are always re-analyzed).
async function schemaTargetsForLibrary(client, libraryKey, library, versions) {
  if (!ANALYZABLE_SOURCES.has(library.source)) return [];
  const targets = [];
  for (const version of versions) {
    if (dryRun || !(await schemaExists(client, libraryKey, version))) {
      targets.push(version);
    }
  }
  for (const branch of library.branches ?? []) {
    targets.push(branch);
  }
  return targets;
}

const config = TOML.parse(await readFile(configPath, "utf8"), 1.0, "section");
const dryRun = process.env.DRY_RUN === "true";
const r2 = dryRun ? null : buildR2Client();

let dispatched = 0;
let skipped = 0;

for (const [libraryKey, library] of Object.entries(config)) {
  // These release indexes and schemas are published by the source monorepo.
  if (library.source === "typedoc-r2") continue;
  console.log(`Updating ${libraryKey}...`);
  const versions = await versionsForLibrary(library);
  const manifest = {
    language: libraryLanguage(library),
    latestVersion: versions[0] ?? null,
    versions,
  };

  if (!dryRun) {
    await r2.send(
      new PutObjectCommand({
        Bucket: bucket,
        Key: `libs/${libraryKey}/manifest.json`,
        Body: `${JSON.stringify(manifest, null, 2)}\n`,
        ContentType: "application/json; charset=utf-8",
      }),
    );
  }

  console.log(
    `Updated ${libraryKey}: latestVersion=${manifest.latestVersion ?? "null"}, versions=${versions.length}`,
  );

  // Queue schema analysis for versions that don't have one yet.
  const targets = await schemaTargetsForLibrary(r2, libraryKey, library, versions);
  for (const version of targets) {
    if (dispatched >= maxAnalyzeDispatch) {
      skipped++;
      continue;
    }
    if (await dispatchAnalysis(libraryKey, version)) dispatched++;
  }
}

console.log(`Schema analysis dispatched: ${dispatched}`);
if (skipped > 0) {
  console.log(
    `Schema analysis skipped ${skipped} version(s) due to MAX_ANALYZE_DISPATCH=${maxAnalyzeDispatch}; re-run to continue backfilling.`,
  );
}
