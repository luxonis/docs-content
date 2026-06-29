#!/usr/bin/env node
// Checks external (http/https) links found in content for dead targets.
//
// Ported from docs PR #764 (fix/validate-external-links). Instead of walking
// rendered Markdoc output, this scans the `.mdoc` source directly for external
// URLs, which is more robust for a content-only repo and needs no runtime.
//
// HTTP semantics intentionally match the original checker:
//   - try HEAD first, fall back to a ranged GET (some hosts reject HEAD),
//   - only a *confirmed* dead status (404/410) is a failure,
//   - timeouts, connection aborts, and anti-bot blocking (403/429/5xx) are too
//     noisy to fail a build on, so they pass.
//
// Usage:
//   node scripts/check-external-links.mjs                 # scan default content dirs
//   node scripts/check-external-links.mjs docs/foo.mdoc … # scan specific files/dirs
//
// Exits 1 if any dead link is found, 0 otherwise.

import { readdir, readFile, stat } from "node:fs/promises";
import path from "node:path";

const EXTERNAL_LINK_CHECK_TIMEOUT_MS = 6_000;
const EXTERNAL_LINK_CHECK_CONCURRENCY = 24;
const USER_AGENT = "LuxonisDocsLinkCheck/1.0 (+https://docs.luxonis.com)";

// Directories scanned when no explicit paths are passed on the command line.
const DEFAULT_CONTENT_DIRS = ["docs", "partials", "faqs", "changelog"];

// Only these file types are scanned for links.
const CONTENT_EXTENSIONS = new Set([".mdoc", ".md"]);

// Hostnames that are placeholders or local-only and can never be checked.
const SKIP_HOSTNAMES = new Set([
  "localhost",
  "127.0.0.1",
  "0.0.0.0",
  "::1",
  "example.com",
  "www.example.com",
  "example.org",
  "your-domain.com",
]);

// Exact URLs to skip (known false positives that 404 to automated probes but
// are valid in a browser). Add sparingly and with a comment explaining why.
const SKIP_URLS = new Set([]);

// Matches http(s) URLs, stopping at whitespace and common markdown/markup
// delimiters so we don't swallow the closing `)` of a markdown link or the `>`
// of an autolink. Braces are intentionally NOT delimiters, so template URLs
// like `https://host/{id}` are captured whole and rejected by isCheckable.
const URL_REGEX = /\bhttps?:\/\/[^\s<>()[\]"'`|\\]+/g;

// RFC 2606 reserved example domains are always placeholders.
const EXAMPLE_DOMAIN = /(^|\.)example\.(com|org|net)$/;

const isDeadStatus = (status) => status === 404 || status === 410;

const trimTrailing = (url) => {
  // Strip trailing sentence punctuation that commonly abuts an inline URL.
  return url.replace(/[.,;:!?]+$/, "");
};

const isCheckable = (raw) => {
  if (SKIP_URLS.has(raw)) return false;
  // Reject anything carrying a template placeholder (e.g. {id}, $VERSION, <ip>).
  if (/[<>{}$]/.test(raw)) return false;
  let url;
  try {
    url = new URL(raw);
  } catch {
    return false;
  }
  if (url.protocol !== "http:" && url.protocol !== "https:") return false;
  if (SKIP_HOSTNAMES.has(url.hostname)) return false;
  if (EXAMPLE_DOMAIN.test(url.hostname)) return false;
  // A real external host has a dot (skip bare/internal hostnames).
  if (!url.hostname.includes(".")) return false;
  return true;
};

async function listContentFiles(root) {
  const files = [];
  const visit = async (current) => {
    const entries = await readdir(current, { withFileTypes: true });
    for (const entry of entries) {
      const full = path.join(current, entry.name);
      if (entry.isDirectory()) {
        await visit(full);
      } else if (entry.isFile() && CONTENT_EXTENSIONS.has(path.extname(entry.name))) {
        files.push(full);
      }
    }
  };
  await visit(root);
  return files;
}

// Resolve CLI args (files or dirs) — or the defaults — into a flat file list.
async function resolveFiles(args) {
  const targets = args.length > 0 ? args : DEFAULT_CONTENT_DIRS;
  const files = new Set();
  for (const target of targets) {
    let info;
    try {
      info = await stat(target);
    } catch {
      // A path passed in (e.g. a deleted file from a diff) may not exist; skip.
      continue;
    }
    if (info.isDirectory()) {
      for (const file of await listContentFiles(target)) files.add(file);
    } else if (info.isFile() && CONTENT_EXTENSIONS.has(path.extname(target))) {
      files.add(target);
    }
  }
  return [...files];
}

// Remove fenced code blocks and inline code spans so URLs used as config
// values or shell examples (not navigable links) aren't checked. This mirrors
// the original checker, which only validated rendered link hrefs.
const stripCode = (source) => {
  return source.replace(/```[\s\S]*?```/g, "").replace(/`[^`\n]*`/g, "");
};

// url -> Set(files it appears in)
async function collectLinks(files) {
  const links = new Map();
  for (const file of files) {
    const source = stripCode(await readFile(file, "utf8"));
    const matches = source.match(URL_REGEX);
    if (!matches) continue;
    for (const match of matches) {
      const url = trimTrailing(match);
      if (!isCheckable(url)) continue;
      if (!links.has(url)) links.set(url, new Set());
      links.get(url).add(file);
    }
  }
  return links;
}

const normalizeExternalUrl = (href) => {
  try {
    const url = new URL(href);
    url.hash = "";
    return url.toString();
  } catch {
    return href;
  }
};

async function fetchWithTimeout(url, init) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), EXTERNAL_LINK_CHECK_TIMEOUT_MS);
  try {
    const headers = new Headers(init.headers);
    if (!headers.has("User-Agent")) headers.set("User-Agent", USER_AGENT);
    return await fetch(url, { ...init, signal: controller.signal, headers });
  } finally {
    clearTimeout(timeout);
  }
}

async function tryFetchWithTimeout(url, init) {
  try {
    return await fetchWithTimeout(url, init);
  } catch {
    return null;
  }
}

// Returns a dead-status number, or null if the link is considered fine.
async function checkExternalLink(requestUrl) {
  const head = await tryFetchWithTimeout(requestUrl, { method: "HEAD", redirect: "follow" });
  if (head?.ok) return null;

  const get = await tryFetchWithTimeout(requestUrl, {
    method: "GET",
    redirect: "follow",
    headers: { Range: "bytes=0-0" },
  });
  if (get?.ok) return null;

  if (isDeadStatus(get?.status ?? 0)) return get.status;
  if (isDeadStatus(head?.status ?? 0)) return head.status;

  // Timeouts, connection aborts, and anti-bot blocking are too noisy for hard
  // failures. We only fail the check on confirmed dead statuses.
  return null;
}

// Probe every unique URL with a bounded worker pool and a per-run cache.
async function checkAll(urls) {
  const cache = new Map();
  const dead = [];
  const workerCount = Math.min(EXTERNAL_LINK_CHECK_CONCURRENCY, urls.length);
  let nextIndex = 0;

  const worker = async () => {
    while (nextIndex < urls.length) {
      const url = urls[nextIndex++];
      const requestUrl = normalizeExternalUrl(url);
      let pending = cache.get(requestUrl);
      if (!pending) {
        pending = checkExternalLink(requestUrl);
        cache.set(requestUrl, pending);
      }
      const status = await pending;
      if (status !== null) dead.push({ url, status });
    }
  };

  await Promise.all(Array.from({ length: workerCount }, worker));
  return dead;
}

async function main() {
  const args = process.argv.slice(2);
  const files = await resolveFiles(args);
  if (files.length === 0) {
    console.log("No content files to check.");
    return;
  }

  const links = await collectLinks(files);
  const urls = [...links.keys()];
  console.log(`🔗 Checking ${urls.length} unique external link(s) across ${files.length} file(s)...`);

  if (urls.length === 0) {
    console.log("No external links found.");
    return;
  }

  const dead = await checkAll(urls);

  if (dead.length === 0) {
    console.log("✅ All external links are reachable.");
    return;
  }

  console.error(`\n💥 Found ${dead.length} dead external link(s):\n`);
  for (const { url, status } of dead.sort((a, b) => a.url.localeCompare(b.url))) {
    console.error(`  ✗ [HTTP ${status}] ${url}`);
    for (const file of [...links.get(url)].sort()) {
      console.error(`      ${file}`);
    }
  }
  console.error("");
  process.exit(1);
}

main().catch((error) => {
  console.error("check-external-links failed unexpectedly:", error);
  process.exit(1);
});
