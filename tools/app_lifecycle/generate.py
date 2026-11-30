#!/usr/bin/env python3
"""Generate flows/software-v3.oak-apps.app-lifecycle.toml from the oak-agent source.

Usage: tools/app_lifecycle/generate.py <path-to-oak-agent-repo> [--check]
  (no flag)  rewrite the flow file
  --check    do not write; exit 1 if the file is out of date (for CI)

From the code:  statuses (the `AppStatus` enum) and guarded transitions
                (the `change_status` guard table in
                libraries/agent-state/src/entity/app.rs).
Kept here:      node positions (LAYOUT), transitions that have no guard (UNGUARDED)
                and the few edges whose handle sides must not be picked
                automatically (SIDES).

Each edge leaves and enters its nodes on the sides that face each other. Two
transitions between the same pair of statuses are drawn as one double-headed
arrow.
"""

import re
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parents[2] / "flows" / "software-v3.oak-apps.app-lifecycle.toml"
SRC = "libraries/agent-state/src/entity/app.rs"

# Node positions (x, y). A status missing here is placed in a spare column and reported.
LAYOUT = {
    "installing": (0, 0),
    "building": (0, 180),
    "ready": (240, 90),
    "failed": (240, 300),
    "starting": (480, 90),
    "running": (820, 90),
    "restarting": (650, -90),
    "stopped": (480, 300),
    "stopping": (820, 300),
    "deleting": (480, 480),
    "deleted": (240, 480),
    "unknown": (820, 480),
}
NODE_WIDTH = 110

# Handle sides for edges whose automatic choice would cut through another node.
# Keyed by the two statuses in alphabetical order; the value gives the side used
# on each of them, in the same order.
SIDES = {
    ("restarting", "stopped"): ("bottom", "right"),  # passes between Starting and Running
    ("restarting", "stopping"): ("bottom", "left"),  # passes between Starting and Running
    ("deleting", "failed"): ("top", "bottom"),  # keeps the Deleting left side for Deleted
    ("failed", "installing"): ("left", "right"),  # stays clear of Building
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


OPPOSITE = {"left": "right", "right": "left", "top": "bottom", "bottom": "top"}


def facing_sides(src, dst):
    """Sides of src and dst that face each other, along the axis with the larger gap."""
    dx, dy = dst[0] - src[0], dst[1] - src[1]
    if abs(dx) >= abs(dy):
        side = "right" if dx >= 0 else "left"
    else:
        side = "bottom" if dy >= 0 else "top"
    return side, OPPOSITE[side]


def positions(statuses):
    pos, spare = {}, 0
    for s in statuses:
        if s not in LAYOUT:
            print(
                f"No layout for new status '{s}': placed in a spare column, edit LAYOUT in {__file__}",
                file=sys.stderr,
            )
            pos[s] = (1000, 180 * spare)
            spare += 1
        else:
            pos[s] = LAYOUT[s]
    return pos


def render(statuses, edges) -> str:
    pos = positions(statuses)
    parts = ["[config]\nheight = 560\n"]
    for s in statuses:
        handles = "".join(
            f'\n[[nodes.handles]]\ntype = "{kind}"\nposition = "{side}"\nid = "{s}-{side}-{kind}"\n'
            for side in ("top", "right", "bottom", "left")
            for kind in ("source", "target")
        )
        parts.append(
            f'[[nodes]]\nid = "{s}"\ntype = "custom_handles"\nposition.x = {pos[s][0]}\nposition.y = {pos[s][1]}\n'
            f'style.width = {NODE_WIDTH}\ndata.label = "{s.capitalize()}"\n{handles}'
        )

    # One line per pair of statuses; a pair with transitions both ways gets two arrowheads.
    pairs = {}
    for s, t in edges:
        key = tuple(sorted((s, t)))
        if key in pairs:
            pairs[key]["both"] = True
        else:
            pairs[key] = {"edge": (s, t), "both": False}

    for key, pair in pairs.items():
        s, t = pair["edge"]
        if key in SIDES:
            first, second = SIDES[key]
            src_side, dst_side = (first, second) if key == (s, t) else (second, first)
        else:
            src_side, dst_side = facing_sides(pos[s], pos[t])
        start = 'markerStart = "arrowclosed"\n' if pair["both"] else ""
        parts.append(
            f'[[edges]]\nid = "{s}__{t}"\nsource = "{s}"\nsourceHandle = "{s}-{src_side}-source"\n'
            f'target = "{t}"\ntargetHandle = "{t}-{dst_side}-target"\ntype = "default"\n'
            f'{start}markerEnd = "arrowclosed"\nzIndex = 50\nstyle.strokeWidth = 1.5\nstyle.stroke = "#94a3b8"\n'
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
