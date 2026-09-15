#!/usr/bin/env node
import { createHash } from "node:crypto";
import { existsSync } from "node:fs";
import { readFile, readdir } from "node:fs/promises";
import path from "node:path";
import { DeleteObjectCommand, HeadObjectCommand, ListObjectsV2Command, PutObjectCommand, S3Client } from "@aws-sdk/client-s3";

const bucket = process.env.DOCS_SEARCH_BUCKET ?? "docs-search-embeding";
const bundleDir = path.resolve(process.env.CONTENT_BUNDLE_DIR ?? "dist/content-bundle");
const searchRoot = path.join(bundleDir, "ai-search");
const metadataPath = path.join(searchRoot, "metadata.json");
const releaseId = process.env.CONTENT_RELEASE_ID ?? process.env.GITHUB_SHA ?? "local";
const concurrency = Number(process.env.R2_SEARCH_UPLOAD_CONCURRENCY ?? process.env.R2_UPLOAD_CONCURRENCY ?? "12");
const cleanupStale = process.env.R2_SEARCH_CLEANUP_STALE !== "false";
const s3Client = createS3Client();

if (!Number.isInteger(concurrency) || concurrency < 1) {
  console.error(`Invalid R2_SEARCH_UPLOAD_CONCURRENCY: ${process.env.R2_SEARCH_UPLOAD_CONCURRENCY}`);
  process.exit(1);
}

if (!existsSync(searchRoot) || !existsSync(metadataPath)) {
  console.error(`AI Search bundle output does not exist: ${searchRoot}`);
  console.error("Run npm run build before uploading search documents.");
  process.exit(1);
}

const aiSearchMetadata = JSON.parse(await readFile(metadataPath, "utf8"));
const files = (await listFiles(searchRoot))
  .filter((file) => relativeSearchPath(file) === "metadata.json" || relativeSearchPath(file).startsWith("en/"))
  .filter((file) => file.endsWith(".md") || relativeSearchPath(file) === "metadata.json");
const desiredKeys = new Set(files.map((file) => keyFor(file)));

console.log(`Uploading ${files.length} AI Search files to r2://${bucket}/ai-search/`);
console.log(`Upload concurrency: ${concurrency}`);

const stats = { uploaded: 0, skipped: 0 };
await uploadMany(files, concurrency, stats);

if (cleanupStale) {
  await deleteStaleObjects(desiredKeys);
}

console.log(`AI Search upload complete: ${stats.uploaded} uploaded, ${stats.skipped} unchanged`);

async function uploadMany(paths, limit, stats) {
  let nextIndex = 0;
  const failures = [];
  const total = paths.length;

  async function worker() {
    while (true) {
      const index = nextIndex;
      nextIndex += 1;
      if (index >= total) return;

      const file = paths[index];
      try {
        const uploaded = await uploadOneIfChanged(file);
        if (uploaded) stats.uploaded += 1;
        else stats.skipped += 1;
        const completed = stats.uploaded + stats.skipped;
        if (completed % 100 === 0 || completed === total) {
          console.log(`Processed ${completed}/${total} files (${stats.uploaded} uploaded, ${stats.skipped} unchanged)`);
        }
      } catch (error) {
        failures.push({ file, error });
        console.error(`Failed AI Search upload: ${relativeSearchPath(file)}`);
        console.error(formatS3Error(error));
      }
    }
  }

  await Promise.all(Array.from({ length: Math.min(limit, total) }, () => worker()));

  if (failures.length > 0) {
    console.error(`AI Search R2 upload failed for ${failures.length} file(s):`);
    for (const failure of failures.slice(0, 20)) console.error(`- ${relativeSearchPath(failure.file)}`);
    if (failures.length > 20) console.error(`...and ${failures.length - 20} more`);
    process.exit(1);
  }
}

async function uploadOneIfChanged(file) {
  const body = await readFile(file);
  const sha256 = createHash("sha256").update(body).digest("hex");
  const key = keyFor(file);

  try {
    const head = await s3Client.send(new HeadObjectCommand({ Bucket: bucket, Key: key }));
    if (head.Metadata?.sha256 === sha256) return false;
  } catch (error) {
    if (!isHeadObjectMiss(error)) throw error;
  }

  await s3Client.send(
    new PutObjectCommand({
      Bucket: bucket,
      Key: key,
      Body: body,
      ContentType: contentTypeFor(file),
      Metadata: metadataFor(file, sha256),
    }),
  );
  return true;
}

async function deleteStaleObjects(desiredKeys) {
  let deleted = 0;
  let continuationToken;
  do {
    const listed = await s3Client.send(new ListObjectsV2Command({
      Bucket: bucket,
      Prefix: "ai-search/",
      ContinuationToken: continuationToken,
    }));

    for (const object of listed.Contents ?? []) {
      if (!object.Key || desiredKeys.has(object.Key)) continue;
      await s3Client.send(new DeleteObjectCommand({ Bucket: bucket, Key: object.Key }));
      deleted += 1;
    }

    continuationToken = listed.IsTruncated ? listed.NextContinuationToken : undefined;
  } while (continuationToken);

  if (deleted > 0) console.log(`Deleted ${deleted} stale AI Search object(s) from r2://${bucket}/ai-search/`);
}

function metadataFor(file, sha256) {
  const relativePath = relativeSearchPath(file);
  const bundlePath = `ai-search/${relativePath}`;
  const searchMetadata = aiSearchMetadata[bundlePath];

  return Object.fromEntries(
    Object.entries({
      route: searchMetadata?.route,
      title: searchMetadata?.title,
      keywords: searchMetadata?.keywords,
      lang: searchMetadata?.lang,
      section: searchMetadata?.section,
      kind: searchMetadata?.kind ?? (relativePath === "metadata.json" ? "metadata" : undefined),
      release_id: releaseId,
      sha256,
    })
      .map(([key, value]) => [key, toHeaderValue(value)])
      .filter(([, value]) => typeof value === "string" && value.length > 0),
  );
}

function toHeaderValue(value) {
  if (typeof value !== "string") return undefined;
  let ascii = "";
  for (const char of value.replace(/[™®©]/g, "").normalize("NFKD")) {
    const code = char.codePointAt(0);
    if (code >= 0x20 && code <= 0x7e) ascii += char;
    else if (code === 0x09 || code === 0x0a || code === 0x0d) ascii += " ";
  }
  return ascii.replace(/  +/g, " ").trim();
}

async function listFiles(root) {
  const foundFiles = [];
  async function visit(current) {
    const entries = await readdir(current, { withFileTypes: true });
    for (const entry of entries) {
      const fullPath = path.join(current, entry.name);
      if (entry.isDirectory()) await visit(fullPath);
      else if (entry.isFile()) foundFiles.push(fullPath);
    }
  }
  await visit(root);
  return foundFiles.sort();
}

function keyFor(file) {
  return `ai-search/${relativeSearchPath(file)}`;
}

function relativeSearchPath(file) {
  return path.relative(searchRoot, file).split(path.sep).join("/");
}

function createS3Client() {
  const accessKeyId = process.env.R2_ACCESS_KEY_ID ?? process.env.R2_ASSETS_ACCESS_KEY_ID;
  const secretAccessKey = process.env.R2_SECRET_ACCESS_KEY ?? process.env.R2_ASSETS_SECRET_ACCESS_KEY;
  const accountId = process.env.CLOUDFLARE_ACCOUNT_ID;
  const endpoint = process.env.R2_ENDPOINT ?? (accountId ? `https://${accountId}.r2.cloudflarestorage.com` : undefined);

  if (!accessKeyId || !secretAccessKey || !endpoint) {
    console.error("AI Search upload requires R2_ACCESS_KEY_ID/R2_SECRET_ACCESS_KEY and R2_ENDPOINT, or CLOUDFLARE_ACCOUNT_ID to derive the endpoint.");
    process.exit(1);
  }

  return new S3Client({
    region: "auto",
    endpoint,
    forcePathStyle: true,
    requestChecksumCalculation: "WHEN_REQUIRED",
    responseChecksumValidation: "WHEN_REQUIRED",
    maxAttempts: 3,
    credentials: { accessKeyId, secretAccessKey },
  });
}

function contentTypeFor(file) {
  if (file.endsWith(".json")) return "application/json; charset=utf-8";
  if (file.endsWith(".md")) return "text/markdown; charset=utf-8";
  return "application/octet-stream";
}

function isHeadObjectMiss(error) {
  // R2 sometimes reports a missing object from HeadObject as UnknownError with a 404 status.
  // Treat HeadObject failures as a cache miss unless it is clearly an auth error.
  const status = error?.$metadata?.httpStatusCode;
  if (status === 401 || status === 403) return false;
  return status === 404 || error?.name === "NotFound" || error?.Code === "NoSuchKey" || error?.name === "UnknownError";
}

function formatS3Error(error) {
  if (!(error instanceof Error)) return String(error);
  const metadata = error.$metadata ? ` metadata=${JSON.stringify(error.$metadata)}` : "";
  const code = error.Code || error.code || error.name;
  return `${code}: ${error.message}${metadata}`;
}
