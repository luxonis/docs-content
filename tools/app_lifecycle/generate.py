#!/usr/bin/env python3
"""Generate flows/software-v3.oak-apps.app-lifecycle.toml from the oak-agent source.

Usage: tools/app_lifecycle/generate.py <path-to-oak-agent-repo> [--check]
  (no flag)  rewrite the flow file
  --check    do not write; exit 1 if the file is out of date (for CI)

From the code:  statuses (the `AppStatus` enum) and guarded transitions
                (the `change_status` guard table in
                libraries/agent-state/src/entity/app.rs).
Kept here:      node positions (LAYOUT), transitions that have no guard (UNGUARDED)
                and which transitions are the main lifecycle (MAIN). The other
                transitions are drawn in a lighter color, so a new transition in
                the code shows up light until it is added to MAIN.

Arrows always leave a node on its right or bottom side and enter on its left or
top side, so every handle is either an exit or an entry. For each transition the
script picks the pair of sides whose curve avoids other nodes and crosses the
fewest other arrows, using the same bezier shape React Flow draws.
"""

import math
import re
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parents[2] / "flows" / "software-v3.oak-apps.app-lifecycle.toml"
SRC = "libraries/agent-state/src/entity/app.rs"

# Node positions (x, y) of the top-left corner. A status missing here is placed
# in a spare column and reported.
LAYOUT = {
    "installing": (0, 0),
    "building": (0, 160),
    "failed": (120, 330),
    "ready": (240, 70),
    "unknown": (380, -130),
    "starting": (520, 70),
    "running": (760, 70),
    "restarting": (1000, -60),
    "stopping": (1000, 200),
    "stopped": (400, 330),
    "deleting": (240, 520),
    "deleted": (480, 520),
}
NODE_WIDTH = 110
NODE_HEIGHT = 54  # rendered height of a one-line node, used for routing only

# Transitions that `change_status` does not guard, so they are not in the table.
# Installing, Building and Unknown are also unguarded but have no single source status.
UNGUARDED = [
    ("starting", "running"),  # container process is up
    ("restarting", "running"),  # restart finished; Starting is not allowed after Restarting
    ("deleting", "deleted"),  # files removed
]

# The lifecycle a reader should follow first. Everything else (recovery from
# Unknown, aborts while starting or restarting, failed stops) is drawn lighter.
MAIN = {
    ("installing", "ready"),
    ("installing", "failed"),
    ("building", "ready"),
    ("building", "failed"),
    ("ready", "starting"),
    ("starting", "running"),
    ("running", "stopping"),
    ("running", "stopped"),  # the app exits on its own
    ("running", "restarting"),
    ("restarting", "running"),
    ("stopping", "stopped"),
    ("stopped", "starting"),
    ("ready", "deleting"),
    ("stopped", "deleting"),
    ("failed", "deleting"),
    ("deleting", "deleted"),
}
STYLE = {  # (stroke, width, zIndex)
    True: ("#64748b", 1.75, 60),
    False: ("#cbd5e1", 1.25, 40),
}

EXITS = ("right", "bottom")
ENTRIES = ("left", "top")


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
    edges = list(dict.fromkeys(edges))  # an unguarded transition may also gain a guard

    known = set(statuses)
    for edge in edges:
        for status in edge:
            if status not in known:
                sys.exit(f"Transition mentions unknown status '{status}'")
    return statuses, edges


def positions(statuses):
    pos, spare = {}, 0
    for s in statuses:
        if s not in LAYOUT:
            print(
                f"No layout for new status '{s}': placed in a spare column, edit LAYOUT in {__file__}",
                file=sys.stderr,
            )
            pos[s] = (1100, 180 * spare)
            spare += 1
        else:
            pos[s] = LAYOUT[s]
    return pos


# --- Geometry -----------------------------------------------------------------


def handle_point(p, side):
    x, y = p
    return {
        "left": (x, y + NODE_HEIGHT / 2),
        "right": (x + NODE_WIDTH, y + NODE_HEIGHT / 2),
        "top": (x + NODE_WIDTH / 2, y),
        "bottom": (x + NODE_WIDTH / 2, y + NODE_HEIGHT),
    }[side]


def _control_offset(distance, curvature=0.25):
    # React Flow's calculateControlOffset
    return 0.5 * distance if distance >= 0 else curvature * 25 * math.sqrt(-distance)


def _control(side, x1, y1, x2, y2):
    # React Flow's getControlWithCurvature
    if side == "left":
        return x1 - _control_offset(x1 - x2), y1
    if side == "right":
        return x1 + _control_offset(x2 - x1), y1
    if side == "top":
        return x1, y1 - _control_offset(y1 - y2)
    return x1, y1 + _control_offset(y2 - y1)


def curve(p_src, src_side, p_dst, dst_side, samples=48):
    """Points along the bezier React Flow draws between two handles."""
    sx, sy = handle_point(p_src, src_side)
    tx, ty = handle_point(p_dst, dst_side)
    c1 = _control(src_side, sx, sy, tx, ty)
    c2 = _control(dst_side, tx, ty, sx, sy)
    pts = []
    for i in range(samples + 1):
        t = i / samples
        u = 1 - t
        pts.append(
            (
                u**3 * sx + 3 * u * u * t * c1[0] + 3 * u * t * t * c2[0] + t**3 * tx,
                u**3 * sy + 3 * u * u * t * c1[1] + 3 * u * t * t * c2[1] + t**3 * ty,
            )
        )
    return pts


def _inside(pt, p, margin):
    return (
        p[0] - margin < pt[0] < p[0] + NODE_WIDTH + margin
        and p[1] - margin < pt[1] < p[1] + NODE_HEIGHT + margin
    )


def _segments_cross(a, b, c, d):
    def orient(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    return orient(a, b, c) * orient(a, b, d) < 0 and orient(c, d, a) * orient(c, d, b) < 0


def _crossings(pts_a, pts_b):
    xa, ya = [p[0] for p in pts_a], [p[1] for p in pts_a]
    xb, yb = [p[0] for p in pts_b], [p[1] for p in pts_b]
    if max(xa) < min(xb) or max(xb) < min(xa) or max(ya) < min(yb) or max(yb) < min(ya):
        return 0
    return sum(
        _segments_cross(pts_a[i], pts_a[i + 1], pts_b[j], pts_b[j + 1])
        for i in range(len(pts_a) - 1)
        for j in range(len(pts_b) - 1)
    )


def route(pos, edges, samples=48, passes=3):
    """Pick (exit side, entry side) for every edge.

    Cost, in order of weight: passing through a node, crossing another arrow
    (main arrows crossing each other weigh most), sharing a handle with other
    arrows, length. Main arrows are routed first so they get the cleanest paths.
    """
    chosen = {}

    def cross_weight(a, b):
        return {2: 40, 1: 15, 0: 5}[(a in MAIN) + (b in MAIN)]

    def cost(edge, sides):
        s, t = edge
        pts = curve(pos[s], sides[0], pos[t], sides[1], samples)
        total = 0.0
        for name, p in pos.items():
            inner = pts if name not in edge else pts[4:-4]
            if any(_inside(pt, p, 8 if name not in edge else -2) for pt in inner):
                total += 1000
        for other, other_sides in chosen.items():
            if other == edge:
                continue
            o_pts = curve(pos[other[0]], other_sides[0], pos[other[1]], other_sides[1], samples)
            total += cross_weight(edge, other) * _crossings(pts, o_pts)
            share = 15 if other in MAIN or edge not in MAIN else 0  # light arrows yield handles
            if other[0] == s and other_sides[0] == sides[0]:
                total += share
            if other[1] == t and other_sides[1] == sides[1]:
                total += share
        total += 0.05 * sum(math.dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1))
        return total

    options = [(e, n) for e in EXITS for n in ENTRIES]
    order = sorted(edges, key=lambda e: (e not in MAIN, math.dist(pos[e[0]], pos[e[1]])))
    for _ in range(passes):  # first pass greedy, then refine with all other edges known
        for edge in order:
            chosen[edge] = min(options, key=lambda sides: (cost(edge, sides), sides))
    return chosen


# --- Output -------------------------------------------------------------------


def render(statuses, edges) -> str:
    pos = positions(statuses)
    sides = route(pos, edges)

    ys = [p[1] for p in pos.values()]
    parts = [f"[config]\nheight = {int(max(ys) - min(ys) + NODE_HEIGHT + 160)}\n"]
    for s in statuses:
        handles = "".join(
            f'\n[[nodes.handles]]\ntype = "{kind}"\nposition = "{side}"\nid = "{s}-{side}"\n'
            for kind, group in (("source", EXITS), ("target", ENTRIES))
            for side in group
        )
        parts.append(
            f'[[nodes]]\nid = "{s}"\ntype = "custom_handles"\nposition.x = {pos[s][0]}\nposition.y = {pos[s][1]}\n'
            f'style.width = {NODE_WIDTH}\ndata.label = "{s.capitalize()}"\n{handles}'
        )
    for s, t in sorted(edges, key=lambda e: e in MAIN):  # main arrows last, drawn on top
        src_side, dst_side = sides[(s, t)]
        stroke, width, z = STYLE[(s, t) in MAIN]
        parts.append(
            f'[[edges]]\nid = "{s}__{t}"\nsource = "{s}"\nsourceHandle = "{s}-{src_side}"\n'
            f'target = "{t}"\ntargetHandle = "{t}-{dst_side}"\ntype = "default"\n'
            f'markerEnd = "arrowclosed"\nzIndex = {z}\nstyle.strokeWidth = {width}\nstyle.stroke = "{stroke}"\n'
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
