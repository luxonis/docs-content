#!/usr/bin/env node
import { mkdir, readFile, rm, writeFile } from "node:fs/promises";
import path from "node:path";

const REFLECTION_KIND = {
  Class: 128,
  Interface: 256,
  Property: 1024,
  Function: 64,
  Variable: 32,
  TypeAlias: 2097152,
};

function parseArgs(argv) {
  const args = {};
  for (let index = 0; index < argv.length; index += 1) {
    const item = argv[index];
    if (!item.startsWith("--")) {
      throw new Error(`Unexpected positional argument: ${item}`);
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

function escapeToml(value) {
  return String(value).replaceAll("\\", "\\\\").replaceAll('"', '\\"');
}

function escapeTable(value) {
  return String(value).replaceAll("\n", " ").replaceAll("|", "\\|").trim();
}

function kebabCase(value) {
  return String(value)
    .replace(/([a-z0-9])([A-Z])/g, "$1-$2")
    .replace(/[^A-Za-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .toLowerCase();
}

function frontmatter(title, description) {
  return [
    "---",
    `title = "${escapeToml(title)}"`,
    `description = "${escapeToml(description)}"`,
    'layout = "article"',
    "---",
    "",
  ].join("\n");
}

function commentPartsToMarkdown(parts = []) {
  return parts
    .map((part) => {
      switch (part.kind) {
        case "text":
          return part.text ?? "";
        case "code":
          return part.text ?? "";
        case "inline-tag":
          return part.text || part.target || "";
        default:
          return part.text ?? "";
      }
    })
    .join("")
    .replace(/\s+\n/g, "\n")
    .trim();
}

function summaryOf(reflection) {
  return commentPartsToMarkdown(reflection?.comment?.summary ?? []);
}

function blockTags(reflection, tagName) {
  return (reflection?.comment?.blockTags ?? [])
    .filter((tag) => tag.tag === tagName)
    .map((tag) => commentPartsToMarkdown(tag.content ?? []))
    .filter(Boolean);
}

function unique(values) {
  return [...new Set(values.filter(Boolean))];
}

function reflectionBlockTags(reflection, tagName) {
  return unique([
    ...blockTags(reflection, tagName),
    ...(reflection?.signatures ?? []).flatMap((signature) => blockTags(signature, tagName)),
  ]);
}

function typeToString(type) {
  if (!type) return "unknown";
  switch (type.type) {
    case "intrinsic":
      return type.name;
    case "literal":
      return typeof type.value === "string" ? JSON.stringify(type.value) : String(type.value);
    case "reference": {
      const args = type.typeArguments?.length
        ? `<${type.typeArguments.map(typeToString).join(", ")}>`
        : "";
      return `${type.name ?? "unknown"}${args}`;
    }
    case "array":
      return `${typeToString(type.elementType)}[]`;
    case "tuple":
      return `[${(type.elements ?? []).map(typeToString).join(", ")}]`;
    case "union":
      return (type.types ?? []).map(typeToString).join(" | ");
    case "intersection":
      return (type.types ?? []).map(typeToString).join(" & ");
    case "reflection":
      return reflectionTypeToString(type.declaration);
    case "typeOperator":
      return `${type.operator} ${typeToString(type.target)}`;
    case "query":
      return `typeof ${type.queryType?.name ?? "unknown"}`;
    case "indexedAccess":
      return `${typeToString(type.objectType)}[${typeToString(type.indexType)}]`;
    case "conditional":
      return "conditional";
    case "unknown":
      return "unknown";
    default:
      return type.name ?? type.type ?? "unknown";
  }
}

function reflectionTypeToString(declaration) {
  const signatures = declaration?.signatures ?? [];
  if (signatures.length > 0) {
    return signatures.map(signatureToString).join(" | ");
  }
  const children = declaration?.children ?? [];
  if (children.length > 0) {
    const fields = children.slice(0, 6).map((child) => {
      const optional = child.flags?.isOptional ? "?" : "";
      return `${child.name}${optional}: ${typeToString(child.type)}`;
    });
    const suffix = children.length > fields.length ? "; ..." : "";
    return `{ ${fields.join("; ")}${suffix} }`;
  }
  const indexSignature = declaration?.indexSignatures?.[0];
  if (indexSignature) {
    const parameter = indexSignature.parameters?.[0];
    const keyType = typeToString(parameter?.type);
    const valueType = typeToString(indexSignature.type);
    return `{ [${parameter?.name ?? "key"}: ${keyType}]: ${valueType} }`;
  }
  return "object";
}

function signatureToString(signature) {
  const params = (signature.parameters ?? [])
    .map((param) => {
      const optional = param.flags?.isOptional ? "?" : "";
      return `${param.name}${optional}: ${typeToString(param.type)}`;
    })
    .join(", ");
  return `(${params}) => ${typeToString(signature.type)}`;
}

function reflectionSignature(reflection) {
  if (reflection.signatures?.length) {
    return reflection.signatures.map(signatureToString).join("\n");
  }
  if (reflection.type) {
    return typeToString(reflection.type);
  }
  return "";
}

function declarationChildren(reflection) {
  return [...(reflection.children ?? []), ...typeDeclarationChildren(reflection.type)];
}

function typeDeclarationChildren(type) {
  if (!type) return [];
  return [
    ...(type.declaration?.children ?? []),
    ...(type.typeArguments ?? []).flatMap(typeDeclarationChildren),
    ...(type.types ?? []).flatMap(typeDeclarationChildren),
  ];
}

function descriptionOf(reflection) {
  return [
    summaryOf(reflection),
    ...blockTags(reflection, "@remarks").map((remark) => `Remarks: ${remark}`),
  ]
    .filter(Boolean)
    .join("<br />");
}

function groupTitle(reflection) {
  if (reflection.kind === REFLECTION_KIND.Class) return "Classes";
  if (reflection.kind === REFLECTION_KIND.Interface) return "Interfaces";
  if (reflection.kind === REFLECTION_KIND.Function) return "Functions";
  if (reflection.kind === REFLECTION_KIND.Variable) {
    const typeName = reflection.type?.name ?? "";
    return typeName.includes("React.FC") ? "Components" : "Constants";
  }
  if (reflection.kind === REFLECTION_KIND.TypeAlias) return "Types";
  return "Exports";
}

function pageKeyForReflection(reflection) {
  const source = reflection.sources?.[0]?.fileName;
  if (!source) return "exports";
  const parsed = path.posix.parse(source.replaceAll("\\", "/"));
  const dir = parsed.dir;
  const file = kebabCase(parsed.name.replace(/\.(tsx?|jsx?)$/, ""));
  return dir ? `${dir}/${file}` : file;
}

function articlePath(root, relPath) {
  const withoutMdoc = relPath.replace(/\.mdoc$/, "").replace(/\/_index$/, "");
  const suffix = withoutMdoc ? `.${withoutMdoc.replaceAll("/", ".")}` : "";
  return `${root}${suffix}`;
}

function pageTitleFromKey(projectName, key) {
  if (key === "exports") return `${projectName} Exports`;
  const leaf = key.split("/").at(-1);
  return leaf
    .split("-")
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}

function renderMembersTable(reflection) {
  const members = declarationChildren(reflection);
  if (members.length === 0) return "";
  const hasDefaults = members.some((member) => blockTags(member, "@defaultValue").length > 0);
  const lines = [
    hasDefaults ? "| Name | Type | Default | Description |" : "| Name | Type | Description |",
    hasDefaults ? "| --- | --- | --- | --- |" : "| --- | --- | --- |",
  ];
  for (const member of members) {
    const optional = member.flags?.isOptional ? "?" : "";
    const cells = [
      `\`${escapeTable(member.name)}${optional}\``,
      `\`${escapeTable(typeToString(member.type))}\``,
    ];
    if (hasDefaults) {
      cells.push(escapeTable(blockTags(member, "@defaultValue").join("<br />")));
    }
    cells.push(escapeTable(descriptionOf(member)));
    lines.push(`| ${cells.join(" | ")} |`);
  }
  return `${lines.join("\n")}\n`;
}

function renderParameters(signature) {
  const params = signature?.parameters ?? [];
  if (params.length === 0) return "";
  const lines = ["| Parameter | Type | Description |", "| --- | --- | --- |"];
  for (const param of params) {
    const optional = param.flags?.isOptional ? "?" : "";
    lines.push(
      `| \`${escapeTable(param.name)}${optional}\` | \`${escapeTable(
        typeToString(param.type),
      )}\` | ${escapeTable(summaryOf(param))} |`,
    );
  }
  return ["#### Parameters", "", lines.join("\n"), ""].join("\n");
}

function renderReflection(reflection) {
  const lines = [`### ${reflection.name}`, ""];
  const primarySignature = reflection.signatures?.[0];

  const signature = reflectionSignature(reflection);
  if (signature) {
    lines.push("```ts", signature, "```", "");
  }

  const summary = summaryOf(reflection) || summaryOf(primarySignature);
  if (summary) lines.push(summary, "");

  for (const remark of reflectionBlockTags(reflection, "@remarks")) {
    lines.push("#### Remarks", "", remark, "");
  }

  const params = renderParameters(primarySignature);
  if (params) lines.push(params);

  for (const returns of blockTags(primarySignature, "@returns")) {
    lines.push("#### Returns", "", returns, "");
  }

  const table = renderMembersTable(reflection);
  if (table) lines.push("#### Members", "", table);

  const examples = reflectionBlockTags(reflection, "@example");
  if (examples.length === 1) {
    lines.push("#### Example", "", examples[0], "");
  } else if (examples.length > 1) {
    lines.push("#### Examples", "");
    for (const example of examples) {
      lines.push(example, "");
    }
  }

  return lines.join("\n").trimEnd();
}

function renderIndex({ doc, projectName, packageName, sourceRef, sourceSha, pages, articleRoot }) {
  const lines = [
    frontmatter(`${projectName} API Reference`, `Generated API reference for ${packageName}.`),
    `# ${projectName} API Reference`,
    "",
    `TypeScript API: \`${packageName}\``,
    "",
  ];

  const version = doc.packageVersion ?? doc.version;
  if (version) lines.push(`Package version: \`${version}\``, "");
  if (sourceRef && sourceSha) {
    lines.push(`Source version: \`${sourceRef}\` (commit \`${sourceSha}\`)`, "");
  } else if (sourceRef) lines.push(`Source version: \`${sourceRef}\``, "");
  else if (sourceSha) lines.push(`Source commit: \`${sourceSha}\``, "");

  lines.push("## Pages", "");
  for (const page of pages) {
    const target = articlePath(articleRoot, page.relPath);
    lines.push(`- {% link href="article://${target}" %}${page.title}{% /link %}`);
  }
  lines.push("");
  return `${lines.join("\n").trim()}\n`;
}

function renderPage({ packageName, page }) {
  const lines = [
    frontmatter(
      page.title,
      `Generated API reference for ${packageName}.`,
    ),
    `# ${page.title}`,
    "",
  ];

  const groups = Map.groupBy(page.reflections, groupTitle);
  const order = [
    "Components",
    "Classes",
    "Interfaces",
    "Types",
    "Functions",
    "Constants",
    "Exports",
  ];
  for (const title of order) {
    const reflections = groups.get(title) ?? [];
    if (reflections.length === 0) continue;
    lines.push(`## ${title}`, "");
    for (const reflection of reflections.sort((a, b) => a.name.localeCompare(b.name))) {
      lines.push(renderReflection(reflection), "");
    }
  }

  return `${lines.join("\n").trim()}\n`;
}

async function writeNavigationFiles(outputDir, pages, rootSidebarName) {
  const childrenByDir = new Map();
  for (const page of pages) {
    const dir = path.posix.dirname(page.relPath);
    const child = path.posix.basename(page.relPath, ".mdoc");
    const existing = childrenByDir.get(dir) ?? new Set();
    existing.add(child);
    childrenByDir.set(dir, existing);

    const parts = dir === "." ? [] : dir.split("/");
    for (let index = 0; index < parts.length; index += 1) {
      const parent = parts.slice(0, index).join("/") || ".";
      const childDir = parts[index];
      const parentSet = childrenByDir.get(parent) ?? new Set();
      parentSet.add(childDir);
      childrenByDir.set(parent, parentSet);
    }
  }

  for (const [dir, children] of childrenByDir) {
    const fsDir = dir === "." ? outputDir : path.join(outputDir, dir);
    await mkdir(fsDir, { recursive: true });
    const ordered = [...children].sort();
    const sidebarName = dir === "." ? rootSidebarName : pageTitleFromKey("", dir).trim();
    const content = [
      `children_order = [${ordered.map((child) => JSON.stringify(child)).join(", ")}]`,
      `sidebar_name = "${escapeToml(sidebarName || "API Reference")}"`,
      "",
    ].join("\n");
    await writeFile(path.join(fsDir, "_data.toml"), content, "utf8");
  }
}

async function exportFrontend({ args, doc, packageName, projectName, outputDir }) {
  const { renderTypeDoc, symbolSlug } = await import((await import("node:url")).pathToFileURL(path.resolve(args.renderer)));
  const library = requireArg(args, "library");
  const version = requireArg(args, "version");
  const models = JSON.parse(await readFile(requireArg(args, "models"), "utf8"));
  const catalog = args.catalog ? JSON.parse(await readFile(args.catalog, "utf8")) : { [version]: { [library]: doc } };
  const exports = new Map();
  for (const models of Object.values(catalog)) for (const child of models[library].children ?? []) if (!exports.has(child.name)) exports.set(child.name, child);
  const children = [...exports.values()].filter(child => !child.flags?.isPrivate && !child.flags?.isProtected && !child.comment?.modifierTags?.includes("@internal"));
  const slugs = children.map(child => symbolSlug(child.name));
  if (new Set(slugs).size !== slugs.length) throw new Error(`Colliding export page names for ${library}`);
  const wrap = (only, snapshot, index = false) => [
    `{% library-context library="${library}" %}`,
    `Reference version: {% library-version /%}`,
    `{% sdk-reference${index ? " index=true" : ""}${only ? ` only=${JSON.stringify(only)}` : ""} %}`,
    snapshot,
    "{% /sdk-reference %}",
    "{% /library-context %}",
    "",
  ].join("\n\n");
  // The snapshot inside sdk-reference is indexed by existing search tooling.
  // Runtime transformation replaces it with the selected immutable R2 model.
  await rm(outputDir, { recursive: true, force: true });
  await mkdir(outputDir, { recursive: true });
  await writeFile(path.join(outputDir, "_data.toml"), `sidebar_name = "API Reference"\nchildren_order = ${JSON.stringify(slugs)}\n`);
  await writeFile(path.join(outputDir, "_index.mdoc"), frontmatter(`${projectName} API Reference`, `API reference for ${packageName}.`) + `# ${projectName} API Reference\n\n` + wrap(null, renderTypeDoc(doc, { packageName: library, version, models, index: true }), true));
  for (const child of children) {
    const snapshot = renderTypeDoc(doc, { packageName: library, version, models, only: [child.name] });
    await writeFile(path.join(outputDir, `${symbolSlug(child.name)}.mdoc`), frontmatter(child.name, `API reference for ${packageName}: ${child.name}.`) + `# ${child.name}\n\n` + wrap([child.name], snapshot));
  }
  console.log(`Generated ${children.length + 1} frontend reference pages for ${library} ${version}`);
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  const input = requireArg(args, "input");
  const outputDir = path.resolve(requireArg(args, "output-dir"));
  const articleRoot = requireArg(args, "article-root")
    .replace(/^article:\/\//, "")
    .replace(/\.+$/, "");
  const doc = JSON.parse(await readFile(input, "utf8"));
  const packageName = args["package-name"] || doc.packageName || doc.name;
  const projectName = args["project-name"] || doc.name || packageName;

  if (args["renderer"]) {
    await exportFrontend({ args, doc, packageName, projectName, outputDir });
    return;
  }

  const children = (doc.children ?? []).filter((child) => child.name && child.kind !== undefined);
  const pagesByKey = new Map();
  for (const reflection of children) {
    const key = pageKeyForReflection(reflection);
    const existing = pagesByKey.get(key) ?? {
      key,
      relPath: `${key}.mdoc`,
      title: pageTitleFromKey(projectName, key),
      sourceLabel: reflection.sources?.[0]?.fileName ?? "exports",
      reflections: [],
    };
    existing.reflections.push(reflection);
    pagesByKey.set(key, existing);
  }

  const pages = [...pagesByKey.values()].sort((a, b) => a.relPath.localeCompare(b.relPath));
  await rm(outputDir, { recursive: true, force: true });
  await mkdir(outputDir, { recursive: true });
  await writeNavigationFiles(outputDir, pages, projectName);
  await writeFile(
    path.join(outputDir, "_index.mdoc"),
    renderIndex({
      doc,
      projectName,
      packageName,
      sourceRef: args["source-ref"],
      sourceSha: args["source-sha"],
      pages,
      articleRoot,
    }),
    "utf8",
  );

  for (const page of pages) {
    const outputPath = path.join(outputDir, page.relPath);
    await mkdir(path.dirname(outputPath), { recursive: true });
    await writeFile(outputPath, renderPage({ packageName, page }), "utf8");
  }

  console.log(`Generated ${pages.length + 1} page(s) in ${outputDir}`);
}

main().catch((error) => {
  console.error(error instanceof Error ? error.message : error);
  process.exit(1);
});
