#!/usr/bin/env node
// Analyze a single {library} {version} and upload the resulting API schema
// (a JSON doc-AST) to R2 at libs/{library}/{version}/schema.
//
// Ported from the archived docs repo (src/server/tasks/library-analyze.ts).
// Python libraries are analyzed with pydoctor + a custom JSON writer; the
// C++ depthai-core is analyzed via Doxygen + tools/analysis/docs_parser.
//
// Usage: node scripts/analyze-library.mjs <library> <version>
import { execSync } from "node:child_process";
import { existsSync, mkdirSync, readdirSync, renameSync, unlinkSync } from "node:fs";
import { readFile, writeFile } from "node:fs/promises";
import path from "node:path";
import { PutObjectCommand, S3Client } from "@aws-sdk/client-s3";
import * as TOML from "@ltd/j-toml";

const bucket = process.env.DOCS_ASSETS_BUCKET ?? "docs-assets";
const configPath = process.env.LIBRARIES_CONFIG_PATH ?? "config/libraries.toml";
const dryRun = process.env.DRY_RUN === "true";

function env(...names) {
  for (const name of names) {
    if (process.env[name]) return process.env[name];
  }
  return undefined;
}

function buildR2Client() {
  const endpoint = env("R2_ENDPOINT");
  const accessKeyId = env("R2_ASSETS_ACCESS_KEY_ID", "R2_ACCESS_KEY_ID");
  const secretAccessKey = env("R2_ASSETS_SECRET_ACCESS_KEY", "R2_SECRET_ACCESS_KEY");

  if (!endpoint || !accessKeyId || !secretAccessKey) {
    throw new Error("R2_ENDPOINT and R2 asset credentials are required");
  }

  return new S3Client({
    region: "auto",
    endpoint,
    credentials: { accessKeyId, secretAccessKey },
  });
}

function run(command, options = {}) {
  console.log(`$ ${command}`);
  execSync(command, { stdio: "inherit", ...options });
}

// Same as run(), but returns the combined output so it can be inspected.
function runCapturing(command, options = {}) {
  console.log(`$ ${command}`);
  const output = execSync(`${command} 2>&1`, {
    encoding: "utf8",
    maxBuffer: 256 * 1024 * 1024,
    ...options,
  });
  process.stdout.write(output);
  return output;
}

async function downloadFile(url, destination) {
  const response = await fetch(url);
  if (!response.ok) {
    throw new Error(`Failed to download ${url}: ${response.status} ${response.statusText}`);
  }
  const buffer = Buffer.from(await response.arrayBuffer());
  await writeFile(destination, buffer);
}

function renamePyiToPy(dir) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const fullPath = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      renamePyiToPy(fullPath);
    } else if (entry.isFile() && entry.name.endsWith(".pyi")) {
      renameSync(fullPath, fullPath.replace(/\.pyi$/, ".py"));
    }
  }
}

// pydoctor reports an unparseable module and carries on with exit code 0, which
// publishes a schema missing everything that module declared. Treat it as fatal.
function assertPydoctorParsedEverything(output) {
  const failures = output.split("\n").filter((line) => line.includes("cannot parse file"));
  if (failures.length === 0) return;
  throw new Error(
    `pydoctor could not parse ${failures.length} module(s); every symbol they declare would be ` +
      `missing from the published reference:\n${failures.join("\n")}`,
  );
}

function analyzePythonLibraryWithPydoctor({ moduleDir, projectName, version, docformat }) {
  const pydocDir = path.resolve(process.cwd(), "build/pydoc");
  const output = runCapturing(
    `/tmp/pydoctorenv/bin/pydoctor --project-name=${projectName} --html-output=${pydocDir} --project-version=${version} --docformat=${docformat ?? "plaintext"} --disable-intersphinx-cache --html-writer=tools.analysis.pydoctor_json_writer.JsonWriter ${moduleDir} --verbose`,
    { env: { ...process.env, PYTHONPATH: process.cwd() } },
  );
  assertPydoctorParsedEverything(output);
  return path.join(pydocDir, "output.json");
}

function analyzeDepthAICore({ moduleDir, version }) {
  const analyzer = path.resolve(process.cwd(), "tools/analysis/analyze-depthai_core.sh");
  run(`${analyzer} ${version} ${moduleDir}`);
  return path.join(moduleDir, "api.json");
}

function getPythonLibraryPath(packageName) {
  const pipShowOutput = execSync(`pip show ${packageName}`, { encoding: "utf8" }).split("\n");
  const locationLine = pipShowOutput.find((line) => line.startsWith("Location:"));
  if (!locationLine) {
    throw new Error(`Could not find installation location for package: ${packageName}`);
  }
  const packageLocation = locationLine.split("Location:")[1].trim();
  return path.join(packageLocation, packageName.replace(/-/g, "_"));
}

async function analyzePypiLibrary({ name, version, library }) {
  console.log(`downloading ${name}==${version} from PyPI`);
  run(`python3 -m pip install --user -I ${library["package-name"]}==${version}`);

  console.log(`analyzing ${name}==${version}`);

  if (library.type === "pybind11") {
    run("python3 -m pip install pybind11-stubgen");

    const stubsDir = path.resolve(process.cwd(), "build/stubs");
    run(`pybind11-stubgen -o ${stubsDir} ${library["package-name"]}`);

    const libraryStubsDir = path.join(stubsDir, library["package-name"]);
    renamePyiToPy(libraryStubsDir);
    run(
      `/tmp/pydoctorenv/bin/python3 ${path.resolve(process.cwd(), "tools/analysis/sanitize_stubs.py")} ${libraryStubsDir}`,
    );

    return analyzePythonLibraryWithPydoctor({
      moduleDir: libraryStubsDir,
      projectName: library["package-name"],
      version,
      docformat: library.pydocformat,
    });
  }

  return analyzePythonLibraryWithPydoctor({
    moduleDir: getPythonLibraryPath(library["package-name"]),
    projectName: library["package-name"],
    version,
    docformat: library.pydocformat,
  });
}

async function analyzeGitHubReleasesLibrary({ name, version, library }) {
  console.log(`downloading ${name}==${version} from GitHub`);
  const tarFile = path.join(process.cwd(), "build/source.tar.gz");
  if (existsSync(tarFile)) unlinkSync(tarFile);
  await downloadFile(
    `https://github.com/${library.repo.name}/archive/refs/tags/${version}.tar.gz`,
    tarFile,
  );
  run(`tar -xzf ${tarFile} --strip-components=1 -C ${path.dirname(tarFile)}`);

  const targetDir = path.join(process.cwd(), "build", library.repo.path ?? "");
  switch (library.language) {
    case "python":
      return analyzePythonLibraryWithPydoctor({
        moduleDir: targetDir,
        projectName: name,
        version,
        docformat: library.pydocformat,
      });
    case "cpp":
      return analyzeDepthAICore({ moduleDir: targetDir, version });
    default:
      throw new Error(`unsupported library language ${library.language}`);
  }
}

async function analyzeGitHubBranch({ name, version, branch, library }) {
  console.log(`downloading ${name}==${branch} branch from GitHub`);
  const tarFile = path.join(process.cwd(), "build/source.tar.gz");
  if (existsSync(tarFile)) unlinkSync(tarFile);
  await downloadFile(
    `https://github.com/${library.repo.name}/archive/refs/heads/${branch}.tar.gz`,
    tarFile,
  );

  const targetDir = path.join(process.cwd(), "build", library.repo.path ?? "");
  if (!existsSync(targetDir)) mkdirSync(targetDir, { recursive: true });
  run(`tar -xzf ${tarFile} --strip-components=1 -C ${targetDir}`);

  switch (library.language) {
    case "python":
      return analyzePythonLibraryWithPydoctor({
        moduleDir: targetDir,
        projectName: name,
        version,
        docformat: library.pydocformat,
      });
    case "cpp":
      return analyzeDepthAICore({ moduleDir: targetDir, version });
    default:
      throw new Error(`unsupported library language ${library.language}`);
  }
}

async function upload(client, key, filePath) {
  console.log(`uploading ${filePath} -> ${bucket}/${key}`);
  if (dryRun) {
    console.log("(dry run) skipping upload");
    return;
  }
  await client.send(
    new PutObjectCommand({
      Bucket: bucket,
      Key: key,
      Body: await readFile(filePath, "utf-8"),
      ContentType: "application/json; charset=utf-8",
    }),
  );
}

async function main() {
  const [name, version] = process.argv.slice(2);
  if (!name || !version) {
    throw new Error("usage: analyze-library.mjs <library> <version>");
  }

  const config = TOML.parse(await readFile(configPath, "utf8"), 1.0, "section");
  const library = config[name];
  if (!library) throw new Error(`library ${name} not found in ${configPath}`);

  console.log("installing analysis dependencies in /tmp/pydoctorenv ...");
  run("python3 -m venv /tmp/pydoctorenv");
  run("/tmp/pydoctorenv/bin/python3 -m pip install -r ./tools/analysis/requirements.txt");

  mkdirSync(path.resolve(process.cwd(), "build"), { recursive: true });
  const client = dryRun ? null : buildR2Client();

  // Branch analysis (e.g. depthai-core v3_develop) is a moving target and is
  // re-analyzed on every run, keyed by the branch name rather than a tag.
  const branches = library.branches ?? [];
  if (branches.includes(version)) {
    console.log(`analyzing ${name} ${version} branch`);
    const outputFilePath = await analyzeGitHubBranch({ name, version, branch: version, library });
    await upload(client, `libs/${name}/${version}/schema`, outputFilePath);
    return;
  }

  console.log(`analyzing ${name} ${version}`);
  let outputFilePath = null;
  switch (library.source) {
    case "pypi":
      outputFilePath = await analyzePypiLibrary({ name, version, library });
      break;
    case "github-releases":
      outputFilePath = await analyzeGitHubReleasesLibrary({ name, version, library });
      break;
    default:
      throw new Error(`unsupported library source ${library.source}`);
  }

  await upload(client, `libs/${name}/${version}/schema`, outputFilePath);
}

await main();
