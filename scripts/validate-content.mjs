#!/usr/bin/env node
import { existsSync } from "node:fs";

const requiredPaths = [
  "docs",
  "partials",
  "faqs",
  "flows",
  "charts",
  "swaggers",
  "config/documentation.toml",
  "config/redirects.toml",
  "config/libraries.toml",
];

const missing = requiredPaths.filter((path) => !existsSync(path));

if (missing.length > 0) {
  console.error("Missing required content paths:");
  for (const path of missing) {
    console.error(`- ${path}`);
  }
  process.exit(1);
}

console.log("Content tree validation passed.");
