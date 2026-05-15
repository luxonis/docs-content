#!/usr/bin/env node
import { lstat, rm, symlink } from "node:fs/promises";
import { existsSync } from "node:fs";
import path from "node:path";

const runtimePath = path.resolve(process.argv[2] ?? "../docs-runtime");
const linkPath = path.resolve("runtime");

if (!existsSync(runtimePath)) {
  console.error(`Runtime repo not found: ${runtimePath}`);
  process.exit(1);
}

if (existsSync(linkPath)) {
  const current = await lstat(linkPath);
  if (!current.isSymbolicLink()) {
    console.error(`${linkPath} exists and is not a symlink; refusing to replace it.`);
    process.exit(1);
  }
  await rm(linkPath);
}

await symlink(runtimePath, linkPath, "dir");
console.log(`Linked ${linkPath} -> ${runtimePath}`);
