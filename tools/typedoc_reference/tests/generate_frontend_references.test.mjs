import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdir, mkdtemp, readFile, readdir, rm, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const generator = path.join(
  path.dirname(fileURLToPath(import.meta.url)),
  "../generate_frontend_references.mjs",
);
const referenceDir = (content, library) =>
  path.join(content, "docs/software-v3/depthai/tools/frontend-libraries", library, "api-reference");

// TypeDoc reflection model from docs-runtime tools/tests/frontend-libraries.test.mjs.
const summary = (text) => ({ summary: [{ kind: "text", text }] });
const fixture = {
  id: 0,
  kind: 1,
  name: "Fixture",
  children: [
    {
      id: 1,
      kind: 64,
      name: "connect",
      sources: [
        {
          fileName: "/home/private/source.ts",
          url: "https://github.com/luxonis/depthai-web-viewer/blob/main/source.ts",
        },
      ],
      signatures: [
        {
          id: 2,
          kind: 4096,
          name: "connect",
          parameters: [
            {
              id: 3,
              name: "options",
              type: { type: "reference", name: "Options", target: 4 },
              comment: summary("Connection options."),
            },
          ],
          type: { type: "intrinsic", name: "void" },
          comment: {
            summary: [
              { kind: "text", text: "Connect using " },
              { kind: "inline-tag", tag: "@link", text: "Options", target: 4 },
            ],
            blockTags: [
              {
                tag: "@example",
                content: [{ kind: "code", text: "```typescript\nconnect({ retries: 2 });\n```" }],
              },
              {
                tag: "@throws",
                content: [{ kind: "text", text: "ConnectionError when unavailable." }],
              },
              { tag: "@deprecated", content: [{ kind: "text", text: "Use another connection." }] },
              { tag: "@returns", content: [{ kind: "text", text: "No return value." }] },
            ],
          },
        },
        {
          id: 7,
          name: "connect",
          parameters: [],
          type: { type: "intrinsic", name: "boolean" },
          comment: summary("Second overload."),
        },
      ],
    },
    {
      id: 4,
      kind: 256,
      name: "Options",
      children: [
        {
          id: 5,
          kind: 1024,
          name: "retries",
          type: { type: "intrinsic", name: "number" },
          defaultValue: "2",
          comment: summary("Retry count."),
        },
        {
          id: 6,
          name: "nested",
          type: {
            type: "reflection",
            declaration: {
              id: 8,
              name: "__type",
              children: [
                {
                  id: 9,
                  name: "enabled",
                  type: { type: "intrinsic", name: "boolean" },
                  comment: summary("Enable the nested option."),
                },
              ],
            },
          },
        },
      ],
    },
    { id: 10, name: "Hidden", flags: { isPrivate: true } },
  ],
};

async function withArtifacts(libraries, run) {
  const root = await mkdtemp(path.join(os.tmpdir(), "frontend-references-"));
  try {
    const content = path.join(root, "content");
    const artifacts = path.join(root, "artifacts");
    const schemas = path.join(artifacts, "library-cache/schemas/depthai-viewer/4.2.0");
    await mkdir(schemas, { recursive: true });
    await writeFile(path.join(artifacts, "release.json"), JSON.stringify({ versions: ["4.2.0"] }));
    for (const library of libraries)
      await writeFile(path.join(schemas, `${library}.json`), JSON.stringify(fixture));
    const generate = () =>
      spawnSync(process.execPath, [generator], {
        env: { ...process.env, DOCS_CONTENT_DIR: content, FRONTEND_ARTIFACTS_DIR: artifacts },
        encoding: "utf8",
      });
    await run({ content, generate });
  } finally {
    await rm(root, { recursive: true, force: true });
  }
}

test("missing indexed artifacts leave existing reference content untouched", () =>
  withArtifacts(["depthai-viewer-common"], async ({ content, generate }) => {
    const reference = referenceDir(content, "depthai-viewer-common");
    await mkdir(reference, { recursive: true });
    await writeFile(path.join(reference, "_index.mdoc"), "Existing reference");
    const result = generate();
    assert.notEqual(result.status, 0);
    assert.match(result.stderr, /depthai-pipeline-lib\.json/);
    assert.equal(await readFile(path.join(reference, "_index.mdoc"), "utf8"), "Existing reference");
  }));

test("verified artifacts regenerate both reference trees and the release snapshot", () =>
  withArtifacts(
    ["depthai-viewer-common", "depthai-pipeline-lib"],
    async ({ content, generate }) => {
      const result = generate();
      assert.equal(result.status, 0, result.stderr);
      for (const library of ["depthai-viewer-common", "depthai-pipeline-lib"]) {
        const reference = referenceDir(content, library);
        assert.deepEqual((await readdir(reference)).sort(), [
          "_data.toml",
          "_index.mdoc",
          "connect.mdoc",
          "options.mdoc",
        ]);
        const page = await readFile(path.join(reference, "connect.mdoc"), "utf8");
        assert.ok(page.includes(`{% library-context library="${library}" %}`));
        assert.ok(page.includes('{% sdk-reference only=["connect"] %}'));
        assert.ok(page.includes('{% id="api-connect" %}'));
        assert.ok(!page.includes("/home/private"));
      }
      assert.deepEqual(
        JSON.parse(
          await readFile(path.join(content, "config/frontend-libraries-release.json"), "utf8"),
        ),
        { versions: ["4.2.0"] },
      );
    },
  ));
