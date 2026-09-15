#!/usr/bin/env node
/**
 * Derives a "last updated" date per content file from git history.
 *
 * The naive answer — `git log -1 -- <file>` — dates a page by the last commit
 * that touched it at all, which in this repo is often a bulk edit that never
 * changed a word of prose (`Added metadescriptions (#72)` rewrote frontmatter
 * on 332 pages in one go). So we walk the commits that touched each file, newest
 * first, and take the first one that changed the file's *body* — everything
 * after the closing `---` of the frontmatter block.
 *
 * Everything runs off two git invocations regardless of repo size: one `git log`
 * to learn which commits touched which files, and one long-lived
 * `git cat-file --batch` to stream the blobs we need to compare.
 *
 * The content was migrated here from luxonis/docs, so this repo's initial commit
 * is an import rather than an edit. Files untouched since then have no real
 * history here, and dating them to the import would tell readers a page was
 * updated the day the repo was created. For those, `fallbackDates` supplies the
 * date from the old repo's history — see generate-legacy-last-updated.mjs.
 */
import { spawn } from "node:child_process";
import { createHash } from "node:crypto";

/**
 * Record separator for the `git log` stream. Emitted by git as `%x1e` rather
 * than passed as a literal byte, because `child_process.spawn` rejects control
 * bytes in arguments. It cannot occur in a commit header.
 */
const RECORD_SEPARATOR = "\u001e";

function runGit(args, { cwd = process.cwd(), maxBuffer = 256 * 1024 * 1024 } = {}) {
  return new Promise((resolve, reject) => {
    const child = spawn("git", args, { cwd, stdio: ["ignore", "pipe", "pipe"] });
    const out = [];
    const err = [];
    let size = 0;
    child.stdout.on("data", (chunk) => {
      size += chunk.length;
      if (size > maxBuffer) {
        child.kill();
        reject(new Error(`git ${args[0]} output exceeded ${maxBuffer} bytes`));
        return;
      }
      out.push(chunk);
    });
    child.stderr.on("data", (chunk) => err.push(chunk));
    child.on("error", reject);
    child.on("close", (code) => {
      if (code !== 0) {
        reject(new Error(`git ${args.join(" ")} exited ${code}: ${Buffer.concat(err).toString("utf8").trim()}`));
        return;
      }
      resolve(Buffer.concat(out).toString("utf8"));
    });
  });
}

/**
 * Body hash of a `.mdoc` blob, ignoring the frontmatter block and trailing
 * whitespace. Two revisions with the same hash differ only in frontmatter.
 */
function bodyHash(source) {
  const withoutFrontmatter = source.replace(/^---\s*\n[\s\S]*?\n---\s*\n?/, "");
  return createHash("sha1").update(withoutFrontmatter.trimEnd()).digest("hex");
}

/**
 * Streams `<rev>:<path>` requests through a single `git cat-file --batch`
 * process and returns the body hash for each. Missing objects (the file did not
 * exist at that revision) map to `null`.
 */
async function batchBodyHashes(requests, cwd) {
  const hashes = new Map();
  if (requests.length === 0) return hashes;

  const child = spawn("git", ["cat-file", "--batch"], { cwd, stdio: ["pipe", "pipe", "pipe"] });
  const stderr = [];
  child.stderr.on("data", (chunk) => stderr.push(chunk));

  const done = new Promise((resolve, reject) => {
    child.on("error", reject);
    child.on("close", (code) => {
      if (code !== 0 && hashes.size === 0) {
        reject(new Error(`git cat-file exited ${code}: ${Buffer.concat(stderr).toString("utf8").trim()}`));
        return;
      }
      resolve();
    });
  });

  // `git cat-file --batch` answers each request with a header line
  // ("<sha> <type> <size>" or "<request> missing") followed by <size> raw bytes
  // and a newline, so the stream has to be parsed by byte count, not by line.
  let pending = Buffer.alloc(0);
  let index = 0;
  child.stdout.on("data", (chunk) => {
    pending = Buffer.concat([pending, chunk]);
    for (;;) {
      const newline = pending.indexOf(0x0a);
      if (newline === -1) return;
      const header = pending.subarray(0, newline).toString("utf8");
      if (header.endsWith(" missing")) {
        hashes.set(requests[index++], null);
        pending = pending.subarray(newline + 1);
        continue;
      }
      const size = Number(header.split(" ")[2]);
      if (!Number.isFinite(size)) throw new Error(`unexpected git cat-file header: ${header}`);
      const end = newline + 1 + size;
      if (pending.length < end + 1) return; // body not fully buffered yet
      hashes.set(requests[index++], bodyHash(pending.subarray(newline + 1, end).toString("utf8")));
      pending = pending.subarray(end + 1);
    }
  });

  for (const request of requests) child.stdin.write(`${request}\n`);
  child.stdin.end();
  await done;
  return hashes;
}

/**
 * Reads history for `roots` and returns `{ [file]: 'YYYY-MM-DD' }`.
 *
 * `fallbackDates` is consulted only for files whose last body change is the
 * repository's own initial commit, i.e. content that arrived with the import and
 * has not been edited since.
 *
 * Returns an empty map — never a wrong date — when history is unavailable or
 * shallow. A shallow clone reports every file as last touched by the boundary
 * commit, which would silently stamp the whole site with one date.
 */
export async function buildLastUpdatedMap(roots, { cwd = process.cwd(), extensions = [".mdoc"], fallbackDates = {} } = {}) {
  try {
    const shallow = (await runGit(["rev-parse", "--is-shallow-repository"], { cwd })).trim();
    if (shallow === "true") {
      console.warn("last-updated: shallow git clone, skipping dates (needs fetch-depth: 0)");
      return {};
    }
  } catch (error) {
    console.warn(`last-updated: git unavailable, skipping dates (${error.message})`);
    return {};
  }

  // Merge commits produce no --name-only output by default, which is what we
  // want: squash-merged PRs land as a single commit that carries the change.
  const log = await runGit(
    ["log", "--format=%x1e%H %cI", "--name-only", "--no-renames", "--", ...roots],
    { cwd },
  );

  // Commits with no parent: this repo's import commit, which is a migration
  // artifact rather than an edit to any particular page.
  const rootCommits = new Set(
    (await runGit(["rev-list", "--max-parents=0", "HEAD"], { cwd })).split("\n").map((line) => line.trim()).filter(Boolean),
  );

  /** @type {Array<{ sha: string, date: string, files: string[] }>} newest first */
  const commits = [];
  for (const block of log.split(RECORD_SEPARATOR)) {
    if (!block.trim()) continue;
    const [headerLine, ...fileLines] = block.split("\n");
    const [sha, date] = headerLine.trim().split(" ");
    if (!sha || !date) continue;
    const files = fileLines.map((line) => line.trim()).filter((line) => extensions.some((ext) => line.endsWith(ext)));
    if (files.length > 0) commits.push({ sha, date, files });
  }

  /** file -> commits that touched it, newest first */
  const touchedBy = new Map();
  for (const commit of commits) {
    for (const file of commit.files) {
      const list = touchedBy.get(file);
      if (list) list.push(commit);
      else touchedBy.set(file, [commit]);
    }
  }

  // A file only changes at the commits that touched it, so comparing each
  // touching revision against the previous touching revision is enough — no
  // parent lookups needed.
  const requests = [];
  for (const [file, list] of touchedBy) {
    for (const commit of list) requests.push(`${commit.sha}:${file}`);
  }
  const hashes = await batchBodyHashes(requests, cwd);

  const lastUpdated = {};
  let inheritedFromLegacy = 0;
  for (const [file, list] of touchedBy) {
    let resolved = null;
    for (let i = 0; i < list.length; i++) {
      const current = hashes.get(`${list[i].sha}:${file}`);
      const previous = i + 1 < list.length ? hashes.get(`${list[i + 1].sha}:${file}`) : null;
      // `previous === null` means the file did not exist yet — that is the
      // commit that added it, and adding counts as a content change.
      if (current !== previous) {
        resolved = list[i];
        break;
      }
    }
    // Every recorded change was frontmatter-only (a file that has never had its
    // body edited since it was added): fall back to the newest touch.
    const commit = resolved ?? list[0];
    if (rootCommits.has(commit.sha) && fallbackDates[file]) {
      lastUpdated[file] = fallbackDates[file];
      inheritedFromLegacy += 1;
    } else {
      lastUpdated[file] = commit.date.slice(0, 10);
    }
  }

  if (inheritedFromLegacy > 0) {
    console.log(`last-updated: ${inheritedFromLegacy} pages unchanged since the import kept their pre-migration date`);
  }

  return lastUpdated;
}
