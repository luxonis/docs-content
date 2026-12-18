#!/usr/bin/env node
import { createHash } from "node:crypto";
import { cp, mkdir, readdir, readFile, rm, stat, writeFile } from "node:fs/promises";
import { existsSync } from "node:fs";
import path from "node:path";
import * as TOML from "@ltd/j-toml";
import { checkSdkReferences } from "./check-sdk-references.mjs";
import { buildLastUpdatedMap } from "./last-updated.mjs";
import { productSlug } from "./product-slug.mjs";

const releaseId = process.env.CONTENT_RELEASE_ID ?? process.env.GITHUB_SHA ?? "local";
const outputDir = process.env.CONTENT_BUNDLE_DIR ?? "dist/content-bundle";
const sharedLibraryCacheDir = process.env.SHARED_LIBRARY_CACHE_DIR ?? "dist/library-cache";
const copiedRoots = ["docs", "partials", "faqs", "flows", "charts", "swaggers", "config", "changelog", "archive", "assets"];
const sourceFileCacheRoot = "source-file-cache";
const libraryCacheRoot = "library-cache";
const aiSearchRoot = "ai-search";
// English -> Chinese nav title map from translate-zh.mjs; if absent, zh nav falls back to English.
const NAV_TITLES_FILE = path.join(process.env.TRANSLATION_CACHE_DIR ?? ".cache/translations", "zh", "nav-titles.json");

// Pages that arrived with the migration and were never edited here would
// otherwise be dated to this repo's initial commit. See
// scripts/generate-legacy-last-updated.mjs.
const LEGACY_LAST_UPDATED_FILE = "scripts/legacy-last-updated.json";

// The worker reads redirects.json from the bundle; without it, it falls back to
// a hard-coded list in docs-runtime and changes to config/redirects.toml never ship.
const REDIRECTS_FILE = "config/redirects.toml";

async function buildRedirects() {
  if (!existsSync(REDIRECTS_FILE)) return [];
  const config = TOML.parse(await readFile(REDIRECTS_FILE, "utf8"), 1.0, "\n");
  const rules = config.manual_redirects ?? [];
  if (!Array.isArray(rules)) throw new Error(`${REDIRECTS_FILE}: manual_redirects must be an array`);
  return rules.map((rule, index) => {
    const { from, to, type } = rule;
    if (typeof from !== "string" || !from.startsWith("/")) throw new Error(`${REDIRECTS_FILE}: entry ${index} has an invalid "from": ${JSON.stringify(from)}`);
    if (typeof to !== "string" || !to) throw new Error(`${REDIRECTS_FILE}: entry ${index} (${from}) has an invalid "to": ${JSON.stringify(to)}`);
    if (type !== "permanent" && type !== "temporary") throw new Error(`${REDIRECTS_FILE}: entry ${index} (${from}) has an invalid "type": ${JSON.stringify(type)}`);
    return { from, to, type, status: type === "permanent" ? 301 : 302 };
  });
}

async function loadLegacyLastUpdated() {
  if (!existsSync(LEGACY_LAST_UPDATED_FILE)) return {};
  try {
    return JSON.parse(await readFile(LEGACY_LAST_UPDATED_FILE, "utf8")).dates ?? {};
  } catch (error) {
    console.warn(`last-updated: could not read ${LEGACY_LAST_UPDATED_FILE} (${error.message})`);
    return {};
  }
}

async function loadNavTitles() {
  if (!existsSync(NAV_TITLES_FILE)) return {};
  try {
    return JSON.parse(await readFile(NAV_TITLES_FILE, "utf8"));
  } catch {
    return {};
  }
}
const PRODUCT_CATALOG_URLS = [
  process.env.PRODUCT_CATALOG_URL ?? "https://docs-assets.luxonis.com/product-catalog.json",
  process.env.PRODUCT_CATALOG_SNAPSHOT_URL ?? "https://docs-assets.luxonis.com/product-catalog-snapshot.json",
];

async function listFiles(root) {
  const files = [];
  async function visit(current) {
    const entries = await readdir(current, { withFileTypes: true });
    for (const entry of entries) {
      const fullPath = path.join(current, entry.name);
      if (entry.isDirectory()) await visit(fullPath);
      else if (entry.isFile()) files.push(fullPath);
    }
  }
  if (existsSync(root)) await visit(root);
  return files.sort();
}

async function hashFile(filePath) {
  const bytes = await readFile(filePath);
  return createHash("sha256").update(bytes).digest("hex");
}

function sha1sum(value) {
  return createHash("sha1").update(value).digest("hex");
}

function parseFrontmatter(source) {
  const match = source.match(/^---\s*\n([\s\S]*?)\n---/);
  if (!match) return {};
  const values = {};
  for (const line of match[1].split("\n")) {
    const item = line.match(/^([A-Za-z0-9_-]+)\s*(?::|=)\s*(.*)$/);
    if (!item) continue;
    let value = item[2].trim().replace(/^[('\"]|[)'\"]$/g, "");
    if (value === "true") value = true;
    else if (value === "false") value = false;
    else if (/^-?\d+(\.\d+)?$/.test(value)) value = Number(value);
    values[item[1]] = value;
  }
  return values;
}

function parseDirConfig(source) {
  const orderMatch = source.match(/children_order\s*=\s*\[([^\]]*)\]/m);
  const nameMatch = source.match(/sidebar_name\s*=\s*["']([^"']+)["']/m);
  const hiddenMatch = source.match(/hidden_children\s*=\s*\[([^\]]*)\]/m);
  const readArray = (match) => match ? [...match[1].matchAll(/["']([^"']+)["']/g)].map((it) => it[1]) : [];
  return { childrenOrder: readArray(orderMatch), hiddenChildren: readArray(hiddenMatch), sidebarName: nameMatch?.[1] };
}

function humanizeSegment(segment) {
  return segment.replace(/[-_]/g, " ");
}

function routeFromFile(file, frontmatter, language = "en") {
  const withoutDocs = file.replace(/^docs\/(en|zh)\//, "").replace(/^docs\//, "");
  let route = withoutDocs.replace(/\.mdoc$/, "").replace(/\/_index$/, "").replace(/\/index$/, "");
  if (route === "_index" || route === "index" || route === "") route = "index";
  const id = route.split("/").filter(Boolean).join(".");
  const basePath = id === "index" ? "/" : `/${route}/`.replace(/\/+/g, "/");
  const urlPath = language === "zh" ? `/zh${basePath === "/" ? "" : basePath}` : basePath;
  return { id, path: urlPath, route };
}

function makeNavNode(localId, id, urlPath, hasPage = false) {
  return {
    localId,
    link: { id, path: urlPath, exact: false, order: 0, text: humanizeSegment(localId) },
    siblings: { previous: null, next: null },
    childrenCount: 0,
    navigation: {},
    hasPage,
    hasExplicitItemForIndex: true,
  };
}

function addRoute(root, file, frontmatter, sourcePath, language = "en") {
  const route = routeFromFile(file, frontmatter, language);
  const segments = route.id.split(".");
  let level = root;
  let currentPath = "";
  for (const [index, segment] of segments.entries()) {
    currentPath = currentPath ? `${currentPath}/${segment}` : segment;
    const id = segments.slice(0, index + 1).join(".");
    const basePath = id === "index" ? "/" : `/${currentPath}/`;
    const nodePath = language === "zh" ? `/zh${basePath === "/" ? "" : basePath}` : basePath;
    level[segment] ??= makeNavNode(segment, id, nodePath, false);
    if (index === segments.length - 1) {
      const node = level[segment];
      node.link = {
        ...node.link,
        id: route.id,
        path: route.path,
        exact: route.id.endsWith("index"),
        order: Number(frontmatter.order ?? 0) || 0,
        text: route.id === "index" ? "Home" : (frontmatter.title || humanizeSegment(segment)),
        customLinkText: frontmatter.custom_link_text,
        frontmatter,
      };
      node.hasPage = true;
      node.hasExplicitItemForIndex = frontmatter.index_style === undefined || frontmatter.index_style === "nested-item";
      node.__sourcePath = sourcePath;
    }
    level = level[segment].navigation;
  }
}

async function applyDirConfig(root, docsDir = "docs", nodes = root, rel = "", navTitles = {}) {
  const dataPath = path.join(docsDir, rel, "_data.toml");
  let config = null;
  if (existsSync(dataPath)) config = parseDirConfig(await readFile(dataPath, "utf8"));
  if (config) {
    for (const [index, childName] of config.childrenOrder.entries()) {
      if (nodes[childName]?.link) nodes[childName].link.order = index;
    }
    for (const childName of config.hiddenChildren) {
      if (nodes[childName]?.link) nodes[childName].link.hidden = true;
    }
  }
  for (const [name, node] of Object.entries(nodes)) {
    const childRel = rel ? `${rel}/${name}` : name;
    const childDataPath = path.join(docsDir, childRel, "_data.toml");
    if (existsSync(childDataPath)) {
      const childConfig = parseDirConfig(await readFile(childDataPath, "utf8"));
      // Localize the sidebar group title from the nav-titles map, falling back to English.
      if (childConfig.sidebarName) node.link.text = navTitles[childConfig.sidebarName] ?? childConfig.sidebarName;
    }
    await applyDirConfig(root, docsDir, node.navigation ?? {}, childRel, navTitles);
  }
}

function updateChildrenCounts(nodes) {
  let total = 0;
  for (const node of Object.values(nodes)) {
    node.childrenCount = updateChildrenCounts(node.navigation ?? {});
    total += 1;
  }
  return total;
}

const DOCS_HOST = process.env.REACT_SITE_URL ?? "https://docs.luxonis.com";

function byNavOrder(left, right) {
  const orderDifference = (left.link.order ?? 0) - (right.link.order ?? 0);
  if (orderDifference !== 0) return orderDifference;
  return (left.link.text ?? left.link.frontmatter?.title ?? left.localId).localeCompare(
    right.link.text ?? right.link.frontmatter?.title ?? right.localId,
  );
}

function navRoute(page) {
  const normalized = page.link.path.replaceAll("\\", "/").replace(/\/+$/, "");
  return normalized === "" ? "/" : `/${normalized.replace(/^\/+/, "")}`;
}

function markdownUrlForRoute(route) {
  const normalized = route.replace(/^\/+/, "");
  return normalized === "" ? `${DOCS_HOST}/index.md` : `${DOCS_HOST}/${encodeURI(`${normalized}.md`)}`;
}

function collectVisibleEntries(children) {
  const entries = [];
  for (const page of Object.values(children).sort(byNavOrder)) {
    if (!page.link.hidden && page.localId !== "404" && page.link.id !== "404") {
      const title = page.link.frontmatter?.title ?? page.link.text;
      const description = page.link.frontmatter?.description;
      const route = navRoute(page);
      if (page.hasPage && title && !page.link.frontmatter?.redirect_to && route !== "/") {
        entries.push({ title, route, description });
      }
      entries.push(...collectVisibleEntries(page.navigation ?? {}));
    }
  }
  return entries;
}

function formatLlmsEntry(entry) {
  const summary = entry.description?.replace(/\s+/g, " ").trim();
  return `- [${entry.title}](${markdownUrlForRoute(entry.route)})${summary ? `: ${summary}` : ""}`;
}

function productCatalogEntries(productCatalog) {
  const products = Array.isArray(productCatalog?.products) ? productCatalog.products : [];
  return products
    .filter((product) => product && typeof product.name === "string")
    .slice()
    .sort((left, right) => left.name.localeCompare(right.name))
    .map((product) => ({
      title: product.name,
      route: `/hardware/products/${productSlug(product.name)}`,
      description: product.description ?? undefined,
    }));
}

function generateLlmsTxt(navigation, productCatalog) {
  const sections = Object.values(navigation).sort(byNavOrder);
  const lines = [
    "# Luxonis Documentation",
    "",
    "Luxonis builds spatial AI and robotic vision hardware, software, and cloud tools. OAK is the Luxonis camera and compute platform for depth perception, computer vision, and on-device AI.",
    "",
    `For building apps with a connected device, start with [oakctl](${markdownUrlForRoute("/software-v3/oak-apps/oakctl")}).`,
    "",
    `If you are an AI coding agent, install the [Luxonis Agent Skills](${markdownUrlForRoute("/software-v3/agent-tools/agent-skills")}) to set up an OAK camera, scope a project, and build a working app: \`npx skills@latest add luxonis/skills\`. The skills work in Claude Code, Cursor, Codex, and other agent harnesses. See [Agent Tools](${markdownUrlForRoute("/software-v3/agent-tools")}) for support.luxonis.com and other agent tooling.`,
    "",
  ];

  for (const section of sections) {
    if (section.link.hidden || section.localId === "404" || section.link.id === "404") continue;
    const sectionTitle = section.link.text ?? section.link.frontmatter?.title ?? section.localId;
    const entries = collectVisibleEntries({ [section.localId]: section });
    if (entries.length === 0) continue;
    lines.push(`## ${sectionTitle}`);
    lines.push(...entries.map(formatLlmsEntry));
    if (section.localId === "hardware") {
      const products = productCatalogEntries(productCatalog);
      if (products.length > 0) {
        lines.push("");
        lines.push("### Hardware Products");
        lines.push(...products.map(formatLlmsEntry));
      }
    }
    lines.push("");
  }

  return `${lines.join("\n").trim()}\n`;
}

async function fetchProductCatalog() {
  for (const url of PRODUCT_CATALOG_URLS) {
    try {
      const response = await fetch(url, { headers: { Accept: "application/json" } });
      if (!response.ok) throw new Error(`${response.status} ${response.statusText}`);
      return await response.json();
    } catch (error) {
      console.warn(`Failed to fetch product catalog from ${url}: ${error}`);
    }
  }
  return { products: [], ccms: {}, peripherals: {}, sensors: {} };
}

function collectSourceUrlsFromMdoc(source) {
  return [...source.matchAll(/\bsrc-url\s*=\s*["']([^"']+)["']/g)]
    .map((match) => match[1])
    .filter((url) => /^https?:\/\//.test(url));
}

async function buildSourceFileCache(inventory) {
  const docsFiles = Object.keys(inventory).filter((it) => it.endsWith(".mdoc"));
  const urls = new Set();
  for (const file of docsFiles) {
    const source = await readFile(file, "utf8");
    for (const url of collectSourceUrlsFromMdoc(source)) urls.add(url);
  }

  const cacheDir = path.join(outputDir, sourceFileCacheRoot);
  await mkdir(cacheDir, { recursive: true });
  const index = {};
  const failures = [];

  for (const url of [...urls].sort()) {
    const cacheFile = `source-file-${sha1sum(url)}`;
    const relativePath = `${sourceFileCacheRoot}/${cacheFile}`;
    try {
      const response = await fetch(url);
      if (!response.ok) throw new Error(`${response.status} ${response.statusText}`);
      const content = await response.text();
      const filePath = path.join(outputDir, relativePath);
      await writeFile(filePath, content);
      index[url] = {
        path: relativePath,
        sha256: createHash("sha256").update(content).digest("hex"),
        bytes: Buffer.byteLength(content),
      };
      inventory[relativePath] = { sha256: index[url].sha256, bytes: index[url].bytes };
    } catch (error) {
      failures.push(`${url}: ${error}`);
    }
  }

  if (failures.length > 0) {
    console.warn(`Failed to populate ${failures.length} source file cache entries:\n${failures.join("\n")}`);
  }

  const indexPath = path.join(outputDir, sourceFileCacheRoot, "index.json");
  await writeFile(indexPath, `${JSON.stringify(index, null, 2)}\n`);
  inventory[`${sourceFileCacheRoot}/index.json`] = { sha256: await hashFile(indexPath), bytes: (await stat(indexPath)).size };
  return index;
}

function parseLibrariesToml(source) {
  const libraries = {};
  let current = null;
  for (const rawLine of source.split("\n")) {
    const line = rawLine.replace(/#.*$/, "").trim();
    if (!line) continue;
    const section = line.match(/^\[([^\]]+)\]$/);
    if (section) {
      current = {};
      libraries[section[1]] = current;
      continue;
    }
    if (!current) continue;
    const match = line.match(/^([A-Za-z0-9_.-]+)\s*=\s*(.+)$/);
    if (!match) continue;
    const [, key, rawValue] = match;
    const value = parseTomlValue(rawValue.trim());
    const parts = key.split(".");
    let target = current;
    for (const part of parts.slice(0, -1)) target = target[part] ??= {};
    target[parts.at(-1)] = value;
  }
  return libraries;
}

function parseTomlValue(value) {
  if (value.startsWith("[") && value.endsWith("]")) {
    return [...value.matchAll(/["']([^"']+)["']/g)].map((match) => match[1]);
  }
  const stringMatch = value.match(/^["'](.*)["']$/);
  if (stringMatch) return stringMatch[1];
  if (value === "true") return true;
  if (value === "false") return false;
  if (/^-?\d+(\.\d+)?$/.test(value)) return Number(value);
  return value;
}

function collectLibraryUsagesFromMdoc(source) {
  return [...source.matchAll(/\{\%\s*library-context\b([^%]*)\%\}/g)].map((match) => {
    const attrs = match[1];
    const library = attrs.match(/\blibrary\s*=\s*["']([^"']+)["']/)?.[1];
    const version = attrs.match(/\bversion\s*=\s*["']([^"']+)["']/)?.[1];
    const daiVersion = attrs.match(/\bdaiVersion\s*=\s*(\d+)/)?.[1];
    return library ? { library, version, daiVersion: daiVersion ? Number(daiVersion) : undefined } : null;
  }).filter(Boolean);
}

async function buildLibraryCache(inventory) {
  if (!existsSync("config/libraries.toml")) return {};
  const libraries = parseLibrariesToml(await readFile("config/libraries.toml", "utf8"));
  const docsFiles = Object.keys(inventory).filter((it) => it.endsWith(".mdoc"));
  const usages = [];
  for (const file of docsFiles) {
    const source = await readFile(file, "utf8");
    usages.push(...collectLibraryUsagesFromMdoc(source).map((usage) => ({ ...usage, file })));
  }

  const cacheDir = path.join(outputDir, libraryCacheRoot);
  await mkdir(path.join(cacheDir, "manifests"), { recursive: true });
  await rm(sharedLibraryCacheDir, { recursive: true, force: true });
  await mkdir(path.join(sharedLibraryCacheDir, "schemas"), { recursive: true });
  const sharedInventory = {};
  const configPath = path.join(cacheDir, "config.json");
  await writeFile(configPath, `${JSON.stringify(libraries, null, 2)}\n`);
  inventory[`${libraryCacheRoot}/config.json`] = { sha256: await hashFile(configPath), bytes: (await stat(configPath)).size };

  const usedLibraries = [...new Set(usages.map((usage) => usage.library))].filter((library) => libraries[library]);
  const manifests = {};
  for (const library of usedLibraries) {
    if (["depthai-viewer-common", "depthai-pipeline-lib"].includes(library)) {
      const release = JSON.parse(await readFile("config/frontend-libraries-release.json", "utf8"));
      const manifest = { language: "javascript", latestVersion: release.versions[0], versions: release.versions };
      manifests[library] = manifest;
      const manifestPath = path.join(cacheDir, "manifests", `${library}.json`);
      await writeFile(manifestPath, `${JSON.stringify(manifest, null, 2)}\n`);
      inventory[`${libraryCacheRoot}/manifests/${library}.json`] = { sha256: await hashFile(manifestPath), bytes: (await stat(manifestPath)).size };
      continue;
    }
    const response = await fetch(`https://docs-assets.luxonis.com/libs/${library}/manifest.json`);
    if (!response.ok) throw new Error(`Failed to fetch manifest for ${library}: ${response.status} ${response.statusText}`);
    const manifest = await response.json();
    manifests[library] = manifest;
    const manifestPath = path.join(cacheDir, "manifests", `${library}.json`);
    await writeFile(manifestPath, `${JSON.stringify(manifest, null, 2)}\n`);
    inventory[`${libraryCacheRoot}/manifests/${library}.json`] = { sha256: await hashFile(manifestPath), bytes: (await stat(manifestPath)).size };
  }

  const schemaVersionsByLibrary = new Map();
  for (const usage of usages) {
    const libraryInfo = libraries[usage.library];
    const manifest = manifests[usage.library];
    if (!libraryInfo || !manifest) continue;
    const versions = schemaVersionsByLibrary.get(usage.library) ?? new Set();
    if (usage.version) versions.add(usage.version);
    if (libraryInfo["default-version"]) versions.add(libraryInfo["default-version"]);
    if (manifest.latestVersion) versions.add(manifest.latestVersion);
    if (usage.library === "depthai" || usage.library === "depthai-core") {
      const v2Version = manifest.versions?.find((version) => version.startsWith(usage.library === "depthai" ? "2" : "v2"));
      if (v2Version) versions.add(v2Version);
    }
    if (usage.library === "depthai" && usage.daiVersion === 2) versions.add("2.30.0.0");
    schemaVersionsByLibrary.set(usage.library, versions);
  }

  for (const [library, versions] of schemaVersionsByLibrary) {
    // Frontend TypeDoc models already live in docs-content at immutable version keys.
    if (["depthai-viewer-common", "depthai-pipeline-lib"].includes(library)) continue;
    for (const version of [...versions].filter(Boolean)) {
      const response = await fetch(`https://docs-assets.luxonis.com/libs/${library}/${version}/schema`);
      if (!response.ok) {
        console.warn(`Failed to cache schema for ${library} ${version}: ${response.status} ${response.statusText}`);
        continue;
      }
      const content = await response.text();
      const schemaDir = path.join(sharedLibraryCacheDir, "schemas", library, encodeURIComponent(version));
      await mkdir(schemaDir, { recursive: true });
      const schemaPath = path.join(schemaDir, "schema");
      await writeFile(schemaPath, content);
      sharedInventory[`schemas/${library}/${encodeURIComponent(version)}/schema`] = {
        sha256: createHash("sha256").update(content).digest("hex"),
        bytes: Buffer.byteLength(content),
      };
    }
  }

  const sharedIndexPath = path.join(sharedLibraryCacheDir, "index.json");
  await writeFile(sharedIndexPath, `${JSON.stringify({ schemaVersion: 1, objects: sharedInventory }, null, 2)}\n`);

  return { libraries: usedLibraries, usages: usages.length, sharedSchemas: Object.keys(sharedInventory).length };
}

/**
 * Chinese pages are machine-regenerated on every production publish, so their
 * own git dates only record translation runs. The date shown for a zh page is
 * the date of the English source it was translated from.
 */
function englishSourceFile(file) {
  return file.replace(/^docs\/zh\//, "docs/");
}

async function buildSiteStructure(inventory, language = "en", navTitles = {}, lastUpdatedByFile = {}) {
  const frontmatterByFile = {};
  const routes = {};
  const navigation = {};
  const docsFiles = Object.keys(inventory).filter((it) => {
    if (!(it.startsWith("docs/") && it.endsWith(".mdoc"))) return false;
    if (language === "zh") return it.startsWith("docs/zh/");
    return !it.startsWith("docs/zh/");
  });
  for (const file of docsFiles) {
    const source = await readFile(file, "utf8");
    const frontmatter = parseFrontmatter(source);
    // An explicit `last_updated:` in the file always wins, so a page can be
    // pinned or backdated by hand when git history tells the wrong story.
    const derivedLastUpdated = lastUpdatedByFile[englishSourceFile(file)];
    if (!frontmatter.last_updated && derivedLastUpdated) {
      frontmatter.last_updated = derivedLastUpdated;
    }
    frontmatterByFile[file] = frontmatter;
    const route = routeFromFile(file, frontmatter, language);
    routes[route.id] = { ...route, file, frontmatter };
    addRoute(navigation, file, frontmatter, file, language);
  }
  await applyDirConfig(navigation, "docs", navigation, "", navTitles);
  updateChildrenCounts(navigation);
  return { navigation, frontmatter: frontmatterByFile, routes };
}

function searchDocumentPath(route) {
  const normalized = route.path.replace(/^\/+|\/+$/g, "");
  return normalized ? `${aiSearchRoot}/en/${normalized}/index.md` : `${aiSearchRoot}/en/index.md`;
}

function stripMdocForSearch(source) {
  return source
    .replace(/^---\s*\n[\s\S]*?\n---\s*/m, "")
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/\{#.*?\}/g, " ")
    .replace(/\{%\s*\/?[A-Za-z0-9_-]+(?:"[^"]*"|'[^']*'|[^"'%])*?%\}/g, " ")
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/\*\*([^*]+)\*\*/g, "$1")
    .replace(/\*([^*]+)\*/g, "$1")
    .replace(/^\s{0,3}#{1,6}\s*/gm, "")
    .replace(/<[^>]+>/g, " ")
    .replace(/https?:\/\/\S+/g, " ")
    .replace(/[ \t]{2,}/g, " ")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

async function buildAiSearchDocuments(inventory, routes, productCatalog) {
  const metadata = {};
  const root = path.join(outputDir, aiSearchRoot, "en");
  await mkdir(root, { recursive: true });

  for (const route of Object.values(routes).sort((left, right) => left.path.localeCompare(right.path))) {
    if (!route.file || route.file.startsWith("docs/zh/") || route.frontmatter?.redirect_to || route.id === "404") continue;
    if (route.path === "/_demo/" || route.path.startsWith("/_demo/")) continue;
    // Dynamic route templates ([$product], [$sensor])
    if (route.file.includes("[$")) continue;

    const source = await readFile(route.file, "utf8");
    const title = route.frontmatter?.title ?? route.id;
    const description = route.frontmatter?.description;
    const keywords = parseFrontmatterList(route.frontmatter?.search_keywords);
    const content = stripMdocForSearch(source);
    const searchPath = searchDocumentPath(route);
    const absolutePath = path.join(outputDir, searchPath);
    await writeSearchDocument(absolutePath, title, description, content, keywords);

    metadata[searchPath] = {
      route: route.path,
      title,
      lang: "en",
      section: route.path.split("/").filter(Boolean)[0] ?? "home",
      kind: "docs",
      source: route.file,
      ...(keywords.length > 0 ? { keywords: keywords.join(", ") } : {}),
    };
    // Search documents are uploaded to the dedicated AI Search R2 bucket, not the content bundle bucket.
  }

  for (const product of productSearchEntries(productCatalog)) {
    const searchPath = `${aiSearchRoot}/en/hardware/products/${encodeURIComponent(product.name)}/index.md`;
    const absolutePath = path.join(outputDir, searchPath);
    await writeSearchDocument(absolutePath, product.name, product.description, product.content);
    metadata[searchPath] = {
      route: `/hardware/products/${product.name}`,
      title: product.name,
      lang: "en",
      section: "hardware",
      kind: "product",
      source: "product-catalog.json",
    };
  }

  const metadataPath = path.join(outputDir, aiSearchRoot, "metadata.json");
  await writeFile(metadataPath, `${JSON.stringify(metadata, null, 2)}\n`);
  return metadata;
}

function parseFrontmatterList(value) {
  if (Array.isArray(value)) return value.map(String);
  if (typeof value !== "string") return [];
  const quoted = [...value.matchAll(/["']([^"']+)["']/g)].map((it) => it[1]);
  if (quoted.length > 0) return quoted;
  const bare = value.replace(/^\[|\]$/g, "").trim();
  return bare ? bare.split(",").map((it) => it.trim()).filter(Boolean) : [];
}

async function writeSearchDocument(absolutePath, title, description, content, keywords = []) {
  await mkdir(path.dirname(absolutePath), { recursive: true });
  await writeFile(
    absolutePath,
    [
      `# ${title}`,
      description ? `\n${description}` : "",
      keywords.length > 0 ? `\nAlso known as: ${keywords.join(", ")}` : "",
      content ? `\n${content}` : "",
    ].filter(Boolean).join("\n"),
  );
}

function productSearchEntries(productCatalog) {
  return (Array.isArray(productCatalog?.products) ? productCatalog.products : [])
    .filter((product) => product && typeof product.name === "string")
    .map((product) => {
      const fields = [
        product.name,
        product.description,
        product.rvc ? `RVC: ${product.rvc}` : undefined,
        product.status ? `Status: ${product.status}` : undefined,
        product.type ? `Type: ${product.type}` : undefined,
        product.series ? `Series: ${product.series}` : undefined,
        product.features ? `Features: ${JSON.stringify(product.features)}` : undefined,
        product.specs ? `Specs: ${JSON.stringify(product.specs)}` : undefined,
      ];
      return {
        name: product.name,
        description: product.description,
        content: fields.filter(Boolean).join("\n"),
      };
    });
}

await rm(outputDir, { recursive: true, force: true });
await mkdir(outputDir, { recursive: true });

for (const root of copiedRoots) {
  if (existsSync(root)) await cp(root, path.join(outputDir, root), { recursive: true });
}

const inventory = {};
for (const root of copiedRoots) {
  if (!existsSync(root)) continue;
  for (const file of await listFiles(root)) {
    const normalized = file.split(path.sep).join("/");
    inventory[normalized] = { sha256: await hashFile(file), bytes: (await stat(file)).size };
  }
}

const sourceFileCache = await buildSourceFileCache(inventory);
const libraryCache = await buildLibraryCache(inventory);
const sdkReferences = await checkSdkReferences(
  Object.keys(inventory).filter(
    (file) => file.endsWith(".mdoc") && !file.startsWith("docs/zh/") && !file.startsWith("partials/zh/"),
  ),
  { cacheDir: path.join(outputDir, libraryCacheRoot), schemaDir: path.join(sharedLibraryCacheDir, "schemas") },
);
if (sdkReferences.errors.length > 0) {
  console.error(`${sdkReferences.errors.length} sdk-reference tag(s) would fail to render (the page returns HTTP 500):`);
  for (const error of sdkReferences.errors) console.error(`- ${error}`);
  process.exit(1);
}
const productCatalog = await fetchProductCatalog();
const navTitlesZh = await loadNavTitles();
const lastUpdatedByFile = await buildLastUpdatedMap(["docs"], { fallbackDates: await loadLegacyLastUpdated() });
const siteStructure = await buildSiteStructure(inventory, "en", {}, lastUpdatedByFile);
const zhSiteStructure = await buildSiteStructure(inventory, "zh", navTitlesZh, lastUpdatedByFile);
const aiSearchMetadata = await buildAiSearchDocuments(inventory, siteStructure.routes, productCatalog);
await writeFile(path.join(outputDir, "navigation.json"), `${JSON.stringify(siteStructure.navigation, null, 2)}\n`);
await writeFile(path.join(outputDir, "frontmatter.json"), `${JSON.stringify(siteStructure.frontmatter, null, 2)}\n`);
await writeFile(path.join(outputDir, "routing.json"), `${JSON.stringify(siteStructure.routes, null, 2)}\n`);
await writeFile(path.join(outputDir, "navigation.zh.json"), `${JSON.stringify(zhSiteStructure.navigation, null, 2)}\n`);
await writeFile(path.join(outputDir, "frontmatter.zh.json"), `${JSON.stringify(zhSiteStructure.frontmatter, null, 2)}\n`);
await writeFile(path.join(outputDir, "routing.zh.json"), `${JSON.stringify(zhSiteStructure.routes, null, 2)}\n`);
await writeFile(path.join(outputDir, "product-catalog.json"), `${JSON.stringify(productCatalog, null, 2)}\n`);
await writeFile(path.join(outputDir, "llms.txt"), generateLlmsTxt(siteStructure.navigation, productCatalog));
const redirects = await buildRedirects();
await writeFile(path.join(outputDir, "redirects.json"), `${JSON.stringify({ redirects }, null, 2)}\n`);

for (const generated of ["navigation.json", "frontmatter.json", "routing.json", "navigation.zh.json", "frontmatter.zh.json", "routing.zh.json", "product-catalog.json", "llms.txt", "redirects.json"]) {
  const file = path.join(outputDir, generated);
  inventory[generated] = { sha256: await hashFile(file), bytes: (await stat(file)).size };
}

const manifest = {
  schemaVersion: 1,
  bundleType: process.env.CONTENT_BUNDLE_TYPE ?? "preview",
  releaseId,
  sourceRef: process.env.GITHUB_REF ?? "local",
  createdAt: new Date().toISOString(),
  runtimeContract: 1,
  languages: { source: "en", localized: ["zh"] },
  roots: copiedRoots.filter((root) => existsSync(root)),
  generated: { navigation: "navigation.json", frontmatter: "frontmatter.json", routing: "routing.json", navigationZh: "navigation.zh.json", frontmatterZh: "frontmatter.zh.json", routingZh: "routing.zh.json", productCatalog: "product-catalog.json", llms: "llms.txt", redirects: "redirects.json", sourceFileCache: `${sourceFileCacheRoot}/index.json`, libraryCache: `${libraryCacheRoot}/config.json` },
  inventory,
};

await writeFile(path.join(outputDir, "manifest.json"), `${JSON.stringify(manifest, null, 2)}\n`);
console.log(`Built content bundle at ${outputDir}`);
console.log(`Files: ${Object.keys(inventory).length}`);
console.log(`Wrote ${redirects.length} redirects to redirects.json`);
console.log(`Generated navigation/routes/frontmatter for ${Object.keys(siteStructure.routes).length} en pages and ${Object.keys(zhSiteStructure.routes).length} zh pages`);
console.log(`Cached ${Object.keys(sourceFileCache).length} source files`);
console.log(`Cached library data for ${libraryCache.libraries?.length ?? 0} libraries used by ${libraryCache.usages ?? 0} library-context tags`);
console.log(`Wrote ${libraryCache.sharedSchemas ?? 0} shared library schemas to ${sharedLibraryCacheDir} (uploaded separately, not in the content bundle)`);
console.log(`Checked ${sdkReferences.checked} sdk-reference renders against cached library schemas`);
console.log(`Generated ${Object.keys(aiSearchMetadata).length} AI Search documents`);
