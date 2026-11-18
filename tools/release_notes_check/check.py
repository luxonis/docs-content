"""Check that every released version of a product has release notes in the docs.

For each product in config.toml, the released versions are compared with the
version headings on its release notes page. A release older than `grace_days`
without a heading is reported as missing; younger ones are pending. Writes a
Markdown report (also to the GitHub run summary), annotates the page on GitHub
Actions, optionally updates a rolling GitHub issue, and exits 1 when anything
is missing or a product could not be checked.

Release sources (one per product):
  github       GitHub releases of a repository (drafts and pre-releases skipped).
  latest_url   URL that returns the latest version as plain text. Only the
               latest release is checked; Last-Modified is its release date.
  probe_url    URL template with {version}. The versions that could follow the
               newest documented one are requested; any that exists (HTTP 200)
               is a release, dated by Last-Modified. For downloads that can't
               be listed.

Usage: python -m tools.release_notes_check.check [--out report.md] [--no-fail] [--update-issue]
"""

from __future__ import annotations

import argparse
import datetime as dt
import email.utils
import json
import os
import re
import subprocess
import sys
import tomllib
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = Path(__file__).with_name("config.toml")
_PRE = re.compile(r"[-.]?(rc|alpha|beta|a|b)[-.]?(\d+)$")
USER_AGENT = "docs-release-notes-check"

ISSUE_TITLE = "Release notes check: releases without release notes"
ISSUE_LABEL = "docs-release-notes"
# Hidden state carried from one run to the next in the issue body.
MARKER = "<!-- release-notes-check"
STATE = re.compile(r"<!-- release-notes-check missing=(\S*) -->")


def normalize(version: str) -> str:
    """Canonical form for comparison: 'v3.0.0-rc.4' -> '3rc4', '2.30.0' -> '2.30'."""
    v = version.strip().lower().lstrip("v")
    pre = ""
    m = _PRE.search(v)
    if m:
        kind = {"alpha": "a", "beta": "b"}.get(m.group(1), m.group(1))
        pre = f"{kind}{int(m.group(2))}"
        v = v[: m.start()]
    parts = v.split(".")
    while len(parts) > 1 and parts[-1] == "0":
        parts.pop()
    return ".".join(parts) + pre


def release_tuple(version: str) -> tuple[int, ...]:
    """Numeric release part, for comparisons (pre-release suffix ignored)."""
    v = _PRE.sub("", version.strip().lower().lstrip("v"))
    return tuple(int(p) for p in re.findall(r"\d+", v))


@dataclass
class Release:
    version: str
    tag: str
    published: dt.datetime
    url: str


# --- Release sources ----------------------------------------------------------
# Each takes (product, documented versions as written on the page) and returns
# the released versions. Network access goes through http() so tests can replace it.


def http(url: str, method: str = "GET", headers: dict | None = None) -> tuple[int, dict, bytes]:
    """Return (status, headers, body). HTTP error statuses are returned, not raised."""
    req = urllib.request.Request(url, method=method, headers={"User-Agent": USER_AGENT, **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers or {}), b""


def _last_modified(headers: dict) -> dt.datetime | None:
    value = next((v for k, v in headers.items() if k.lower() == "last-modified"), None)
    return email.utils.parsedate_to_datetime(value) if value else None


def from_github(product: dict, documented: set[str]) -> list[Release]:
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    raw, page = [], 1
    while True:
        url = f"https://api.github.com/repos/{product['github']}/releases?per_page=100&page={page}"
        status, _, body = http(url, headers=headers)
        if status != 200:
            raise RuntimeError(f"GitHub API returned HTTP {status} for {url}")
        batch = json.loads(body)
        raw += batch
        if len(batch) < 100:
            break
        page += 1
    tag_re = re.compile(product["tag"])
    out = []
    for r in raw:
        m = tag_re.match(r["tag_name"])
        if r.get("draft") or r.get("prerelease") or not m or not r.get("published_at"):
            continue
        published = dt.datetime.fromisoformat(r["published_at"].replace("Z", "+00:00"))
        out.append(Release(m.group(1), r["tag_name"], published, r["html_url"]))
    return out


def from_latest_url(product: dict, documented: set[str]) -> list[Release]:
    url = product["latest_url"]
    status, headers, body = http(url)
    if status != 200:
        raise RuntimeError(f"HTTP {status} for {url}")
    version = body.decode(errors="replace").strip()
    if not re.fullmatch(r"v?\d+(\.\d+)+\S*", version):
        raise RuntimeError(f"{url} did not return a version: {version[:80]!r}")
    published = _last_modified(headers) or dt.datetime.now(dt.timezone.utc)
    return [Release(version.lstrip("v"), version, published, product.get("release_url", url))]


def probe_candidates(version: str) -> list[str]:
    """Versions that could follow `version` (x.y.z): the next patches, the next
    minors with their first patches, and the next major."""
    x, y, z = (list(release_tuple(version)) + [0, 0, 0])[:3]
    out = [f"{x}.{y}.{z + i}" for i in range(1, 4)]
    out += [f"{x}.{y + i}.{p}" for i in range(1, 5) for p in range(0, 4)]
    out += [f"{x + 1}.0.0", f"{x + 1}.0.1", f"{x + 1}.1.0"]
    return out


def from_probe_url(product: dict, documented: set[str]) -> list[Release]:
    """Probe for releases newer than the newest documented version. Probes again
    from each release found, so several undocumented releases in a row are caught."""
    known = [v for v in documented if release_tuple(v)]
    if not known:
        raise RuntimeError("no documented version to probe from")
    found, seen, frontier = [], set(), [max(known, key=release_tuple)]
    while frontier:
        for version in probe_candidates(frontier.pop()):
            if version in seen:
                continue
            seen.add(version)
            url = product["probe_url"].format(version=version)
            status, headers, _ = http(url, method="HEAD")
            if status == 200:
                published = _last_modified(headers) or dt.datetime.now(dt.timezone.utc)
                found.append(Release(version, version, published, url))
                frontier.append(version)
            elif status not in (403, 404):  # S3-style buckets answer 403 for missing objects
                raise RuntimeError(f"HTTP {status} for {url}")
    return found


SOURCES = {"github": from_github, "latest_url": from_latest_url, "probe_url": from_probe_url}


def source_of(product: dict) -> str:
    kinds = [k for k in SOURCES if k in product]
    if len(kinds) != 1:
        raise ValueError(f"{product['name']}: set exactly one of {', '.join(SOURCES)}")
    return kinds[0]


def source_link(product: dict) -> str:
    kind = source_of(product)
    if kind == "github":
        return f"[{product['github']}](https://github.com/{product['github']}/releases)"
    if kind == "latest_url":
        return f"latest version from <{product['latest_url']}>"
    return f"downloads at `{product['probe_url']}`"


def documented_versions(product: dict) -> set[str]:
    text = (REPO_ROOT / product["page"]).read_text(encoding="utf-8")
    return set(re.findall(product["heading"], text, re.MULTILINE))


# --- Check and report ---------------------------------------------------------


def check(config: dict, now: dt.datetime, sources: dict = SOURCES) -> tuple[list, list, list, list[str]]:
    """Return (missing, pending, errors, lines of the report)."""
    grace_days = config.get("grace_days", 3)
    grace = dt.timedelta(days=grace_days)
    missing, pending, errors = [], [], []
    lines = ["## Release notes check", ""]
    for product in config["product"]:
        kind = source_of(product)
        head = f"Source: {source_link(product)} · Page: `{product['page']}`"
        documented_raw = documented_versions(product)
        documented = {normalize(v) for v in documented_raw}
        try:
            releases = sources[kind](product, documented_raw)
        except Exception as e:  # report the product as not checked, keep checking the others
            errors.append((product, str(e)))
            lines += [f"### ⚠️ {product['name']}: could not check", "", head, "", f"- Error: {e}", ""]
            continue
        minimum = release_tuple(product.get("min_version", "0"))
        releases = sorted((r for r in releases if release_tuple(r.version) >= minimum),
                          key=lambda r: (r.published, release_tuple(r.version)), reverse=True)
        ignored = {normalize(v) for v in product.get("ignore", [])}
        prod_missing, prod_pending = [], []
        for r in releases:
            key = normalize(r.version)
            if key in documented or key in ignored:
                continue
            (prod_pending if now - r.published < grace else prod_missing).append(r)
        missing += [(product, r) for r in prod_missing]
        pending += [(product, r) for r in prod_pending]

        if releases:
            latest = max(releases, key=lambda r: release_tuple(r.version)).version
        elif kind == "probe_url":  # nothing newer than the docs
            latest = max(documented_raw, key=release_tuple)
        else:
            latest = "none"
        status = "❌" if prod_missing else ("⏳" if prod_pending else "✅")
        checked = {"github": f"{len(releases)} releases checked",
                   "latest_url": "latest release checked",
                   "probe_url": "releases after the newest documented one checked"}[kind]
        lines += [f"### {status} {product['name']}: latest release `{latest}`", "", f"{head} · {checked}", ""]
        for r in prod_missing:
            days = (now - r.published).days
            lines.append(f"- **Missing** [`{r.tag}`]({r.url}), released {r.published.date()} ({days} days ago)")
        for r in prod_pending:
            lines.append(f"- Pending [`{r.tag}`]({r.url}), released {r.published.date()} "
                         f"(within the {grace_days}-day grace period)")
        if not prod_missing and not prod_pending:
            lines.append("- The docs cover every checked release.")
        lines.append("")
    return missing, pending, errors, lines


# --- Rolling issue ------------------------------------------------------------


def _gh(*args: str) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout


def find_issue(repo: str) -> tuple[str, str]:
    """Return (number, body) of the open rolling issue, or ("", "").

    Recognised by the hidden state marker, so a human-written issue that
    happens to carry the label is never touched.
    """
    out = _gh("issue", "list", "--repo", repo, "--label", ISSUE_LABEL, "--state", "open",
              "--json", "number,body", "--limit", "50")
    for issue in json.loads(out):
        if issue["body"].lstrip().startswith(MARKER):
            return str(issue["number"]), issue["body"]
    return "", ""


def missing_keys(missing: list) -> list[str]:
    """Stable identifiers of missing releases, e.g. 'Luxonis_OS@1.49'."""
    return sorted(f"{p['name'].replace(' ', '_')}@{normalize(r.version)}" for p, r in missing)


def issue_body(keys: list[str], report: str) -> str:
    return (f"{MARKER} missing={','.join(keys)} -->\n"
            "Updated weekly by `.github/workflows/cron-release-notes-check.yml` and closed automatically "
            "once the docs have release notes for every release. To leave a release out on purpose, add it "
            "to `ignore` in `tools/release_notes_check/config.toml`.\n\n" + report)


def update_issue(repo: str, missing: list, report: str, notify: list[str], run_url: str) -> None:
    """Open, update or close the rolling issue. Mentions `notify` when the issue
    is opened and whenever a release goes missing that the last run did not report."""
    number, old_body = find_issue(repo)
    keys = missing_keys(missing)
    run_link = f" ([workflow run]({run_url}))" if run_url else ""
    if not keys:
        if number:
            _gh("issue", "close", number, "--repo", repo,
                "--comment", f"The docs now have release notes for every checked release{run_link}.")
            print(f"Closed issue #{number}")
        return

    mentions = " ".join(f"@{n.lstrip('@')}" for n in notify)
    body = issue_body(keys, report)
    if number:
        state = STATE.search(old_body)
        previous = set(state.group(1).split(",")) if state and state.group(1) else set()
        _gh("issue", "edit", number, "--repo", repo, "--body", body)
        print(f"Updated issue #{number}")
        new = [k for k in keys if k not in previous]
        if new:  # edits don't notify anyone
            names = ", ".join(f"`{k.replace('_', ' ').replace('@', ' ')}`" for k in new)
            _gh("issue", "comment", number, "--repo", repo,
                "--body", f"{mentions} Newly missing release notes: {names}{run_link}.".strip())
        return
    subprocess.run(["gh", "label", "create", ISSUE_LABEL, "--repo", repo, "--color", "C5DEF5",
                    "--description", "Releases without release notes in the docs"], capture_output=True)
    if mentions:
        body += f"\ncc {mentions}\n"
    url = _gh("issue", "create", "--repo", repo, "--title", ISSUE_TITLE, "--label", ISSUE_LABEL,
              "--body", body).strip()
    print(f"Created issue {url}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, help="Write the Markdown report here")
    parser.add_argument("--no-fail", action="store_true", help="Exit 0 even if release notes are missing")
    parser.add_argument("--update-issue", action="store_true",
                        help="Open, update or close the rolling GitHub issue (CI on main only)")
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", "luxonis/docs-content"))
    args = parser.parse_args()

    with CONFIG_PATH.open("rb") as f:
        config = tomllib.load(f)
    missing, pending, errors, lines = check(config, dt.datetime.now(dt.timezone.utc))
    report = "\n".join(lines) + "\n"
    if args.out:
        args.out.write_text(report)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(report)

    in_ci = os.environ.get("GITHUB_ACTIONS") == "true"
    for product, r in missing:
        message = f"{product['name']} {r.version} (released {r.published.date()}) has no release notes"
        if in_ci:
            print(f"::error file={product['page']},title=Missing release notes::{message}")
        else:
            print(f"{product['page']}: missing: {message} ({r.url})")
    for product, r in pending:
        print(f"pending: {product['name']} {r.version} (released {r.published.date()})")
    for product, error in errors:
        print(f"{'::error title=Release notes check::' if in_ci else 'error: '}{product['name']}: {error}")
    if not missing and not errors:
        print("The docs cover every checked release" + (" (some pending)." if pending else "."))

    # If a product could not be checked, its state is unknown: leave the issue as it is.
    if args.update_issue and not errors:
        server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
        run_url = (f"{server}/{args.repo}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
                   if os.environ.get("GITHUB_RUN_ID") else "")
        update_issue(args.repo, missing, report, config.get("notify", []), run_url)
    if (missing or errors) and not args.no_fail:
        sys.exit(1)


if __name__ == "__main__":
    main()
