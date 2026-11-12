// Fails the bundle build when an `{% sdk-reference %}` would not resolve at
// render time. The docs runtime throws on an unresolved reference, which turns
// the whole page into an HTTP 500, so the check must happen here instead.
//
// Version selection and `start-with` lookup mirror docs-runtime:
//   src/schema/tags/sdk-reference.ts  (tagLibraryContext / tagSdkReference)
//   src/reference/cpp.ts, src/reference/python.ts  (findInSchema / filterBy)
// Pages are checked as rendered without a version in the URL, i.e. the version
// a reader gets by default.
import { existsSync } from "node:fs";
import { readFile } from "node:fs/promises";
import path from "node:path";

const TAG_PATTERN =
  /\{%\s*(\/?)\s*(library-context|sdk-reference|partial)\b((?:"[^"]*"|'[^']*'|[^"'%])*)%\}/g;

function stringAttr(attrs, name) {
  return attrs
    .match(new RegExp(`(?:^|\\s)${name}\\s*=\\s*(?:"([^"]*)"|'([^']*)')`))
    ?.slice(1)
    .find((it) => it !== undefined);
}

function numberAttr(attrs, name) {
  const value = attrs.match(new RegExp(`(?:^|\\s)${name}\\s*=\\s*(\\d+)`))?.[1];
  return value === undefined ? undefined : Number(value);
}

function lineAt(source, index) {
  return source.slice(0, index).split("\n").length;
}

// Collects sdk-reference tags with the library-context that encloses them, plus
// the partials a file includes.
function scanFile(source) {
  const references = [];
  const partials = [];
  const stack = [];
  for (const match of source.matchAll(TAG_PATTERN)) {
    const [, closing, tag, attrs] = match;
    const line = lineAt(source, match.index);
    if (tag === "partial") {
      const file = stringAttr(attrs, "file");
      if (file) partials.push(file);
    } else if (tag === "library-context") {
      if (closing) stack.pop();
      else if (!/\/\s*$/.test(attrs)) {
        stack.push({
          library: stringAttr(attrs, "library"),
          version: stringAttr(attrs, "version"),
          daiVersion: numberAttr(attrs, "daiVersion"),
        });
      }
    } else if (!closing) {
      references.push({
        line,
        context: stack.at(-1) ?? null,
        startWith: stringAttr(attrs, "start-with"),
      });
    }
  }
  return { references, partials };
}

function partialPath(file) {
  return `partials/${file.replace(/\.mdoc$/, "")}.mdoc`;
}

// Maps every scanned file to the docs pages that render it (directly or via
// nested partials). A partial nobody includes is never rendered.
function pagesRenderingFile(scans) {
  const includers = new Map();
  for (const [file, scan] of scans) {
    for (const partial of scan.partials) {
      const target = partialPath(partial);
      if (!includers.has(target)) includers.set(target, new Set());
      includers.get(target).add(file);
    }
  }
  const resolve = (file, seen = new Set()) => {
    if (file.startsWith("docs/")) return [file];
    if (seen.has(file)) return [];
    seen.add(file);
    return [...(includers.get(file) ?? [])].flatMap((includer) => resolve(includer, seen));
  };
  return resolve;
}

// docs-runtime tagLibraryContext: the version shown on the page.
function pageVersion(libraryName, libraryInfo, manifest, context) {
  if (libraryName === "depthai" && (context.daiVersion === 2 || context.daiVersion === 3)) {
    return context.daiVersion === 2 ? "2.30.0.0" : manifest.latestVersion;
  }
  return context.version ?? libraryInfo["default-version"] ?? manifest.latestVersion;
}

// docs-runtime tagLibraryContext: the version whose schema is loaded.
function schemaVersion(libraryName, version, manifest, page) {
  if (libraryName !== "depthai" && libraryName !== "depthai-core") return version;
  if (page.includes("software-v3")) return manifest.latestVersion;
  const v2Prefix = libraryName === "depthai" ? "2" : "v2";
  return manifest.versions.find((it) => it.startsWith(v2Prefix));
}

function schemaType(libraryInfo) {
  if (libraryInfo.source === "pypi") return "python";
  if (libraryInfo.source === "typedoc-r2") return "javascript";
  return libraryInfo.language;
}

// docs-runtime src/reference/cpp.ts
function normalizeCppName(name) {
  return name.replace(/^::/, "").replace(/\s+/g, " ").trim();
}

function cppEntryContains(name, node, scope = []) {
  const normalizedName = normalizeCppName(name);
  const qualifiedName = normalizeCppName([...scope, node.name].filter(Boolean).join("::"));
  if (
    normalizeCppName(node.name) === normalizedName ||
    ("id" in node && normalizeCppName(node.id) === normalizedName) ||
    qualifiedName === normalizedName
  ) {
    return true;
  }
  const isScope = node.kind === "class" || node.kind === "struct" || node.kind === "namespace";
  const children = isScope
    ? [...node.variables, ...node.functions, ...node.classes, ...node.enums]
    : [];
  if (node.kind === "namespace") children.push(...node.typedefs, ...node.namespaces);
  else if (isScope) children.push(...(node.typedefs ?? []));
  const childScope = isScope ? [...scope, node.name] : scope;
  return children.some((child) => cppEntryContains(name, child, childScope));
}

// docs-runtime src/reference/python.ts: findInSchema returns null exactly when
// no node in the tree has this name. filterBy (`only`) never returns null on a
// non-empty schema.
function pythonContains(schema, name) {
  const nodes = Array.isArray(schema) ? schema : [schema];
  return nodes.some((node) => node.name === name || pythonContains(node.children ?? [], name));
}

function resolves(type, schema, { startWith }) {
  if (type === "cpp") {
    return (
      !startWith || schema.namespaces.some((namespace) => cppEntryContains(startWith, namespace))
    );
  }
  if (type === "python") {
    return startWith
      ? pythonContains(schema, startWith)
      : !(Array.isArray(schema) && schema.length === 0);
  }
  // TypeDoc references render through renderTypeDoc, which does not throw.
  return true;
}

export async function checkSdkReferences(files, { cacheDir, schemaDir }) {
  const configPath = path.join(cacheDir, "config.json");
  if (!existsSync(configPath)) return { checked: 0, errors: [] };
  const libraries = JSON.parse(await readFile(configPath, "utf8"));

  const scans = new Map();
  for (const file of files) scans.set(file, scanFile(await readFile(file, "utf8")));
  const pagesFor = pagesRenderingFile(scans);

  const manifests = new Map();
  const loadManifest = async (library) => {
    if (!manifests.has(library)) {
      const manifestPath = path.join(cacheDir, "manifests", `${library}.json`);
      manifests.set(
        library,
        existsSync(manifestPath) ? JSON.parse(await readFile(manifestPath, "utf8")) : null,
      );
    }
    return manifests.get(library);
  };
  const schemas = new Map();
  const loadSchema = async (library, version) => {
    const key = `${library}@${version}`;
    if (!schemas.has(key)) {
      const schemaPath = path.join(schemaDir, library, encodeURIComponent(version), "schema");
      schemas.set(
        key,
        existsSync(schemaPath) ? JSON.parse(await readFile(schemaPath, "utf8")) : null,
      );
    }
    return schemas.get(key);
  };

  const errors = [];
  let checked = 0;
  for (const [file, scan] of scans) {
    if (scan.references.length === 0) continue;
    const pages = pagesFor(file);
    for (const reference of scan.references) {
      const where = `${file}:${reference.line}`;
      const label = reference.startWith ? `start-with="${reference.startWith}"` : "sdk-reference";
      const { context } = reference;
      if (!context) {
        errors.push(`${where}: ${label} is not inside {% library-context %}`);
        continue;
      }
      const libraryInfo = libraries[context.library];
      if (!libraryInfo) {
        errors.push(
          `${where}: library "${context.library}" is not defined in config/libraries.toml`,
        );
        continue;
      }
      const manifest = await loadManifest(context.library);
      if (!manifest) {
        errors.push(`${where}: no manifest cached for library "${context.library}"`);
        continue;
      }
      // Only the loaded schema depends on the page (software-v3 or not).
      const version = pageVersion(context.library, libraryInfo, manifest, context);
      const variants = new Map();
      for (const page of pages) {
        const loadedVersion = schemaVersion(context.library, version, manifest, page);
        if (!variants.has(loadedVersion)) variants.set(loadedVersion, page);
      }
      for (const [loadedVersion, page] of variants) {
        checked++;
        const onPage = page === file ? "" : ` (rendered on ${page})`;
        if (!version || !manifest.versions.includes(version)) {
          errors.push(
            `${where}${onPage}: ${context.library} version "${version}" is not in the library manifest`,
          );
          continue;
        }
        const schema = loadedVersion ? await loadSchema(context.library, loadedVersion) : null;
        if (!schema) {
          errors.push(
            `${where}${onPage}: no ${context.library} schema available for ${loadedVersion}`,
          );
          continue;
        }
        if (!resolves(schemaType(libraryInfo), schema, reference)) {
          errors.push(
            `${where}${onPage}: ${label} does not exist in ${context.library} ${loadedVersion}`,
          );
        }
      }
    }
  }
  return { checked, errors };
}
