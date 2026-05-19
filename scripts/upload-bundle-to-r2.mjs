#!/usr/bin/env node
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { readdir } from "node:fs/promises";
import path from "node:path";

const bucket = requiredEnv("DOCS_CONTENT_BUCKET");
const prefix = requiredEnv("DOCS_R2_PREFIX").replace(/^\/+|\/+$/g, "");
const bundleDir = path.resolve(process.env.CONTENT_BUNDLE_DIR ?? "dist/content-bundle");
const concurrency = Number(process.env.R2_UPLOAD_CONCURRENCY ?? "16");

if (!Number.isInteger(concurrency) || concurrency < 1) {
  console.error(`Invalid R2_UPLOAD_CONCURRENCY: ${process.env.R2_UPLOAD_CONCURRENCY}`);
  process.exit(1);
}

if (!existsSync(bundleDir)) {
  console.error(`Bundle directory does not exist: ${bundleDir}`);
  process.exit(1);
}

const files = await listFiles(bundleDir);
const manifest = files.find((file) => relativeBundlePath(file) === "manifest.json");
const uploadFiles = manifest ? files.filter((file) => file !== manifest) : files;

console.log(`Uploading ${uploadFiles.length}${manifest ? " + manifest" : ""} files to r2://${bucket}/${prefix}/`);
console.log(`Upload concurrency: ${concurrency}`);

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
        if (completed % 50 === 0 || completed === total) {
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
  await run("npx", ["wrangler", "r2", "object", "put", `${bucket}/${key}`, "--file", file]);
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
