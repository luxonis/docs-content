"""Check that every released version of a product has release notes in the docs.

For each product in config.toml, the GitHub releases of its repository are
compared with the version headings on its release notes page. A release older
than `grace_days` without a heading is reported as missing; younger ones are
pending. Writes a Markdown report (also to the GitHub run summary), annotates
the page on GitHub Actions and exits 1 when anything is missing.

Usage: python -m tools.release_notes_check.check [--out report.md] [--no-fail]
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import tomllib
import urllib.request
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = Path(__file__).with_name("config.toml")
_PRE = re.compile(r"[-.]?(rc|alpha|beta|a|b)[-.]?(\d+)$")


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
    """Numeric release part, for min_version comparisons (pre-release suffix ignored)."""
    v = _PRE.sub("", version.strip().lower().lstrip("v"))
    return tuple(int(p) for p in re.findall(r"\d+", v))


@dataclass
class Release:
    version: str
    tag: str
    published: dt.datetime
    url: str


def github_releases(repo: str) -> list[dict]:
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "docs-release-notes-check"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    releases, page = [], 1
    while True:
        url = f"https://api.github.com/repos/{repo}/releases?per_page=100&page={page}"
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60) as resp:
            batch = json.load(resp)
        releases += batch
        if len(batch) < 100:
            return releases
        page += 1


def released_versions(product: dict, raw: list[dict]) -> list[Release]:
    tag_re = re.compile(product["tag"])
    minimum = release_tuple(product.get("min_version", "0"))
    out = []
    for r in raw:
        m = tag_re.match(r["tag_name"])
        if r.get("draft") or r.get("prerelease") or not m or not r.get("published_at"):
            continue
        if release_tuple(m.group(1)) < minimum:
            continue
        published = dt.datetime.fromisoformat(r["published_at"].replace("Z", "+00:00"))
        out.append(Release(m.group(1), r["tag_name"], published, r["html_url"]))
    return sorted(out, key=lambda r: r.published, reverse=True)


def documented_versions(product: dict) -> set[str]:
    text = (REPO_ROOT / product["page"]).read_text(encoding="utf-8")
    return {normalize(v) for v in re.findall(product["heading"], text, re.MULTILINE)}


def check(config: dict, now: dt.datetime, fetch=github_releases) -> tuple[list, list, list[str]]:
    """Return (missing, pending, lines of the report)."""
    grace = dt.timedelta(days=config.get("grace_days", 3))
    missing, pending = [], []
    lines = ["## Release notes check", ""]
    for product in config["product"]:
        releases = released_versions(product, fetch(product["github"]))
        documented = documented_versions(product)
        ignored = {normalize(v) for v in product.get("ignore", [])}
        latest = releases[0].version if releases else "none"
        prod_missing, prod_pending = [], []
        for r in releases:
            key = normalize(r.version)
            if key in documented or key in ignored:
                continue
            (prod_pending if now - r.published < grace else prod_missing).append(r)
        missing += [(product, r) for r in prod_missing]
        pending += [(product, r) for r in prod_pending]

        status = "❌" if prod_missing else ("⏳" if prod_pending else "✅")
        lines.append(f"### {status} {product['name']}: latest release `{latest}`")
        lines.append("")
        lines.append(f"Source: [{product['github']}](https://github.com/{product['github']}/releases) · "
                     f"Page: `{product['page']}` · {len(releases)} releases checked")
        lines.append("")
        for r in prod_missing:
            days = (now - r.published).days
            lines.append(f"- **Missing** [`{r.tag}`]({r.url}), released {r.published.date()} ({days} days ago)")
        for r in prod_pending:
            lines.append(f"- Pending [`{r.tag}`]({r.url}), released {r.published.date()} (within the "
                         f"{config.get('grace_days', 3)}-day grace period)")
        if not prod_missing and not prod_pending:
            lines.append("- Every release has release notes.")
        lines.append("")
    return missing, pending, lines


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, help="Write the Markdown report here")
    parser.add_argument("--no-fail", action="store_true", help="Exit 0 even if release notes are missing")
    args = parser.parse_args()

    with CONFIG_PATH.open("rb") as f:
        config = tomllib.load(f)
    missing, pending, lines = check(config, dt.datetime.now(dt.timezone.utc))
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
    if not missing:
        print("All releases have release notes" + (" (some pending)." if pending else "."))
    if missing and not args.no_fail:
        sys.exit(1)


if __name__ == "__main__":
    main()
