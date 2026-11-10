#!/usr/bin/env node
// Prepares the rendered PR diff (`?diff` on preview pages):
//
// 1. Finds the production release built from the commit this preview is based
//    on, so the preview is compared with what the PR started from rather than
//    with whatever production is now.
// 2. Lists the pages the PR changes, including pages that use a changed partial.
//
// Writes `diff-base.json` into the content bundle (read by the docs runtime)
// and `dist/changed-pages.json` (used for the PR comment).
import { execFileSync } from "node:child_process";
import { readFile, writeFile } from "node:fs/promises";
import path from "node:path";
import { HeadObjectCommand, ListObjectsV2Command, S3Client } from "@aws-sdk/client-s3";

const bundleDir = path.resolve(process.env.CONTENT_BUNDLE_DIR ?? "dist/content-bundle");
const changedPagesFile = path.resolve(process.env.CHANGED_PAGES_FILE ?? "dist/changed-pages.json");
const bucket = process.env.DOCS_CONTENT_BUCKET ?? "docs-content";
const headSha = requiredEnv("HEAD_SHA");
const baseSha = requiredEnv("BASE_SHA");
const maxReleaseLookback = Number(process.env.DIFF_BASE_LOOKBACK ?? "30");

const diffBaseCommit = resolveDiffBaseCommit();
const changedPages = await collectChangedPages(diffBaseCommit);
// A failed lookup must not block the preview: the runtime then diffs against production.
const release = await findReleaseForCommit(diffBaseCommit).catch((error) => {
  console.warn(
    `Diff base release lookup failed: ${error instanceof Error ? error.message : String(error)}`,
  );
  return null;
});

// Lets the runtime link each change to its line in the PR's "Files changed" tab.
const pullRequestUrl = process.env.PULL_REQUEST_URL;

const diffBase = {
  ...(release ? { prefix: release.prefix, sha: release.sha } : {}),
  requestedSha: diffBaseCommit,
  ...(pullRequestUrl ? { pullRequest: { url: pullRequestUrl } } : {}),
  changedPages,
};
await writeFile(path.join(bundleDir, "diff-base.json"), `${JSON.stringify(diffBase, null, 2)}\n`);
await writeFile(changedPagesFile, `${JSON.stringify({ base: release, changedPages }, null, 2)}\n`);

if (release) {
  const note =
    release.sha === diffBaseCommit
      ? ""
      : ` (nearest published ancestor of ${diffBaseCommit.slice(0, 8)})`;
  console.log(`Diff base: ${release.prefix}${note}`);
} else {
  console.log(
    `No published release found for ${diffBaseCommit.slice(0, 8)} or its ${maxReleaseLookback} ancestors; the runtime will diff against current production.`,
  );
}
console.log(`Changed pages: ${changedPages.length}`);
for (const page of changedPages)
  console.log(
    `- ${page.status.padEnd(8)} ${page.path}${page.via ? ` (via ${page.via.join(", ")})` : ""}`,
  );

// The preview is built from the PR merge commit when actions/checkout uses the
// default merge ref; its first parent is then exactly the base it was built on.
function resolveDiffBaseCommit() {
  const checkedOut = git("rev-parse", "HEAD");
  const parents = git("rev-list", "--parents", "-n", "1", checkedOut).split(" ").slice(1);
  if (parents.length === 2 && parents[1] === headSha) return parents[0];
  return git("merge-base", baseSha, headSha);
}

async function findReleaseForCommit(commit) {
  const client = createS3Client();
  if (!client) return null;
  const candidates = git("rev-list", "--first-parent", `--max-count=${maxReleaseLookback}`, commit)
    .split("\n")
    .filter(Boolean);
  for (const sha of candidates) {
    const listed = await client.send(
      new ListObjectsV2Command({ Bucket: bucket, Prefix: `releases/${sha}-`, Delimiter: "/" }),
    );
    // releases/<sha>-<run_id>-<attempt>/ — prefer the newest run.
    const prefixes = (listed.CommonPrefixes ?? [])
      .map((entry) => entry.Prefix?.replace(/\/$/, ""))
      .filter(Boolean)
      .sort((left, right) => releaseRank(right) - releaseRank(left));
    for (const prefix of prefixes) {
      // manifest.json is uploaded last, so it marks a complete release.
      if (await objectExists(client, `${prefix}/manifest.json`)) return { prefix, sha };
    }
  }
  return null;
}

function releaseRank(prefix) {
  const [, runId = "0", attempt = "0"] = prefix.match(/-(\d+)-(\d+)$/) ?? [];
  return Number(runId) * 100 + Number(attempt);
}

async function objectExists(client, key) {
  try {
    await client.send(new HeadObjectCommand({ Bucket: bucket, Key: key }));
    return true;
  } catch {
    return false;
  }
}

async function collectChangedPages(base) {
  const routes = await loadRoutes();
  const pages = new Map();
  const add = (file, status, via) => {
    const route = routes.get(file) ?? routeFromFile(file);
    if (/(^|\/)_demo(\/|$)/.test(route) || route === "/404/") return;
    const existing = pages.get(route);
    if (existing) {
      if (via && existing.via) existing.via = [...new Set([...existing.via, ...via])];
      if (!via) Object.assign(existing, { status, via: undefined });
      return;
    }
    pages.set(route, { path: route, file, status, ...(via ? { via } : {}) });
  };

  const changedPartials = [];
  // Against the checked-out commit: that is what the preview bundle was built from.
  for (const line of git("diff", "--name-status", "-M", base, "HEAD").split("\n").filter(Boolean)) {
    const [code, ...files] = line.split("\t");
    const file = files[files.length - 1];
    if (/^docs\/.*\.mdoc$/.test(file)) {
      if (code.startsWith("R")) add(files[0], "removed");
      add(
        file,
        code === "A" || code.startsWith("R") ? "added" : code === "D" ? "removed" : "modified",
      );
    } else if (/^partials\/.*\.mdoc$/.test(file)) {
      changedPartials.push(file.replace(/^partials\//, "").replace(/\.mdoc$/, ""));
    }
  }

  for (const [file, partials] of await pagesUsingPartials(changedPartials)) {
    add(file, "modified", partials);
  }
  return [...pages.values()].sort((left, right) => left.path.localeCompare(right.path));
}

// Pages that include a changed partial directly or through other partials.
async function pagesUsingPartials(changedPartials) {
  const result = new Map();
  if (changedPartials.length === 0) return result;
  const sources = new Map();
  for (const file of trackedMdoc()) sources.set(file, await readFile(file, "utf8"));
  const references = (source, partial) =>
    [
      `file="${partial}"`,
      `file="${partial}.mdoc"`,
      `partial="${partial}"`,
      `partial="${partial}.mdoc"`,
    ].some((needle) => source.includes(needle));

  // origin partial -> partials that (transitively) include it
  const queue = changedPartials.map((partial) => ({ partial, origin: partial }));
  const seen = new Set(queue.map(({ partial }) => partial));
  while (queue.length > 0) {
    const { partial, origin } = queue.shift();
    for (const [file, source] of sources) {
      if (!references(source, partial)) continue;
      if (file.startsWith("docs/")) {
        result.set(file, [...new Set([...(result.get(file) ?? []), `${origin}.mdoc`])]);
      } else {
        const name = file.replace(/^partials\//, "").replace(/\.mdoc$/, "");
        if (!seen.has(name)) {
          seen.add(name);
          queue.push({ partial: name, origin });
        }
      }
    }
  }
  return result;
}

// Authored pages and partials only: the preview job generates docs/zh/ (machine
// translations) before this runs, and those would duplicate every English row.
function trackedMdoc() {
  return git("ls-files", "--", "docs/*.mdoc", "partials/*.mdoc").split("\n").filter(Boolean);
}

async function loadRoutes() {
  const routes = new Map();
  try {
    const routing = JSON.parse(await readFile(path.join(bundleDir, "routing.json"), "utf8"));
    for (const entry of Object.values(routing)) routes.set(entry.file, entry.path);
  } catch {
    // Fall back to path conventions below.
  }
  return routes;
}

// Mirrors routeFromFile in build-bundle.mjs, for pages missing from routing.json (deleted pages).
function routeFromFile(file) {
  const route = file
    .replace(/^docs\//, "")
    .replace(/\.mdoc$/, "")
    .replace(/\/_?index$/, "");
  if (route === "_index" || route === "index" || route === "") return "/";
  return `/${route}/`.replace(/\/+/g, "/");
}

function createS3Client() {
  const accessKeyId = process.env.R2_ACCESS_KEY_ID ?? process.env.R2_ASSETS_ACCESS_KEY_ID;
  const secretAccessKey =
    process.env.R2_SECRET_ACCESS_KEY ?? process.env.R2_ASSETS_SECRET_ACCESS_KEY;
  const accountId = process.env.CLOUDFLARE_ACCOUNT_ID;
  const endpoint =
    process.env.R2_ENDPOINT ??
    (accountId ? `https://${accountId}.r2.cloudflarestorage.com` : undefined);
  if (!accessKeyId || !secretAccessKey || !endpoint) {
    console.warn("R2 credentials are not configured; skipping diff base release lookup.");
    return null;
  }
  return new S3Client({
    region: "auto",
    endpoint,
    forcePathStyle: true,
    credentials: { accessKeyId, secretAccessKey },
  });
}

function git(...args) {
  return execFileSync("git", args, { encoding: "utf8" }).trim();
}

function requiredEnv(name) {
  const value = process.env[name];
  if (!value) {
    console.error(`Missing required environment variable: ${name}`);
    process.exit(1);
  }
  return value;
}
