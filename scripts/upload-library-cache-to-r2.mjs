#!/usr/bin/env node
// Uploads the shared library-cache (API schemas) to a release-independent prefix in R2.
//
// Schemas are large (~23MB) and immutable per (library, version), so they live once at
// r2://<bucket>/library-cache/ and are shared across every content release instead of being
// duplicated into each releases/<id>/ bundle. This decouples library/schema updates from content
// rebuilds and keeps per-release bundles small.
//
// Objects are content-addressable by version, so existing schema objects are skipped (HEAD check);
// only new versions are uploaded. index.json is always refreshed.
import { existsSync } from "node:fs";
import { readFile, readdir } from "node:fs/promises";
import path from "node:path";
import { HeadObjectCommand, PutObjectCommand, S3Client } from "@aws-sdk/client-s3";

const bucket = requiredEnv("DOCS_CONTENT_BUCKET");
const prefix = (process.env.SHARED_LIBRARY_CACHE_PREFIX ?? "library-cache").replace(/^\/+|\/+$/g, "");
const cacheDir = path.resolve(process.env.SHARED_LIBRARY_CACHE_DIR ?? "dist/library-cache");
const concurrency = Number(process.env.R2_UPLOAD_CONCURRENCY ?? "12");
const maxRetries = Number(process.env.R2_UPLOAD_RETRIES ?? "5");

if (!existsSync(cacheDir)) {
  console.log(`No shared library cache at ${cacheDir}; nothing to upload.`);
  process.exit(0);
}

const s3Client = createS3Client();
const files = await listFiles(cacheDir);
if (files.length === 0) {
  console.log(`Shared library cache at ${cacheDir} is empty; nothing to upload.`);
  process.exit(0);
}

console.log(`Uploading shared library cache: ${files.length} files to r2://${bucket}/${prefix}/`);

let uploaded = 0;
let skipped = 0;
await uploadMany(files, concurrency);
console.log(`Shared library cache: uploaded ${uploaded}, skipped ${skipped} existing, to r2://${bucket}/${prefix}/`);

async function uploadMany(paths, limit) {
  let nextIndex = 0;
  const failures = [];
  async function worker() {
    while (true) {
      const index = nextIndex;
      nextIndex += 1;
      if (index >= paths.length) return;
      const file = paths[index];
      try {
        await uploadOne(file);
      } catch (error) {
        failures.push({ file, error });
        console.error(`Failed upload: ${relative(file)}`);
        console.error(error instanceof Error ? error.message : String(error));
      }
    }
  }
  await Promise.all(Array.from({ length: Math.min(limit, paths.length) }, () => worker()));
  if (failures.length > 0) {
    console.error(`Shared library cache upload failed for ${failures.length} file(s).`);
    process.exit(1);
  }
}

async function uploadOne(file) {
  const rel = relative(file);
  const key = `${prefix}/${rel}`;
  // Schema objects are immutable by (library, version) — skip if already present. index.json is a
  // build-specific manifest and is always refreshed.
  const immutable = rel !== "index.json";
  if (immutable && (await objectExists(key))) {
    skipped += 1;
    return;
  }
  let lastError;
  for (let attempt = 0; attempt <= maxRetries; attempt += 1) {
    try {
      await s3Client.send(
        new PutObjectCommand({ Bucket: bucket, Key: key, Body: await readFile(file), ContentType: contentTypeFor(file) }),
      );
      uploaded += 1;
      return;
    } catch (error) {
      lastError = error;
      if (attempt >= maxRetries) break;
      await sleep(Math.min(30_000, 1_000 * 2 ** attempt) + Math.floor(Math.random() * 500));
    }
  }
  throw lastError;
}

async function objectExists(key) {
  try {
    await s3Client.send(new HeadObjectCommand({ Bucket: bucket, Key: key }));
    return true;
  } catch (error) {
    const status = error?.$metadata?.httpStatusCode;
    const code = error?.Code ?? error?.name;
    if (status === 404 || code === "NotFound" || code === "NoSuchKey") return false;
    throw error;
  }
}

async function listFiles(root) {
  const found = [];
  async function visit(current) {
    for (const entry of await readdir(current, { withFileTypes: true })) {
      const full = path.join(current, entry.name);
      if (entry.isDirectory()) await visit(full);
      else if (entry.isFile()) found.push(full);
    }
  }
  await visit(root);
  return found.sort();
}

function relative(file) {
  return path.relative(cacheDir, file).split(path.sep).join("/");
}

function createS3Client() {
  const accessKeyId = process.env.R2_ACCESS_KEY_ID ?? process.env.R2_ASSETS_ACCESS_KEY_ID;
  const secretAccessKey = process.env.R2_SECRET_ACCESS_KEY ?? process.env.R2_ASSETS_SECRET_ACCESS_KEY;
  const accountId = process.env.CLOUDFLARE_ACCOUNT_ID;
  const endpoint = process.env.R2_ENDPOINT ?? (accountId ? `https://${accountId}.r2.cloudflarestorage.com` : undefined);
  if (!accessKeyId || !secretAccessKey || !endpoint) {
    console.error("Uploading the shared library cache requires R2_ACCESS_KEY_ID/R2_SECRET_ACCESS_KEY and R2_ENDPOINT, or CLOUDFLARE_ACCOUNT_ID to derive the endpoint.");
    process.exit(1);
  }
  return new S3Client({
    region: "auto",
    endpoint,
    forcePathStyle: true,
    requestChecksumCalculation: "WHEN_REQUIRED",
    responseChecksumValidation: "WHEN_REQUIRED",
    maxAttempts: 1,
    credentials: { accessKeyId, secretAccessKey },
  });
}

function contentTypeFor(file) {
  if (file.endsWith(".json")) return "application/json; charset=utf-8";
  return "application/octet-stream";
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function requiredEnv(name) {
  const value = process.env[name];
  if (!value) {
    console.error(`Missing required environment variable: ${name}`);
    process.exit(1);
  }
  return value;
}
