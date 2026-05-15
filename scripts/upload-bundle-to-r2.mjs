#!/usr/bin/env node
import { spawn } from "node:child_process";
import { readdir } from "node:fs/promises";
import { existsSync } from "node:fs";
import path from "node:path";

const bucket = requiredEnv("DOCS_CONTENT_BUCKET");
const prefix = requiredEnv("DOCS_R2_PREFIX").replace(/^\/+|\/+$/g, "");
const bundleDir = path.resolve(process.env.CONTENT_BUNDLE_DIR ?? "dist/content-bundle");

if (!existsSync(bundleDir)) {
  console.error(`Bundle directory does not exist: ${bundleDir}`);
  process.exit(1);
}

const files = await listFiles(bundleDir);
const manifest = files.find((file) => path.relative(bundleDir, file).split(path.sep).join("/") === "manifest.json");
const uploadFiles = manifest ? files.filter((file) => file !== manifest).concat(manifest) : files;

console.log(`Uploading ${uploadFiles.length} files to r2://${bucket}/${prefix}/`);

for (const file of uploadFiles) {
  const relativePath = path.relative(bundleDir, file).split(path.sep).join("/");
  const key = `${prefix}/${relativePath}`;
  await run("npx", ["wrangler", "r2", "object", "put", `${bucket}/${key}`, "--file", file]);
}

console.log(`Uploaded bundle to r2://${bucket}/${prefix}/`);

async function listFiles(root) {
  const files = [];

  async function visit(current) {
    const entries = await readdir(current, { withFileTypes: true });
    for (const entry of entries) {
      const fullPath = path.join(current, entry.name);
      if (entry.isDirectory()) {
        await visit(fullPath);
      } else if (entry.isFile()) {
        files.push(fullPath);
      }
    }
  }

  await visit(root);
  return files.sort();
}

function run(command, args) {
  return new Promise((resolve, reject) => {
    const child = spawn(command, args, { stdio: "inherit", shell: process.platform === "win32" });
    child.on("exit", (code) => {
      if (code === 0) resolve();
      else reject(new Error(`${command} ${args.join(" ")} failed with exit code ${code}`));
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
