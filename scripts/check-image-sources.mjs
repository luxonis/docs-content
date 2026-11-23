#!/usr/bin/env node
// Docs images must live in assets/static/images. A hot-linked image can break or change
// without review, and Luxonis Support Chat only shows and reads images from docs.luxonis.com.
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";

const roots = ["docs", "partials", "faqs"];
const remote = String.raw`(?:https?:)?\/\/[^\s"'()<>]+`;
// Image fields of Markdoc tags: img src, large-card image={ src }, link-card and features
// image-src, titleImageSrc, card bgImage, and variant-content img.
const tagImage = new RegExp(
  String.raw`\b(?:src|image-src|titleImageSrc|bgImage|img)\s*[=:]\s*["'](${remote})["']`,
  "g",
);
const markdownImage = new RegExp(String.raw`!\[[^\]]*\]\(\s*<?(${remote})`, "g");
const referenceImage = /!\[([^\]]*)\]\[([^\]]*)\]/g;
const referenceDefinition = new RegExp(String.raw`^ {0,3}\[([^\]]+)\]:\s*<?(${remote})`, "gm");

// The reference generators rewrite pages inside their destination folders on every run, so
// images there have to be fixed in the source repositories instead.
const generatedRoots = [
  "tools/pydoctor_reference/packages.toml",
  "tools/typedoc_reference/packages.toml",
].flatMap((manifest) =>
  [...readFileSync(manifest, "utf8").matchAll(/^destination_dir\s*=\s*"([^"]+)"/gm)].map(
    (m) => `${m[1]}/`,
  ),
);
const frontmatter = (text) => text.match(/^---\n([\s\S]*?)\n---/)?.[1] ?? "";
const isGenerated = (path, text) =>
  generatedRoots.some((root) => path.startsWith(root)) &&
  /^description\s*=\s*"Generated API reference for /m.test(frontmatter(text));

// Blank out code so examples of image syntax are not treated as images. Keep line breaks
// so reported line numbers stay right.
const blank = (part) => part.replace(/[^\n]/g, " ");
const withoutCode = (text) =>
  text
    .replace(/^(```|~~~)[^\n]*\n[\s\S]*?^\1[^\n]*$/gm, blank)
    .replace(/(`+)[^`\n][\s\S]*?\1/g, blank);

function* files(dir) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) yield* files(path);
    else if (/\.mdoc?$/.test(entry.name)) yield path;
  }
}

// Files in Luxonis GitHub repositories stay linked, so examples follow their source repository.
const allowed = (url) => url.startsWith("https://raw.githubusercontent.com/luxonis/");

const problems = [];
for (const root of roots) {
  for (const path of files(root)) {
    const original = readFileSync(path, "utf8");
    if (isGenerated(path, original)) continue;
    const text = withoutCode(original);
    const report = (index, url) => {
      if (!allowed(url)) problems.push(`${path}:${text.slice(0, index).split("\n").length} ${url}`);
    };
    for (const tag of text.matchAll(/\{%[\s\S]*?%\}/g)) {
      for (const match of tag[0].matchAll(tagImage)) report(tag.index + match.index, match[1]);
    }
    for (const match of text.matchAll(markdownImage)) report(match.index, match[1]);
    const definitions = new Map(
      [...text.matchAll(referenceDefinition)].map((m) => [m[1].trim().toLowerCase(), m[2]]),
    );
    for (const match of text.matchAll(referenceImage)) {
      const url = definitions.get((match[2] || match[1]).trim().toLowerCase());
      if (url) report(match.index, url);
    }
  }
}

if (problems.length > 0) {
  console.error("Images must be stored in assets/static/images, not linked from another site:");
  for (const problem of problems) console.error(`- ${problem}`);
  process.exit(1);
}

console.log("Image source check passed.");
