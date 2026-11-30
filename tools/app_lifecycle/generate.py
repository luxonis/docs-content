#!/usr/bin/env python3
"""Generate flows/software-v3.oak-apps.app-lifecycle.toml from the oak-agent source.

Usage: tools/app_lifecycle/generate.py <path-to-oak-agent-repo> [--check]
  (no flag)  rewrite the flow file
  --check    do not write; exit 1 if the file is out of date (for CI)

From the code:  statuses (the `AppStatus` enum) and guarded transitions
                (the `change_status` guard table in
                libraries/agent-state/src/entity/app.rs).
Kept here:      node positions (LAYOUT) and transitions that have no guard (UNGUARDED).
"""

import re
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parents[2] / "flows" / "software-v3.oak-apps.app-lifecycle.toml"
SRC = "libraries/agent-state/src/entity/app.rs"

# Node positions (x, y). A status missing here is placed in a spare column and reported.
LAYOUT = {
    "installing": (0, 0),
    "building": (0, 130),
    "ready": (200, 65),
    "starting": (400, 65),
    "running": (600, 65),
    "restarting": (500, -80),
    "stopping": (600, 210),
    "stopped": (400, 210),
    "failed": (200, 210),
    "deleting": (200, 340),
    "deleted": (0, 340),
    "unknown": (400, 340),
}

# Transitions that `change_status` does not guard, so they are not in the table.
# Installing, Building and Unknown are also unguarded but have no single source status.
UNGUARDED = [
    ("starting", "running"),  # container process is up
    ("restarting", "running"),  # restart finished; Starting is not allowed after Restarting
    ("deleting", "deleted"),  # files removed
]


def parse(code: str):
    enum = re.search(r"pub enum AppStatus \{(.*?)\}", code, re.S)
    if not enum:
        sys.exit(f"AppStatus enum not found in {SRC}")
    statuses = [s.lower() for s in re.findall(r"^\s*(\w+),", enum.group(1), re.M)]

    table = re.search(
        r"pub fn change_status\(.*?let condition.*?= match new_status \{(.*?)\n        \};",
        code,
        re.S,
    )
    if not table:
        sys.exit(f"change_status guard table not found in {SRC}")

    edges = []
    for to, froms in re.findall(r"AppStatus::(\w+)\s*=>\s*\{?\s*Some\(\s*&\[(.*?)\]\s*\)", table.group(1), re.S):
        edges += [(f.lower(), to.lower()) for f in re.findall(r"AppStatus::(\w+)", froms)]
    edges += UNGUARDED

    known = set(statuses)
    for edge in edges:
        for status in edge:
            if status not in known:
                sys.exit(f"Transition mentions unknown status '{status}'")
    return statuses, edges


def render(statuses, edges) -> str:
    parts = ["[config]\nheight = 480\n"]
    spare = 0
    for s in statuses:
        pos = LAYOUT.get(s)
        if pos is None:
            print(
                f"No layout for new status '{s}': placed in a spare column, edit LAYOUT in {__file__}",
                file=sys.stderr,
            )
            pos = (800, 130 * spare)
            spare += 1
        parts.append(
            f'[[nodes]]\nid = "{s}"\ntype = "default"\nposition.x = {pos[0]}\nposition.y = {pos[1]}\n'
            f'sourcePosition = "right"\ntargetPosition = "left"\nstyle.width = 110\n'
            f'data.label = "{s.capitalize()}"\n'
        )
    for s, t in edges:
        parts.append(
            f'[[edges]]\nid = "{s}__{t}"\nsource = "{s}"\ntarget = "{t}"\ntype = "smoothstep"\n'
            f'markerEnd = "arrowclosed"\nzIndex = 50\nstyle.strokeWidth = 1.5\nstyle.stroke = "#94a3b8"\n'
        )
    return "\n".join(parts)


def main() -> int:
    args = sys.argv[1:]
    check = "--check" in args
    paths = [a for a in args if a != "--check"]
    if len(paths) != 1:
        sys.exit(__doc__)

    code = (Path(paths[0]) / SRC).read_text()
    statuses, edges = parse(code)
    new = render(statuses, edges)

    if check:
        old = OUT.read_text() if OUT.exists() else ""
        if old == new:
            print("Diagram is up to date.")
            return 0
        print("Diagram is out of date. Run tools/app_lifecycle/generate.py <oak-agent> and review the page text.")
        return 1

    OUT.write_text(new)
    print(f"Wrote {OUT} ({len(statuses)} nodes, {len(edges)} edges)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
