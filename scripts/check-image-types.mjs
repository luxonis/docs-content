#!/usr/bin/env node
// The uploader sets the content type from the file extension. Support Chat rejects mismatches.
import { readFileSync, readdirSync } from "node:fs";
import { extname, join, sep } from "node:path";

const imageTypes = new Set(["webp", "png", "jpeg", "gif", "svg", "ico", "avif"]);
const otherRasterTypes = new Set(["bmp", "tif", "tiff", "jfif", "apng", "heic", "heif", "jxl"]);
const images = join("assets", "static", "images") + sep;

function imageType(bytes) {
  const header = bytes.toString("latin1", 0, 12);
  if (header.startsWith("RIFF") && header.slice(8) === "WEBP") return "webp";
  if (header.startsWith("\x89PNG\r\n\x1a\n")) return "png";
  if (header.startsWith("\xff\xd8\xff")) return "jpeg";
  if (header.startsWith("GIF87a") || header.startsWith("GIF89a")) return "gif";
  if (header.startsWith("\x00\x00\x01\x00")) return "ico";
  if (header.slice(4, 8) === "ftyp") {
    // AVIF can be the major brand or one of the compatible brands after the minor version.
    const end = Math.min(bytes.readUInt32BE() || bytes.length, bytes.length);
    for (let i = 8; i + 4 <= end; i += 4) {
      if (i !== 12 && /^avi[fs]$/.test(bytes.toString("latin1", i, i + 4))) return "avif";
    }
  }

  const xml = bytes
    .toString("utf8")
    .replace(/<!--[\s\S]*?-->/g, "")
    .trimStart() // Also removes a UTF-8 BOM.
    .replace(/^(?:<\?[\s\S]*?\?>\s*)+/, "")
    .replace(/^<!DOCTYPE\s+svg\b[^[>]*(?:\[[\s\S]*?\]\s*)?>\s*/, "");
  return /^<(?:[A-Za-z_][\w.-]*:)?svg(?=[\s/>])/.test(xml) ? "svg" : "unknown";
}

const problems = [];
let count = 0;
for (const entry of readdirSync("assets", { recursive: true, withFileTypes: true })) {
  if (!entry.isFile()) continue;
  const path = join(entry.parentPath, entry.name);
  const inImages = path.startsWith(images);
  const extension = extname(entry.name).slice(1);
  const lower = extension.toLowerCase();
  const expected = lower === "jpg" ? "jpeg" : lower;
  const checkType = imageTypes.has(expected);
  if (!checkType && !(inImages && otherRasterTypes.has(expected))) continue;

  count++;
  if (extension !== lower) problems.push(`${path}: use a lowercase extension (.${lower})`);
  if (checkType) {
    const actual = imageType(readFileSync(path));
    if (actual !== expected) problems.push(`${path}: expected ${expected}, found ${actual}`);
  }
  if (
    inImages &&
    expected !== "svg" &&
    expected !== "webp" &&
    !/\.(excalidraw|drawio)\.png$/i.test(entry.name)
  ) {
    problems.push(`${path}: use .webp for raster images in ${images}`);
  }
}

if (problems.length > 0) {
  console.error(`Found ${problems.length} problems in ${count} images:`);
  for (const problem of problems) console.error(`- ${problem}`);
  process.exit(1);
}

console.log(`Image type check passed for ${count} images.`);
