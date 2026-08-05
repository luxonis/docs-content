#!/usr/bin/env node
// Deletes preview bundles for closed PRs and leaves a deleted.json tombstone.
import {
  DeleteObjectsCommand,
  HeadObjectCommand,
  ListObjectsV2Command,
  PutObjectCommand,
  S3Client,
} from "@aws-sdk/client-s3";

const bucket = requiredEnv("DOCS_CONTENT_BUCKET");
const githubToken = requiredEnv("GITHUB_TOKEN");
const [owner, repo] = requiredEnv("GITHUB_REPOSITORY").split("/");
const serverUrl = process.env.GITHUB_SERVER_URL ?? "https://github.com";
const apiUrl = process.env.GITHUB_API_URL ?? "https://api.github.com";
const previewBaseDomain = process.env.DOCS_PREVIEW_BASE_DOMAIN ?? "preview.docs.luxonis.com";
const dryRun = (process.env.DRY_RUN ?? "false").toLowerCase() === "true";

const GRACE_DAYS = 2;
const REBUILD_WORKFLOW_URL = `${serverUrl}/${owner}/${repo}/actions/workflows/publish-preview.yml`;

if (!owner || !repo) {
  console.error(`Invalid GITHUB_REPOSITORY: ${process.env.GITHUB_REPOSITORY}`);
  process.exit(1);
}

const s3 = createS3Client();
const graceMs = GRACE_DAYS * 24 * 60 * 60 * 1000;
const now = Date.now();

const previewIds = await listPreviewIds();
const byPr = new Map();
for (const previewId of previewIds) {
  const match = previewId.match(/^content-pr-(\d+)-/);
  if (!match) continue;
  const prNumber = Number(match[1]);
  const list = byPr.get(prNumber) ?? [];
  list.push(previewId);
  byPr.set(prNumber, list);
}

console.log(
  `Found ${previewIds.length} preview prefixes across ${byPr.size} PR(s). dryRun=${dryRun}`,
);

let deletedPreviews = 0;

for (const [prNumber, ids] of [...byPr.entries()].sort((a, b) => a[0] - b[0])) {
  const pr = await fetchPullRequest(prNumber);
  if (!pr) {
    console.log(`PR #${prNumber}: not found via API; skipping.`);
    continue;
  }
  if (pr.state !== "closed") {
    console.log(`PR #${prNumber}: still open; keeping ${ids.length} preview(s).`);
    continue;
  }
  const closedAt = pr.closed_at ? Date.parse(pr.closed_at) : now;
  const closedForMs = now - closedAt;
  if (closedForMs < graceMs) {
    console.log(
      `PR #${prNumber}: closed ${Math.round(closedForMs / 3600000)}h ago (< grace); keeping.`,
    );
    continue;
  }

  for (const previewId of ids) {
    if (await tombstoneExists(previewId)) {
      console.log(`  ${previewId}: already tombstoned; skipping.`);
      continue;
    }
    await deletePreview(previewId, prNumber);
    deletedPreviews += 1;
  }
}

console.log(`Done. Deleted ${deletedPreviews} preview(s).`);

async function listPreviewIds() {
  const ids = [];
  let continuationToken;
  do {
    const response = await s3.send(
      new ListObjectsV2Command({
        Bucket: bucket,
        Prefix: "previews/",
        Delimiter: "/",
        ContinuationToken: continuationToken,
      }),
    );
    for (const item of response.CommonPrefixes ?? []) {
      const id = (item.Prefix ?? "").replace(/^previews\//, "").replace(/\/$/, "");
      if (id) ids.push(id);
    }
    continuationToken = response.IsTruncated ? response.NextContinuationToken : undefined;
  } while (continuationToken);
  return ids;
}

async function tombstoneExists(previewId) {
  try {
    await s3.send(
      new HeadObjectCommand({ Bucket: bucket, Key: `previews/${previewId}/deleted.json` }),
    );
    return true;
  } catch (error) {
    const status = error?.$metadata?.httpStatusCode;
    if (status === 404 || error?.name === "NotFound") return false;
    throw error;
  }
}

async function deletePreview(previewId, prNumber) {
  const prefix = `previews/${previewId}/`;
  const keys = [];
  let continuationToken;
  do {
    const response = await s3.send(
      new ListObjectsV2Command({
        Bucket: bucket,
        Prefix: prefix,
        ContinuationToken: continuationToken,
      }),
    );
    for (const object of response.Contents ?? []) {
      if (object.Key) keys.push(object.Key);
    }
    continuationToken = response.IsTruncated ? response.NextContinuationToken : undefined;
  } while (continuationToken);

  console.log(`  ${previewId}: deleting ${keys.length} object(s)${dryRun ? " (dry-run)" : ""}`);
  if (dryRun) return;

  for (let i = 0; i < keys.length; i += 1000) {
    const batch = keys.slice(i, i + 1000);
    await s3.send(
      new DeleteObjectsCommand({
        Bucket: bucket,
        Delete: { Objects: batch.map((Key) => ({ Key })), Quiet: true },
      }),
    );
  }

  const tombstone = {
    previewId,
    prNumber,
    deletedAt: new Date(now).toISOString(),
    reason: "pr-closed",
    previewUrl: `https://${previewId}.${previewBaseDomain}/`,
    prUrl: `${serverUrl}/${owner}/${repo}/pull/${prNumber}`,
    rebuildUrl: REBUILD_WORKFLOW_URL,
  };
  await s3.send(
    new PutObjectCommand({
      Bucket: bucket,
      Key: `previews/${previewId}/deleted.json`,
      Body: JSON.stringify(tombstone, null, 2),
      ContentType: "application/json; charset=utf-8",
    }),
  );
}

async function fetchPullRequest(prNumber) {
  try {
    return await githubRequest(`/repos/${owner}/${repo}/pulls/${prNumber}`);
  } catch (error) {
    if (error?.status === 404) return null;
    throw error;
  }
}

async function githubRequest(path) {
  const response = await fetch(`${apiUrl}${path}`, {
    headers: {
      Accept: "application/vnd.github+json",
      Authorization: `Bearer ${githubToken}`,
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "luxonis-docs-preview-cleanup",
    },
  });
  if (!response.ok) {
    const text = await response.text().catch(() => "");
    const error = new Error(`GitHub GET ${path} failed: ${response.status} ${text}`);
    error.status = response.status;
    throw error;
  }
  return response.json();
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
    console.error(
      "cleanup-previews requires R2_ACCESS_KEY_ID/R2_SECRET_ACCESS_KEY and R2_ENDPOINT, or CLOUDFLARE_ACCOUNT_ID to derive the endpoint.",
    );
    process.exit(1);
  }

  return new S3Client({
    region: "auto",
    endpoint,
    forcePathStyle: true,
    requestChecksumCalculation: "WHEN_REQUIRED",
    responseChecksumValidation: "WHEN_REQUIRED",
    credentials: { accessKeyId, secretAccessKey },
  });
}

function requiredEnv(name) {
  const value = process.env[name];
  if (!value) {
    console.error(`Missing required environment variable: ${name}`);
    process.exit(1);
  }
  return value;
}
