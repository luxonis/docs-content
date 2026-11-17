"""Resolve the DepthAI versions the snippet check runs against.

- release: latest `depthai` on PyPI, C++ from depthai-core tag `v<version>`.
- develop: newest commit on depthai-core `develop` that has a snapshot wheel
  (wheels are not built for every commit). C++ uses the same commit, so both
  languages are checked against the same code.

Prints `key=value` lines suitable for `$GITHUB_OUTPUT`.

Usage: python -m tools.snippet_check.resolve [--max-commits 200]
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import tempfile
import urllib.request

CORE_REPO = "https://github.com/luxonis/depthai-core"
SNAPSHOT_INDEX = "https://artifacts.luxonis.com/artifactory/luxonis-python-snapshot-local/"
PYPI_JSON = "https://pypi.org/pypi/depthai/json"


def _get(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "docs-snippet-check"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        return resp.read().decode()


def latest_release() -> str:
    return json.loads(_get(PYPI_JSON))["info"]["version"]


def develop_commits(max_commits: int) -> list[str]:
    with tempfile.TemporaryDirectory(prefix="core-log-") as tmp:
        subprocess.run(
            ["git", "clone", "--quiet", "--bare", "--filter=tree:0", "--single-branch",
             "--branch", "develop", f"--depth={max_commits}", CORE_REPO, tmp],
            check=True,
        )
        out = subprocess.run(
            ["git", "-C", tmp, "rev-list", "--first-parent", f"-n{max_commits}", "develop"],
            check=True, capture_output=True, text=True,
        ).stdout
    return out.split()


def snapshot_versions() -> dict[str, str]:
    """Map commit SHA -> wheel version for snapshot wheels that have a Linux x86_64 build."""
    html = _get(SNAPSHOT_INDEX + "depthai/")
    return {sha: f"{base}+{sha}" for base, sha in re.findall(r"depthai-([0-9.]+\.dev\d+)\+([0-9a-f]{40})-[^\"<#]*manylinux[^\"<#]*x86_64\.whl", html)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--max-commits", type=int, default=200)
    args = parser.parse_args()

    release = latest_release()
    versions = snapshot_versions()
    commits = develop_commits(args.max_commits)
    for behind, sha in enumerate(commits):
        if sha in versions:
            break
    else:
        raise SystemExit(f"No snapshot wheel for the last {args.max_commits} develop commits")

    print(f"release_version={release}")
    print(f"release_ref=v{release}")
    print(f"develop_version={versions[sha]}")
    print(f"develop_sha={sha}")
    print(f"develop_head={commits[0]}")
    print(f"develop_behind={behind}")
    print(f"snapshot_index={SNAPSHOT_INDEX}")


if __name__ == "__main__":
    main()
