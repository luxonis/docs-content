#!/usr/bin/env node
import { createHash } from "node:crypto";
import { cp, mkdir, readdir, readFile, rm, stat, writeFile } from "node:fs/promises";
import { existsSync } from "node:fs";
import path from "node:path";

const releaseId = process.env.CONTENT_RELEASE_ID ?? process.env.GITHUB_SHA ?? "local";
const outputDir = process.env.CONTENT_BUNDLE_DIR ?? "dist/content-bundle";
const copiedRoots = [
  "docs",
  "partials",
  "faqs",
  "flows",
  "charts",
  "swaggers",
  "config",
  "changelog",
  "archive",
  "assets",
];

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

  if (existsSync(root)) {
    await visit(root);
  }

  return files.sort();
}

async function hashFile(filePath) {
  const bytes = await readFile(filePath);
  return createHash("sha256").update(bytes).digest("hex");
}

await rm(outputDir, { recursive: true, force: true });
await mkdir(outputDir, { recursive: true });

for (const root of copiedRoots) {
  if (existsSync(root)) {
    await cp(root, path.join(outputDir, root), { recursive: true });
  }
}

const inventory = {};
for (const root of copiedRoots) {
  if (!existsSync(root)) continue;
  for (const file of await listFiles(root)) {
    const normalized = file.split(path.sep).join("/");
    inventory[normalized] = {
      sha256: await hashFile(file),
      bytes: (await stat(file)).size,
    };
  }
}

const manifest = {
  schemaVersion: 1,
  bundleType: process.env.CONTENT_BUNDLE_TYPE ?? "preview",
  releaseId,
  sourceRef: process.env.GITHUB_REF ?? "local",
  createdAt: new Date().toISOString(),
  runtimeContract: 1,
  languages: {
    source: "en",
    localized: ["zh"],
  },
  roots: copiedRoots.filter((root) => existsSync(root)),
  inventory,
};

await writeFile(path.join(outputDir, "manifest.json"), `${JSON.stringify(manifest, null, 2)}\n`);
console.log(`Built content bundle at ${outputDir}`);
console.log(`Files: ${Object.keys(inventory).length}`);
