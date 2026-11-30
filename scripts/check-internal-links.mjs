#!/usr/bin/env node
// Checks internal links in docs/ and partials/ against the built bundle, so a
// link that 404s, redirects or silently renders as plain text fails `npm run check`.
//
// Resolution mirrors docs-runtime:
// - `article://<id>` matches a navigation item by id or sidebar text, ignoring
//   case (matchRoute in src/util/url.ts). A miss renders link-styled text that
//   goes nowhere.
// - `product://` / `hw-catalog://` / `sensor://<name>` must name a catalog entry.
// - `/hardware/products/<slug>` must be a product slug (productSlug in
//   src/util/url.ts); any other spelling 301s or shows "Product not found".
// - Other `/...` paths must be a page in the navigation and not a redirect source.
//
// Usage: npm run build && node scripts/check-internal-links.mjs
// Exits 1 if any link is broken, 0 otherwise.
import { readFile, readdir } from "node:fs/promises";
import path from "node:path";

const BUNDLE_DIR = "dist/content-bundle";
const CONTENT_DIRS = ["docs", "partials"];

// Must match productSlug() in docs-runtime src/util/url.ts.
const productSlug = (name) =>
  name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");

const ARTICLE_LINK = /article:\/\/([^\s"')\]}#]+)/g;
const CATALOG_LINK = /(product|hw-catalog|sensor):\/\/([^"#]+?)(?=["#]|\)(?:\s|$|[.,;:!?]))/g;
const PATH_LINK = /(?:\]\(|href=")(\/[^\s"')#?]*)/g;
const FENCE = /^\s*(```|~~~)/;

async function readJson(file) {
  try {
    return JSON.parse(await readFile(path.join(BUNDLE_DIR, file), "utf8"));
  } catch (error) {
    throw new Error(`Cannot read ${BUNDLE_DIR}/${file}; run \`npm run build\` first. (${error.message})`);
  }
}

async function* mdocFiles(dir) {
  for (const entry of await readdir(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) yield* mdocFiles(full);
    else if (entry.name.endsWith(".mdoc")) yield full;
  }
}

function indexNavigation(navigation) {
  const articles = new Map(); // lowercased id or text -> node
  const pages = new Map(); // normalized path -> node
  const visit = (node) => {
    const link = node?.link;
    if (link?.id) {
      articles.set(String(link.id).toLowerCase(), node);
      if (link.text && !articles.has(String(link.text).toLowerCase())) {
        articles.set(String(link.text).toLowerCase(), node);
      }
      if (link.path) pages.set(normalizePath(link.path), node);
    }
    for (const child of Object.values(node?.navigation ?? {})) visit(child);
  };
  for (const root of Object.values(navigation)) visit(root);
  return { articles, pages };
}

function normalizePath(value) {
  const clean = value.replace(/\.md$/, "").replace(/\/+$/, "");
  return clean === "" ? "/" : clean;
}

function checkArticle(id, { articles, redirects }) {
  const node = articles.get(id.toLowerCase());
  if (!node) return "no page with this article id; the link goes nowhere";
  const redirect = redirects.get(normalizePath(node.link.path ?? ""));
  if (redirect) return `redirects to ${redirect}; link the destination instead`;
  if (!node.hasPage && node.childrenCount === 1) {
    return `points at a folder with a single page; link ${Object.values(node.navigation)[0]?.link?.id} instead`;
  }
  return null;
}

function checkPath(rawPath, context) {
  const { pages, productSlugs, sensors, redirects } = context;
  let decoded = rawPath;
  try {
    decoded = decodeURIComponent(rawPath);
  } catch {}
  const target = normalizePath(decoded.replace(/^\/zh(?=\/|$)/, "") || "/");

  const product = target.match(/^\/hardware\/products\/([^/]+)$/);
  if (product) {
    if (productSlugs.has(product[1])) return null;
    const slug = productSlug(product[1]);
    return productSlugs.has(slug)
      ? `use the product slug /hardware/products/${slug}`
      : "no product with this slug";
  }
  const sensor = target.match(/^\/hardware\/sensors\/([^/]+)$/);
  if (sensor) return sensors.has(sensor[1].toLowerCase()) ? null : "no sensor with this name";

  const redirect = redirects.get(target);
  if (redirect) return `redirects to ${redirect}; link the destination instead`;
  if (pages.has(target)) return null;
  return "no page at this path";
}

const [navigation, catalog, redirectConfig] = await Promise.all([
  readJson("navigation.json"),
  readJson("product-catalog.json"),
  readJson("redirects.json"),
]);
const { articles, pages } = indexNavigation(navigation);
const context = {
  articles,
  pages,
  productSlugs: new Set((catalog.products ?? []).map((product) => productSlug(product.name))),
  sensors: new Set(Object.values(catalog.sensors ?? {}).map((sensor) => String(sensor.name).toLowerCase())),
  redirects: new Map(
    (Array.isArray(redirectConfig) ? redirectConfig : redirectConfig.redirects ?? [])
      .filter((rule) => rule.from && !rule.from.includes("*"))
      .map((rule) => [normalizePath(rule.from), rule.to]),
  ),
};

const problems = [];
let checked = 0;
for (const dir of CONTENT_DIRS) {
  for await (const file of mdocFiles(dir)) {
    const lines = (await readFile(file, "utf8")).split(/\r?\n/);
    let inFence = false;
    let inComment = false;
    lines.forEach((rawLine, index) => {
      if (FENCE.test(rawLine)) inFence = !inFence;
      if (inFence) return;
      // Drop HTML comments, which may span lines.
      let line = "";
      let rest = rawLine;
      while (rest) {
        if (inComment) {
          const end = rest.indexOf("-->");
          if (end === -1) break;
          inComment = false;
          rest = rest.slice(end + 3);
        } else {
          const start = rest.indexOf("<!--");
          if (start === -1) {
            line += rest;
            break;
          }
          line += rest.slice(0, start);
          inComment = true;
          rest = rest.slice(start + 4);
        }
      }
      const where = `${file.replaceAll("\\", "/")}:${index + 1}`;
      for (const [, scheme, name] of line.matchAll(CATALOG_LINK)) {
        checked += 1;
        const known =
          scheme === "sensor"
            ? context.sensors.has(name.toLowerCase())
            : context.productSlugs.has(productSlug(name));
        if (!known) problems.push(`${where}  ${scheme}://${name}  no ${scheme === "sensor" ? "sensor" : "product"} with this name`);
      }
      for (const [, id] of line.matchAll(ARTICLE_LINK)) {
        checked += 1;
        const problem = checkArticle(id.replace(/\.+$/, ""), context);
        if (problem) problems.push(`${where}  article://${id}  ${problem}`);
      }
      for (const [, linkPath] of line.matchAll(PATH_LINK)) {
        if (/^\/(static|assets)\//.test(linkPath) || /\.[a-z0-9]{2,4}$/i.test(linkPath.replace(/\.md$/, ""))) continue;
        checked += 1;
        const problem = checkPath(linkPath, context);
        if (problem) problems.push(`${where}  ${linkPath}  ${problem}`);
      }
    });
  }
}

if (problems.length > 0) {
  console.error(`Found ${problems.length} broken internal link(s):`);
  for (const problem of problems) console.error(`- ${problem}`);
  process.exit(1);
}
console.log(`Internal link check passed (${checked} links).`);
