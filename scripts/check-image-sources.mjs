#!/usr/bin/env node
// Docs images must live in assets/static/images. A hot-linked image can break or change
// without review, and Luxonis Support Chat only shows and reads images from docs.luxonis.com.
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";

const roots = ["docs", "partials"];
const imageSources = [
  /\{%\s*img\b[^%]*?\bsrc="(https?:\/\/[^"]+)"/g,
  /!\[[^\]]*\]\((https?:\/\/[^)\s]+)/g,
  /<img\b[^>]*?\bsrc="(https?:\/\/[^"]+)"/g,
];

// The reference generators (tools/pydoctor_reference, tools/typedoc_reference) rewrite these
// pages on every run, so their images have to be fixed in the source repositories instead.
const isGenerated = (text) =>
  /^description\s*=\s*"Generated API reference/m.test(text.slice(0, 600));

function* files(dir) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) yield* files(path);
    else if (/\.mdoc?$/.test(entry.name)) yield path;
  }
}

const problems = [];
for (const root of roots) {
  for (const path of files(root)) {
    const text = readFileSync(path, "utf8");
    if (isGenerated(text)) continue;
    for (const pattern of imageSources) {
      for (const match of text.matchAll(pattern)) {
        const line = text.slice(0, match.index).split("\n").length;
        problems.push(`${path}:${line} ${match[1]}`);
      }
    }
  }
}

if (problems.length > 0) {
  console.error("Images must be stored in assets/static/images, not linked from another site:");
  for (const problem of problems) console.error(`- ${problem}`);
  process.exit(1);
}

console.log("Image source check passed.");
