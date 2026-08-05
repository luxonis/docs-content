#!/usr/bin/env node
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { readFile, readdir } from "node:fs/promises";
import path from "node:path";
import { GetObjectCommand, PutObjectCommand, S3Client } from "@aws-sdk/client-s3";

const bucket = requiredEnv("DOCS_CONTENT_BUCKET");
const prefix = requiredEnv("DOCS_R2_PREFIX").replace(/^\/+|\/+$/g, "");
const bundleDir = path.resolve(process.env.CONTENT_BUNDLE_DIR ?? "dist/content-bundle");
const uploadMethod = process.env.R2_UPLOAD_METHOD ?? "s3";
const concurrency = Number(process.env.R2_UPLOAD_CONCURRENCY ?? (uploadMethod === "s3" ? "12" : "6"));
const maxRetries = Number(process.env.R2_UPLOAD_RETRIES ?? "5");
const s3Client = uploadMethod === "s3" ? createS3Client() : null;

if (!Number.isInteger(concurrency) || concurrency < 1) {
  console.error(`Invalid R2_UPLOAD_CONCURRENCY: ${process.env.R2_UPLOAD_CONCURRENCY}`);
  process.exit(1);
}

if (!Number.isInteger(maxRetries) || maxRetries < 0) {
  console.error(`Invalid R2_UPLOAD_RETRIES: ${process.env.R2_UPLOAD_RETRIES}`);
  process.exit(1);
}

if (!existsSync(bundleDir)) {
  console.error(`Bundle directory does not exist: ${bundleDir}`);
  process.exit(1);
}

const files = (await listFiles(bundleDir)).filter((file) => !relativeBundlePath(file).startsWith("ai-search/"));
const manifest = files.find((file) => relativeBundlePath(file) === "manifest.json");
let uploadFiles = manifest ? files.filter((file) => file !== manifest) : files;

// Previews skip assets identical to production (the worker serves those from prod). Opt-in and
// preview-only — enable only after the runtime asset fallback is deployed, or previews 404.
const assetDiff =
  (process.env.DOCS_PREVIEW_ASSET_DIFF ?? "off").toLowerCase() === "on" && prefix.startsWith("previews/");
if (assetDiff) {
  const skipped = await computeUnchangedAssets(uploadFiles);
  if (skipped.size > 0) {
    const before = uploadFiles.length;
    uploadFiles = uploadFiles.filter((file) => !skipped.has(file));
    console.log(`Preview asset diff: skipping ${skipped.size} unchanged assets (served from production); uploading ${uploadFiles.length}/${before}.`);
  }
}

console.log(`Uploading ${uploadFiles.length}${manifest ? " + manifest" : ""} files to r2://${bucket}/${prefix}/`);
console.log(`Upload method: ${uploadMethod}`);
console.log(`Upload concurrency: ${concurrency}`);
console.log(`Upload retries per file: ${maxRetries}`);

await uploadMany(uploadFiles, concurrency);

if (manifest) {
  console.log("Uploading manifest.json last");
  await uploadOne(manifest);
}

console.log(`Uploaded bundle to r2://${bucket}/${prefix}/`);

async function uploadMany(paths, limit) {
  let nextIndex = 0;
  let completed = 0;
  const failures = [];
  const total = paths.length;

  async function worker() {
    while (true) {
      const index = nextIndex;
      nextIndex += 1;

      if (index >= total) return;

      const file = paths[index];
      try {
        await uploadOne(file);
        completed += 1;
        if (completed % 100 === 0 || completed === total) {
          console.log(`Uploaded ${completed}/${total} files`);
        }
      } catch (error) {
        failures.push({ file, error });
        console.error(`Failed upload: ${relativeBundlePath(file)}`);
        console.error(error instanceof Error ? error.message : String(error));
      }
    }
  }

  await Promise.all(Array.from({ length: Math.min(limit, total) }, () => worker()));

  if (failures.length > 0) {
    console.error(`R2 upload failed for ${failures.length} file(s):`);
    for (const failure of failures.slice(0, 20)) {
      console.error(`- ${relativeBundlePath(failure.file)}`);
    }
    if (failures.length > 20) {
      console.error(`...and ${failures.length - 20} more`);
    }
    process.exit(1);
  }
}

async function uploadOne(file) {
  const key = `${prefix}/${relativeBundlePath(file)}`;
  const label = relativeBundlePath(file);
  let lastError;

  for (let attempt = 0; attempt <= maxRetries; attempt += 1) {
    try {
      if (uploadMethod === "s3") {
        await uploadOneWithS3(file, key);
      } else if (uploadMethod === "wrangler") {
        await uploadOneWithWrangler(file, key);
      } else {
        throw new Error(`Unsupported R2_UPLOAD_METHOD: ${uploadMethod}`);
      }

      if (attempt > 0) {
        console.log(`Uploaded after retry ${attempt}: ${label}`);
      }
      return;
    } catch (error) {
      lastError = error;
      if (attempt >= maxRetries) break;

      const delayMs = retryDelayMs(attempt);
      console.warn(`Upload failed for ${label}; retrying in ${delayMs}ms (${attempt + 1}/${maxRetries})`);
        console.warn(formatUploadError(error));
      await sleep(delayMs);
    }
  }

  throw lastError;
}

async function uploadOneWithS3(file, key) {
  if (!s3Client) throw new Error("S3 client is not configured");

  await s3Client.send(
    new PutObjectCommand({
      Bucket: bucket,
      Key: key,
      // Use a Buffer instead of a ReadStream. The AWS SDK cannot safely retry
      // non-rewindable streaming request bodies; R2 transient failures then show
      // up as "non-retryable streaming request" errors. Reading each file per
      // attempt makes retries reliable. Keep concurrency moderate to bound memory.
      Body: await readFile(file),
      ContentType: contentTypeFor(file),
    }),
  );
}

async function uploadOneWithWrangler(file, key) {
  await run("npx", ["wrangler", "r2", "object", "put", `${bucket}/${key}`, "--file", file]);
}

// Asset files whose sha256 matches the current production release (no need to re-upload).
async function computeUnchangedAssets(candidateFiles) {
  if (!s3Client) {
    console.warn("Preview asset diff requires R2_UPLOAD_METHOD=s3; uploading all assets.");
    return new Set();
  }
  const [localInventory, prodInventory] = await Promise.all([readLocalInventory(), readProductionInventory()]);
  if (!localInventory || !prodInventory) {
    console.warn("Preview asset diff: production inventory unavailable; uploading all assets.");
    return new Set();
  }
  const skip = new Set();
  for (const file of candidateFiles) {
    const rel = relativeBundlePath(file);
    if (!rel.startsWith("assets/")) continue;
    const prod = prodInventory[rel];
    const local = localInventory[rel];
    if (prod && local && prod.sha256 === local.sha256) skip.add(file);
  }
  return skip;
}

async function readLocalInventory() {
  try {
    return JSON.parse(await readFile(path.join(bundleDir, "manifest.json"), "utf8")).inventory ?? null;
  } catch {
    return null;
  }
}

async function readProductionInventory() {
  const aliasKey = (process.env.DOCS_PRODUCTION_ALIAS_KEY ?? "aliases/production.json").replace(/^\/+/, "");
  const alias = await getR2Json(aliasKey);
  const release = alias?.release ?? (alias?.releaseId ? `releases/${alias.releaseId}` : null);
  if (!release) return null;
  const prodPrefix = release.replace(/^\/+|\/+$/g, "");
  if (prodPrefix === prefix) return null;
  const manifest = await getR2Json(`${prodPrefix}/manifest.json`);
  return manifest?.inventory ?? null;
}

async function getR2Json(key) {
  try {
    const response = await s3Client.send(new GetObjectCommand({ Bucket: bucket, Key: key }));
    return JSON.parse(await response.Body.transformToString());
  } catch (error) {
    const status = error?.$metadata?.httpStatusCode;
    const code = error?.Code ?? error?.name;
    if (status === 404 || code === "NoSuchKey" || code === "NotFound") return null;
    console.warn(`Preview asset diff: failed to read r2://${bucket}/${key}: ${error?.message ?? error}`);
    return null;
  }
}

async function listFiles(root) {
  const foundFiles = [];

  async function visit(current) {
    const entries = await readdir(current, { withFileTypes: true });
    for (const entry of entries) {
      const fullPath = path.join(current, entry.name);
      if (entry.isDirectory()) {
        await visit(fullPath);
      } else if (entry.isFile()) {
        foundFiles.push(fullPath);
      }
    }
  }

  await visit(root);
  return foundFiles.sort();
}

function relativeBundlePath(file) {
  return path.relative(bundleDir, file).split(path.sep).join("/");
}

function createS3Client() {
  const accessKeyId = process.env.R2_ACCESS_KEY_ID ?? process.env.R2_ASSETS_ACCESS_KEY_ID;
  const secretAccessKey = process.env.R2_SECRET_ACCESS_KEY ?? process.env.R2_ASSETS_SECRET_ACCESS_KEY;
  const accountId = process.env.CLOUDFLARE_ACCOUNT_ID;
  const endpoint = process.env.R2_ENDPOINT ?? (accountId ? `https://${accountId}.r2.cloudflarestorage.com` : undefined);

  if (!accessKeyId || !secretAccessKey || !endpoint) {
    console.error("R2_UPLOAD_METHOD=s3 requires R2_ACCESS_KEY_ID/R2_SECRET_ACCESS_KEY and R2_ENDPOINT, or CLOUDFLARE_ACCOUNT_ID to derive the endpoint.");
    console.error("You can set R2_UPLOAD_METHOD=wrangler to use wrangler r2 object put instead.");
    process.exit(1);
  }

  return new S3Client({
    region: "auto",
    endpoint,
    forcePathStyle: true,
    requestChecksumCalculation: "WHEN_REQUIRED",
    responseChecksumValidation: "WHEN_REQUIRED",
    maxAttempts: 1,
    credentials: {
      accessKeyId,
      secretAccessKey,
    },
  });
}

function contentTypeFor(file) {
  if (file.endsWith(".json")) return "application/json; charset=utf-8";
  if (file.endsWith(".mdoc") || file.endsWith(".md")) return "text/markdown; charset=utf-8";
  if (file.endsWith(".toml")) return "text/plain; charset=utf-8";
  if (file.endsWith(".html")) return "text/html; charset=utf-8";
  if (file.endsWith(".css")) return "text/css; charset=utf-8";
  if (file.endsWith(".js") || file.endsWith(".mjs")) return "text/javascript; charset=utf-8";
  if (file.endsWith(".svg")) return "image/svg+xml";
  if (file.endsWith(".png")) return "image/png";
  if (file.endsWith(".jpg") || file.endsWith(".jpeg")) return "image/jpeg";
  if (file.endsWith(".webp")) return "image/webp";
  if (file.endsWith(".gif")) return "image/gif";
  if (file.endsWith(".pdf")) return "application/pdf";
  return "application/octet-stream";
}

function formatUploadError(error) {
  if (!(error instanceof Error)) return String(error);
  const metadata = error.$metadata ? ` metadata=${JSON.stringify(error.$metadata)}` : "";
  const code = error.Code || error.code || error.name;
  return `${code}: ${error.message}${metadata}`;
}

function retryDelayMs(attempt) {
  const base = Math.min(30_000, 1_000 * 2 ** attempt);
  const jitter = Math.floor(Math.random() * 500);
  return base + jitter;
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function run(command, args) {
  return new Promise((resolve, reject) => {
    const child = spawn(command, args, {
      stdio: process.env.R2_UPLOAD_VERBOSE === "true" ? "inherit" : "pipe",
      shell: process.platform === "win32",
    });

    let stderr = "";
    if (child.stderr) {
      child.stderr.on("data", (chunk) => {
        stderr += chunk.toString();
      });
    }

    child.on("exit", (code) => {
      if (code === 0) resolve();
      else reject(new Error(`${command} ${args.join(" ")} failed with exit code ${code}\n${stderr}`));
    });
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
