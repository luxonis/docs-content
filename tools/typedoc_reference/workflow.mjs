#!/usr/bin/env node
import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync } from "node:fs";
import {
  appendFile,
  copyFile,
  mkdir,
  readFile,
  readdir,
  rm,
  stat,
  writeFile,
} from "node:fs/promises";
import path from "node:path";
import process from "node:process";

const MANIFEST_VERSION = 1;
const PACKAGE_ID_RE = /^[a-z0-9][a-z0-9-]*$/;
const SHA_RE = /^[0-9a-f]{7,64}$/;
const CHILDREN_ORDER_RE = /^children_order\s*=\s*\[.*?\]/ms;

function parseArgs(argv) {
  const args = { _: [] };
  for (let index = 0; index < argv.length; index += 1) {
    const item = argv[index];
    if (!item.startsWith("--")) {
      args._.push(item);
      continue;
    }
    const key = item.slice(2);
    const next = argv[index + 1];
    if (!next || next.startsWith("--")) {
      args[key] = true;
    } else {
      args[key] = next;
      index += 1;
    }
  }
  return args;
}

function requireArg(args, name) {
  const value = args[name];
  if (typeof value !== "string" || value.trim() === "") {
    throw new Error(`Missing required option --${name}`);
  }
  return value;
}

function parseTomlSubset(source, manifestPath) {
  const manifest = { packages: [] };
  let current = manifest;
  const lines = source.split(/\r?\n/);
  for (let index = 0; index < lines.length; index += 1) {
    const line = stripComment(lines[index]).trim();
    if (!line) continue;
    if (line === "[[packages]]") {
      current = {};
      manifest.packages.push(current);
      continue;
    }

    const match = line.match(/^([A-Za-z0-9_-]+)\s*=\s*(.+)$/);
    if (!match) {
      throw new Error(`Invalid TOML line in ${manifestPath}:${index + 1}: ${line}`);
    }
    const [, key, rawValue] = match;
    let valueSource = rawValue.trim();
    while (valueSource.startsWith("[") && !valueSource.includes("]")) {
      index += 1;
      if (index >= lines.length) {
        throw new Error(`Unterminated array in ${manifestPath}: ${key}`);
      }
      valueSource += stripComment(lines[index]).trim();
    }
    current[key] = parseTomlValue(valueSource, manifestPath, key);
  }
  return manifest;
}

function stripComment(line) {
  let inString = false;
  let escaped = false;
  for (let index = 0; index < line.length; index += 1) {
    const char = line[index];
    if (escaped) {
      escaped = false;
      continue;
    }
    if (char === "\\") {
      escaped = true;
      continue;
    }
    if (char === '"') {
      inString = !inString;
      continue;
    }
    if (char === "#" && !inString) return line.slice(0, index);
  }
  return line;
}

function parseTomlValue(valueSource, manifestPath, key) {
  if (/^"(?:[^"\\]|\\.)*"$/.test(valueSource)) return JSON.parse(valueSource);
  if (/^\d+$/.test(valueSource)) return Number(valueSource);
  if (valueSource.startsWith("[")) {
    try {
      const value = JSON.parse(valueSource);
      if (!Array.isArray(value)) throw new Error("Expected array");
      return value;
    } catch (error) {
      throw new Error(`Invalid array value in ${manifestPath} for ${key}: ${error.message}`);
    }
  }
  throw new Error(`Unsupported TOML value in ${manifestPath} for ${key}`);
}

async function loadManifest(manifestPath) {
  let rawManifest;
  try {
    rawManifest = parseTomlSubset(await readFile(manifestPath, "utf8"), manifestPath);
  } catch (error) {
    throw new Error(`Could not read manifest ${manifestPath}: ${error.message}`);
  }

  if (rawManifest.version !== MANIFEST_VERSION) {
    throw new Error(`Manifest version must be ${MANIFEST_VERSION}: ${manifestPath}`);
  }
  if (!Array.isArray(rawManifest.packages) || rawManifest.packages.length === 0) {
    throw new Error("Manifest must contain at least one [[packages]] entry.");
  }

  const packages = rawManifest.packages.map(parsePackage);
  assertUnique(
    packages.map((item) => item.id),
    "Package ids must be unique.",
  );
  assertUnique(
    packages.map((item) => `${item.destinationDir}/${item.referenceDir}`),
    "Generated destination directories must be unique.",
  );
  return packages;
}

function parsePackage(raw) {
  const required = [
    "id",
    "source",
    "source_ref",
    "package_name",
    "project_name",
    "typedoc_json",
    "docs_command",
    "article_root",
    "destination_dir",
  ];
  for (const key of required) {
    if (raw[key] === undefined) throw new Error(`Package entry is missing ${key}`);
  }

  const commandKeys = new Set(["docs_command", "prepare_command"]);
  for (const key of required.filter((key) => !commandKeys.has(key))) {
    if (typeof raw[key] !== "string" || raw[key].trim() === "") {
      throw new Error(`Package ${raw.id ?? "unknown"} has invalid ${key}`);
    }
  }
  const docsCommand = parseCommand(raw.docs_command, "docs_command", raw.id);
  const prepareCommand =
    raw.prepare_command === undefined
      ? null
      : parseCommand(raw.prepare_command, "prepare_command", raw.id);

  const id = raw.id.trim();
  if (!PACKAGE_ID_RE.test(id)) throw new Error(`Invalid package id: ${id}`);
  const typedocJson = safeRelativePath(raw.typedoc_json, "typedoc_json", id);
  const destinationDir = safeRelativePath(raw.destination_dir, "destination_dir", id);
  if (!destinationDir.startsWith("docs/")) {
    throw new Error(`destination_dir for ${id} must be below docs/: ${destinationDir}`);
  }

  return {
    id,
    source: raw.source.trim(),
    sourceRef: raw.source_ref.trim(),
    nodeVersion: String(raw.node_version ?? "24"),
    packageName: raw.package_name.trim(),
    projectName: raw.project_name.trim(),
    typedocJson,
    prepareCommand,
    docsCommand,
    articleRoot: raw.article_root
      .trim()
      .replace(/^article:\/\//, "")
      .replace(/\.+$/, ""),
    destinationDir,
    referenceDir: raw.reference_dir ? safeRelativePath(raw.reference_dir, "reference_dir", id) : `${id}-api-reference`,
  };
}

function parseCommand(value, key, packageId) {
  if (
    !Array.isArray(value) ||
    value.length === 0 ||
    !value.every((item) => typeof item === "string" && item.trim())
  ) {
    throw new Error(`${key} must be a non-empty string array for ${packageId}`);
  }
  return value.map((item) => item.trim());
}

function safeRelativePath(value, key, packageId) {
  const normalized = String(value).replaceAll("\\", "/").replace(/^\.\//, "");
  const parts = normalized.split("/");
  if (
    normalized.startsWith("/") ||
    /^[A-Za-z]:/.test(normalized) ||
    parts.includes("..") ||
    parts.includes("") ||
    parts.includes(".")
  ) {
    throw new Error(`${key} for ${packageId} must be a clean relative path: ${value}`);
  }
  return normalized;
}

function assertUnique(values, message) {
  if (new Set(values).size !== values.length) throw new Error(message);
}

function findPackage(packages, packageId) {
  const item = packages.find((pkg) => pkg.id === packageId);
  if (!item) throw new Error(`Package id is not configured: ${packageId}`);
  return item;
}

async function resolveSourceRef(pkg) {
  if (pkg.sourceRef !== "latest-release") return pkg.sourceRef;

  const response = await fetch(`https://api.github.com/repos/${pkg.source}/releases/latest`, {
    headers: {
      Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "luxonis-docs-content-typedoc-reference-exporter",
      ...githubAuthHeader(),
    },
  });
  if (!response.ok) {
    throw new Error(
      `Could not resolve latest release for ${pkg.source}: GitHub returned ` +
        `HTTP ${response.status}.`,
    );
  }
  const release = await response.json();
  if (typeof release.tag_name !== "string" || release.tag_name === "") {
    throw new Error(`Latest release for ${pkg.source} has no tag name.`);
  }
  return release.tag_name;
}

function githubAuthHeader() {
  const token = process.env.GITHUB_TOKEN;
  return token ? { Authorization: `Bearer ${token}` } : {};
}

async function exportReference(pkg, { manifestPath, sourceRoot, outputDir, sourceRef, sourceSha }) {
  const sourceRootPath = path.resolve(sourceRoot);
  if (!existsSync(sourceRootPath)) throw new Error(`Source root does not exist: ${sourceRootPath}`);
  if (!SHA_RE.test(sourceSha)) throw new Error(`Source SHA is not a Git commit SHA: ${sourceSha}`);

  if (pkg.prepareCommand) {
    await run(platformCommand(pkg.prepareCommand), { cwd: sourceRootPath });
  }

  await run(platformCommand(pkg.docsCommand), { cwd: sourceRootPath });

  const typedocJson = path.resolve(sourceRootPath, pkg.typedocJson);
  if (!typedocJson.startsWith(`${sourceRootPath}${path.sep}`) || !existsSync(typedocJson)) {
    throw new Error(`Configured TypeDoc JSON does not exist for ${pkg.id}: ${typedocJson}`);
  }

  const exporter = path.join(
    path.dirname(path.resolve(manifestPath)),
    "export_typedoc_reference.mjs",
  );
  await run([
    "node",
    exporter,
    "--input",
    typedocJson,
    "--package-name",
    pkg.packageName,
    "--project-name",
    pkg.projectName,
    "--article-root",
    `${pkg.articleRoot}.${pkg.referenceDir}`,
    "--output-dir",
    path.resolve(outputDir),
    "--source-ref",
    sourceRef,
    "--source-sha",
    sourceSha,
  ]);
}

function platformCommand(command) {
  if (process.platform === "win32" && command[0] === "npm") return ["npm.cmd", ...command.slice(1)];
  return command;
}

async function applyReference(
  pkg,
  { referenceDir, repositoryRoot, sourceRef, sourceSha, releaseNotes, githubOutput },
) {
  if (!SHA_RE.test(sourceSha)) throw new Error(`Source SHA is not a Git commit SHA: ${sourceSha}`);
  const root = path.resolve(repositoryRoot);
  const reference = path.resolve(referenceDir);
  if (!existsSync(reference)) {
    throw new Error(`Generated reference directory does not exist: ${reference}`);
  }

  const parentDir = path.resolve(root, pkg.destinationDir);
  const destination = path.join(parentDir, pkg.referenceDir);
  let changed = !(await treesEqual(destination, reference));
  if (changed) {
    await rm(destination, { recursive: true, force: true });
    await mkdir(path.dirname(destination), { recursive: true });
    await copyTree(reference, destination);
  }

  const parentDataPath = path.join(parentDir, "_data.toml");
  changed = (await ensureNavigationChild(parentDataPath, pkg.referenceDir)) || changed;

  await mkdir(path.dirname(releaseNotes), { recursive: true });
  await writeFile(releaseNotes, renderReleaseNotes(pkg, sourceRef, sourceSha), "utf8");
  await writeGithubOutput(githubOutput, {
    changed: String(changed),
    reference_destination_dir: `${pkg.destinationDir}/${pkg.referenceDir}`,
    parent_data_path: `${pkg.destinationDir}/_data.toml`,
    pr_title: `chore(docs): update ${pkg.id} API reference (${sourceRef})`,
  });
}

async function ensureNavigationChild(parentDataPath, childName) {
  if (existsSync(parentDataPath)) {
    const content = await readFile(parentDataPath, "utf8");
    const children = readChildrenOrder(content);
    if (children.includes(childName)) return false;
    children.push(childName);
    const replacement = `children_order = [${children.map(JSON.stringify).join(", ")}]`;
    const next = CHILDREN_ORDER_RE.test(content)
      ? content.replace(CHILDREN_ORDER_RE, replacement)
      : `${replacement}\n${content}`;
    await writeFile(parentDataPath, next, "utf8");
    return true;
  }

  await mkdir(path.dirname(parentDataPath), { recursive: true });
  await writeFile(parentDataPath, `children_order = [${JSON.stringify(childName)}]\n`, "utf8");
  return true;
}

function readChildrenOrder(content) {
  const match = content.match(/children_order\s*=\s*\[([^\]]*)\]/m);
  if (!match) return [];
  return [...match[1].matchAll(/"((?:[^"\\]|\\.)*)"/g)].map((item) => JSON.parse(`"${item[1]}"`));
}

async function treesEqual(destination, reference) {
  if (!existsSync(destination)) return false;
  const [destinationStat, referenceStat] = await Promise.all([stat(destination), stat(reference)]);
  if (!destinationStat.isDirectory() || !referenceStat.isDirectory()) return false;

  const [destinationEntries, referenceEntries] = await Promise.all([
    readdir(destination, { withFileTypes: true }),
    readdir(reference, { withFileTypes: true }),
  ]);
  const destinationNames = destinationEntries.map((entry) => entry.name).sort();
  const referenceNames = referenceEntries.map((entry) => entry.name).sort();
  if (JSON.stringify(destinationNames) !== JSON.stringify(referenceNames)) return false;

  for (const entry of referenceEntries) {
    const left = path.join(destination, entry.name);
    const right = path.join(reference, entry.name);
    if (entry.isDirectory()) {
      if (!(await treesEqual(left, right))) return false;
    } else if (entry.isFile()) {
      if ((await fileHash(left)) !== (await fileHash(right))) return false;
    }
  }
  return true;
}

async function fileHash(filePath) {
  return createHash("sha256")
    .update(await readFile(filePath))
    .digest("hex");
}

async function copyTree(source, destination) {
  await mkdir(destination, { recursive: true });
  for (const entry of await readdir(source, { withFileTypes: true })) {
    const sourcePath = path.join(source, entry.name);
    const destinationPath = path.join(destination, entry.name);
    if (entry.isDirectory()) await copyTree(sourcePath, destinationPath);
    else if (entry.isFile()) await copyFile(sourcePath, destinationPath);
  }
}

function renderReleaseNotes(pkg, sourceRef, sourceSha) {
  return `## Generated TypeScript API reference update\n\n- \`${pkg.id}\` ${sourceRef} (\`${sourceSha.slice(0, 12)}\`)\n\nThis pull request was created by the manifest-driven TypeDoc reference export workflow.\n`;
}

async function writeGithubOutput(filePath, values) {
  await mkdir(path.dirname(filePath), { recursive: true });
  const lines = Object.entries(values).map(([name, value]) => `${name}=${value}\n`);
  await appendFile(filePath, lines.join(""), "utf8");
}

function run(command, options = {}) {
  return new Promise((resolve, reject) => {
    const child = spawn(command[0], command.slice(1), {
      stdio: "inherit",
      shell: process.platform === "win32" && /\.(cmd|bat)$/i.test(command[0]),
      ...options,
    });
    child.on("error", reject);
    child.on("exit", (code) => {
      if (code === 0) resolve();
      else {
        reject(new Error(`Command failed with exit code ${code}: ${command.join(" ")}`));
      }
    });
  });
}

async function main() {
  const [command, ...rest] = process.argv.slice(2);
  if (!command) throw new Error("Missing command.");
  const args = parseArgs(rest);
  const manifest = requireArg(args, "manifest");
  const packages = await loadManifest(manifest);

  if (command === "matrix") {
    console.log(
      JSON.stringify({
        include: packages.map((pkg) => ({
          id: pkg.id,
          source: pkg.source,
          node_version: pkg.nodeVersion,
        })),
      }),
    );
    return;
  }

  const pkg = findPackage(packages, requireArg(args, "package-id"));
  if (command === "resolve-source-ref") {
    await writeGithubOutput(requireArg(args, "github-output"), {
      source_ref: await resolveSourceRef(pkg),
    });
  } else if (command === "export") {
    await exportReference(pkg, {
      manifestPath: manifest,
      sourceRoot: requireArg(args, "source-root"),
      outputDir: requireArg(args, "output-dir"),
      sourceRef: requireArg(args, "source-ref"),
      sourceSha: requireArg(args, "source-sha"),
    });
  } else if (command === "apply") {
    await applyReference(pkg, {
      referenceDir: requireArg(args, "reference-dir"),
      repositoryRoot: requireArg(args, "repository-root"),
      sourceRef: requireArg(args, "source-ref"),
      sourceSha: requireArg(args, "source-sha"),
      releaseNotes: requireArg(args, "release-notes"),
      githubOutput: requireArg(args, "github-output"),
    });
  } else {
    throw new Error(`Unknown command: ${command}`);
  }
}

main().catch((error) => {
  console.error(error instanceof Error ? error.message : error);
  process.exit(1);
});
