"""Combine snippet check results into one Markdown report and update the rolling issue.

The report has two sections:

- "Broken by depthai-core develop": findings on develop that do not exist on
  the release. These are API changes on develop that the docs will have to
  follow when the next release ships.
- "Broken against the latest release": everything that fails on the release,
  i.e. docs that are wrong for users today. Findings that pass on develop are
  marked, they usually document an API that is not released yet.

Usage:
  python -m tools.snippet_check.report --results results/ --out report.md \
      [--update-issue] [--develop-behind N]
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import html
import json
import os
import re
import subprocess
from collections import defaultdict
from pathlib import Path

from .common import Finding, Result

CORE_URL = "https://github.com/luxonis/depthai-core"
ISSUE_TITLE = "Docs snippet check: code snippets out of sync with DepthAI"
ISSUE_LABEL = "docs-snippets"
# Hidden state carried from one report to the next in the issue body.
MARKER = "<!-- snippet-check"
STATE = re.compile(r"<!-- snippet-check develop-sha=([0-9a-f]*) new-develop=([0-9a-f]*) -->")
MAX_BODY = 60000  # GitHub issue bodies are limited to 65536 characters.


def load_results(results_dir: Path) -> dict[tuple[str, str], Result]:
    results = {}
    for path in sorted(results_dir.rglob("*.json")):
        result = Result.load(path)
        results[(result.target, result.lang)] = result
    return results


def _short(sha: str) -> str:
    return sha[:9] if sha else "?"


def _finding_line(f: Finding, blob_url: str, note: str = "") -> str:
    loc = f"[{f.file}:{f.line}]({blob_url}/{f.file}#L{f.line})"
    code = f"<br>`{f.code_line}`" if f.code_line and "`" not in f.code_line else ""
    note = f" _{note}_" if note else ""
    # <code> with HTML escaping: messages contain `<T>`, `*` and `__init__`,
    # which raw Markdown would strip or turn into emphasis.
    message = html.escape(f.message).replace("|", "&#124;")
    return f"- {loc} **{f.lang}/{f.check}**: <code>{message}</code>{note}{code}"


def _section(title: str, findings: list[tuple[Finding, str]], blob_url: str, empty: str) -> list[str]:
    lines = [f"### {title} ({len(findings)})", ""]
    if not findings:
        return lines + [empty, ""]
    by_file: dict[str, list[tuple[Finding, str]]] = defaultdict(list)
    for f, note in findings:
        by_file[f.file].append((f, note))
    for file in sorted(by_file):
        lines.append(f"<details><summary><code>{file}</code> ({len(by_file[file])})</summary>")
        lines.append("")
        lines.extend(_finding_line(f, blob_url, note) for f, note in sorted(by_file[file], key=lambda x: x[0].line))
        lines.extend(["", "</details>", ""])
    return lines


def build_report(
    results: dict[tuple[str, str], Result],
    blob_url: str,
    docs_sha: str,
    previous_develop_sha: str,
    develop_behind: str,
    run_url: str,
) -> tuple[str, str]:
    """Return the report body and a fingerprint of the "broken by develop" findings."""
    langs = ("python", "cpp")
    develop_sha = next((r.core_sha for (t, _), r in results.items() if t == "develop" and r.core_sha), "")

    lines = [

        f"## Docs snippet check, {dt.date.today().isoformat()}",
        "",
        "Weekly static check of the inline Python and C++ snippets in the docs against DepthAI. "
        "Python: syntax, `dai.*` symbols on the installed wheel and pyright with the bundled stubs. "
        "C++: `-fsyntax-only` against the depthai-core headers. Nothing runs on a device.",
        "",
        f"Docs: `{_short(docs_sha)}`" + (f" · [workflow run]({run_url})" if run_url else ""),
        "",
        "| Target | DepthAI | Python snippets | C++ snippets |",
        "|---|---|---|---|",
    ]
    for target in ("release", "develop"):
        version = next((r.depthai_version for (t, _), r in results.items() if t == target and r.depthai_version), "?")
        if target == "develop" and develop_sha:
            behind = f", {develop_behind} commits behind `develop` HEAD" if develop_behind not in ("", "0") else ""
            version = f"[`{_short(develop_sha)}`]({CORE_URL}/commit/{develop_sha}){behind}"
        cells = []
        for lang in langs:
            r = results.get((target, lang))
            if r is None:
                cells.append("did not run")
            elif r.error:
                cells.append(f"error: {r.error}")
            else:
                cells.append(f"{r.snippets_checked} checked, {len(r.findings)} findings")
        lines.append(f"| {target} | {version} | {' | '.join(cells)} |")
    lines.append("")

    if previous_develop_sha and develop_sha and previous_develop_sha != develop_sha:
        lines += [f"depthai-core changes since the last report: "
                  f"[`{_short(previous_develop_sha)}...{_short(develop_sha)}`]"
                  f"({CORE_URL}/compare/{previous_develop_sha}...{develop_sha})", ""]

    new_on_develop: list[tuple[Finding, str]] = []
    on_release: list[tuple[Finding, str]] = []
    not_compared: list[str] = []  # languages whose release/develop diff is incomplete
    for lang in langs:
        rel, dev = results.get(("release", lang)), results.get(("develop", lang))
        rel_ok = rel is not None and not rel.error
        dev_ok = dev is not None and not dev.error
        rel_keys = {f.key() for f in rel.findings} if rel_ok else set()
        dev_keys = {f.key() for f in dev.findings} if dev_ok else set()
        if dev_ok and rel_ok:
            new_on_develop += [(f, "") for f in dev.findings if f.key() not in rel_keys]
        else:
            missing = [t for t, ok in (("release", rel_ok), ("develop", dev_ok)) if not ok]
            not_compared.append(f"{lang} ({' and '.join(missing)} check did not run)")
        if rel_ok:
            for f in rel.findings:
                note = "passes on develop (documents an unreleased API?)" if dev_ok and f.key() not in dev_keys else ""
                on_release.append((f, note))

    if not_compared:
        lines += [f"> [!WARNING]\n> Incomplete run, not compared: {', '.join(not_compared)}. "
                  "See the workflow run. The sections below only cover what ran.", ""]
    release_ran = [lang for lang in langs if (r := results.get(("release", lang))) and not r.error]
    lines += _section(
        "Broken by depthai-core develop", new_on_develop, blob_url,
        "Nothing new: every snippet that works with the release also works with develop."
        if len(not_compared) < len(langs) else "Not compared (see the warning above).",
    )
    lines += _section(
        "Broken against the latest release (wrong for users today)", on_release, blob_url,
        "All snippets pass against the latest release." if release_ran else "The release checks did not run.",
    )
    lines += [
        "---",
        "Snippets fenced with `src-url` are skipped (they are depthai-core examples). "
        "Configure exclusions in `tools/snippet_check/config.toml`; see `tools/snippet_check/README.md`.",
    ]
    keys = sorted(repr(f.key()) for f, _ in new_on_develop)
    fingerprint = hashlib.sha1("\n".join(keys).encode()).hexdigest()[:12] if keys else ""
    # Keep the previous develop SHA when develop did not run, so the next
    # report still links the full range of depthai-core changes.
    state_sha = develop_sha or previous_develop_sha
    lines.insert(0, f"{MARKER} develop-sha={state_sha} new-develop={fingerprint} -->")
    return "\n".join(lines) + "\n", fingerprint


def truncate_for_issue(body: str) -> str:
    if len(body) <= MAX_BODY:
        return body
    cut = body[:MAX_BODY].rsplit("\n", 1)[0]
    if cut.count("<details>") > cut.count("</details>"):
        cut += "\n\n</details>"
    return cut + "\n\n**Report truncated.** See the workflow run summary for the full report.\n"


def _gh(*args: str) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout


def find_issue(repo: str) -> tuple[str, str]:
    """Return (number, body) of the open rolling issue, or ("", "").

    The issue is recognised by the hidden state marker, so a human-written
    issue that happens to carry the label is never overwritten.
    """
    out = _gh("issue", "list", "--repo", repo, "--label", ISSUE_LABEL, "--state", "open",
              "--json", "number,body", "--limit", "50")
    for issue in json.loads(out):
        if issue["body"].lstrip().startswith(MARKER):
            return str(issue["number"]), issue["body"]
    return "", ""


def update_issue(repo: str, number: str, body_file: Path, notify: str) -> None:
    """Edit (or create) the rolling issue. Edits do not notify anyone, so a
    comment is added when `notify` is set."""
    if number:
        _gh("issue", "edit", number, "--repo", repo, "--body-file", str(body_file))
        print(f"Updated issue #{number}")
        if notify:
            _gh("issue", "comment", number, "--repo", repo, "--body", notify)
        return
    subprocess.run(["gh", "label", "create", ISSUE_LABEL, "--repo", repo, "--color", "C5DEF5",
                    "--description", "Docs code snippets out of sync with DepthAI"], capture_output=True)
    url = _gh("issue", "create", "--repo", repo, "--title", ISSUE_TITLE, "--label", ISSUE_LABEL,
              "--body-file", str(body_file)).strip()
    print(f"Created issue {url}")


def _annotation_message(message: str | Exception) -> str:
    if isinstance(message, subprocess.CalledProcessError) and message.stderr:
        message = message.stderr.strip() or str(message)
    return str(message).replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--results", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", "luxonis/docs-content"))
    parser.add_argument("--docs-sha", default=os.environ.get("GITHUB_SHA", ""))
    parser.add_argument("--develop-behind", default="")
    parser.add_argument("--update-issue", action="store_true", help="Create or update the rolling GitHub issue")
    parser.add_argument("--fail-on-findings", action="store_true",
                        help="Exit 1 (after reporting) when any snippet is broken or a check did not run")
    args = parser.parse_args()

    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
    blob_url = f"{server}/{args.repo}/blob/{args.docs_sha or 'main'}"
    run_url = ""
    if os.environ.get("GITHUB_RUN_ID"):
        run_url = f"{server}/{args.repo}/actions/runs/{os.environ['GITHUB_RUN_ID']}"

    results = load_results(args.results)
    number, old_body = "", ""
    issue_failed = False
    if args.update_issue:
        try:
            number, old_body = find_issue(args.repo)
        except Exception as e:
            # Don't create a second issue when the existing one could not be read.
            print(f"::error::Could not read the issue: {_annotation_message(e)}")
            issue_failed = True
    state = STATE.search(old_body)
    previous_sha, previous_fingerprint = (state.group(1), state.group(2)) if state else ("", "")
    body, fingerprint = build_report(
        results, blob_url, args.docs_sha, previous_sha, args.develop_behind, run_url,
    )
    args.out.write_text(body)
    print(f"Wrote {args.out} ({len(body)} chars)")
    # Write the run summary before updating the issue.
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(body)

    if args.update_issue and not issue_failed:
        if not results:
            raise SystemExit("No results were produced; leaving the issue unchanged.")
        issue_file = args.out.with_suffix(".issue.md")
        issue_file.write_text(truncate_for_issue(body))
        notify = ""
        if fingerprint and fingerprint != previous_fingerprint:
            notify = ("New snippet breakage on depthai-core `develop` since the last report"
                      + (f" ([workflow run]({run_url}))" if run_url else "") + ". See the issue description.")
        try:
            update_issue(args.repo, number, issue_file, notify)
        except Exception as e:
            print(f"::error::Could not update the issue: {_annotation_message(e)}")
            issue_failed = True

    if args.fail_on_findings:
        fail_on_findings(results)
    if issue_failed:
        raise SystemExit(1)


def fail_on_findings(results: dict[tuple[str, str], Result]) -> None:
    """Annotate every broken snippet line and exit 1 if anything is broken or missing."""
    expected = {(t, l) for t in ("release", "develop") for l in ("python", "cpp")}
    missing = sorted(f"{l}/{t}" for t, l in expected
                     if (t, l) not in results or results[(t, l)].error)
    seen: dict[tuple, tuple[Finding, list[str]]] = {}
    for (target, _), result in sorted(results.items()):
        for f in result.findings:
            seen.setdefault(f.key(), (f, []))[1].append(target)
    in_ci = os.environ.get("GITHUB_ACTIONS") == "true"
    for f, targets in seen.values():
        if in_ci:  # annotation on the run, pointing at the docs line
            message = _annotation_message(f.message)
            print(f"::error file={f.file},line={f.line},title=Snippet {f.lang}/{f.check} "
                  f"({' + '.join(targets)})::{message}")
        else:
            print(f"{f.file}:{f.line}: {f.lang}/{f.check} ({' + '.join(targets)}): {f.message}")
    for name in missing:
        if in_ci:
            print(f"::error title=Snippet check incomplete::{name} check did not produce a result")
        else:
            print(f"incomplete: {name} check did not produce a result")
    if seen or missing:
        raise SystemExit(f"{len(seen)} broken snippet line(s), {len(missing)} check(s) missing. "
                         "See the run summary for the report.")


if __name__ == "__main__":
    main()
