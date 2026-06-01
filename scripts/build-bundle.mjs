#!/usr/bin/env node
import { createHash } from "node:crypto";
import { cp, mkdir, readdir, readFile, rm, stat, writeFile } from "node:fs/promises";
import { existsSync } from "node:fs";
import path from "node:path";

const releaseId = process.env.CONTENT_RELEASE_ID ?? process.env.GITHUB_SHA ?? "local";
const outputDir = process.env.CONTENT_BUNDLE_DIR ?? "dist/content-bundle";
const copiedRoots = ["docs", "partials", "faqs", "flows", "charts", "swaggers", "config", "changelog", "archive", "assets"];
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

function routeFromFile(file, frontmatter) {
  const withoutDocs = file.replace(/^docs\/(en|zh)\//, "").replace(/^docs\//, "");
  let route = withoutDocs.replace(/\.mdoc$/, "").replace(/\/_index$/, "").replace(/\/index$/, "");
  if (route === "_index" || route === "index" || route === "") route = "index";
  const id = route.split("/").filter(Boolean).join(".");
  const urlPath = id === "index" ? "/" : `/${route}/`.replace(/\/+/g, "/");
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

function addRoute(root, file, frontmatter, sourcePath) {
  const route = routeFromFile(file, frontmatter);
  const segments = route.id.split(".");
  let level = root;
  let currentPath = "";
  for (const [index, segment] of segments.entries()) {
    currentPath = currentPath ? `${currentPath}/${segment}` : segment;
    const id = segments.slice(0, index + 1).join(".");
    level[segment] ??= makeNavNode(segment, id, id === "index" ? "/" : `/${currentPath}/`, false);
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

async function applyDirConfig(root, docsDir = "docs", nodes = root, rel = "") {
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
      if (childConfig.sidebarName) node.link.text = childConfig.sidebarName;
    }
    await applyDirConfig(root, docsDir, node.navigation ?? {}, childRel);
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
      route: `/hardware/products/${product.name}`,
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

async function buildSiteStructure(inventory) {
  const frontmatterByFile = {};
  const routes = {};
  const navigation = {};
  const docsFiles = Object.keys(inventory).filter((it) => it.startsWith("docs/") && it.endsWith(".mdoc") && !it.startsWith("docs/zh/"));
  for (const file of docsFiles) {
    const source = await readFile(file, "utf8");
    const frontmatter = parseFrontmatter(source);
    frontmatterByFile[file] = frontmatter;
    const route = routeFromFile(file, frontmatter);
    routes[route.id] = { ...route, file, frontmatter };
    addRoute(navigation, file, frontmatter, file);
  }
  await applyDirConfig(navigation);
  updateChildrenCounts(navigation);
  return { navigation, frontmatter: frontmatterByFile, routes };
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

const productCatalog = await fetchProductCatalog();
const siteStructure = await buildSiteStructure(inventory);
await writeFile(path.join(outputDir, "navigation.json"), `${JSON.stringify(siteStructure.navigation, null, 2)}\n`);
await writeFile(path.join(outputDir, "frontmatter.json"), `${JSON.stringify(siteStructure.frontmatter, null, 2)}\n`);
await writeFile(path.join(outputDir, "routing.json"), `${JSON.stringify(siteStructure.routes, null, 2)}\n`);
await writeFile(path.join(outputDir, "product-catalog.json"), `${JSON.stringify(productCatalog, null, 2)}\n`);
await writeFile(path.join(outputDir, "llms.txt"), generateLlmsTxt(siteStructure.navigation, productCatalog));

for (const generated of ["navigation.json", "frontmatter.json", "routing.json", "product-catalog.json", "llms.txt"]) {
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
  generated: { navigation: "navigation.json", frontmatter: "frontmatter.json", routing: "routing.json", productCatalog: "product-catalog.json", llms: "llms.txt" },
  inventory,
};

await writeFile(path.join(outputDir, "manifest.json"), `${JSON.stringify(manifest, null, 2)}\n`);
console.log(`Built content bundle at ${outputDir}`);
console.log(`Files: ${Object.keys(inventory).length}`);
console.log(`Generated navigation/routes/frontmatter for ${Object.keys(siteStructure.routes).length} pages`);
