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

Every arrow gets its own attachment point on the border of a status box, so
arrows never meet in one spot. An attachment point is a tiny invisible node
carrying a single handle; the status boxes themselves have no handles, so no
dots are drawn. For each transition the script picks the pair of sides whose
curve avoids other boxes and crosses the fewest other arrows, using the same
bezier shape React Flow draws.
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
    "starting": (520, 70),
    "running": (760, 70),
    "restarting": (1000, -60),
    "stopping": (1000, 200),
    "stopped": (400, 330),
    "deleting": (240, 520),
    "deleted": (480, 520),
    "unknown": (760, 430),
}
NODE_WIDTH = 110
NODE_HEIGHT = 54  # rendered height of a one-line node, used for routing only
CONTAINER_WIDTH = 820  # approximate article column width in px, to size config.height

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
# main: (stroke, width, zIndex, arrowhead size). The arrowhead scales with the width.
STYLE = {
    True: ("#475569", 1.75, 60, 22),
    False: ("#cbd5e1", 1.25, 40, 22),
}

SIDES = ("left", "right", "top", "bottom")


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
            pos[s] = (1240, 180 * spare)
            spare += 1
        else:
            pos[s] = LAYOUT[s]
    return pos


# --- Geometry -----------------------------------------------------------------


def side_point(p, side, frac=0.5):
    """Point on a box side; frac runs top to bottom or left to right."""
    x, y = p
    return {
        "left": (x, y + NODE_HEIGHT * frac),
        "right": (x + NODE_WIDTH, y + NODE_HEIGHT * frac),
        "top": (x + NODE_WIDTH * frac, y),
        "bottom": (x + NODE_WIDTH * frac, y + NODE_HEIGHT),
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


def curve(src, src_side, dst, dst_side, samples=48):
    """Points along the bezier React Flow draws between two handle points."""
    (sx, sy), (tx, ty) = src, dst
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


def route(pos, edges, samples=16, passes=3):
    """Pick (source side, target side) for every edge.

    Cost, in order of weight: passing through a box, crossing another arrow
    (main arrows crossing each other weigh most), crowding a side with other
    arrows, length. Main arrows are routed first so they get the cleanest paths.
    """
    chosen = {}

    def cross_weight(a, b):
        return {2: 40, 1: 15, 0: 5}[(a in MAIN) + (b in MAIN)]

    def pts_of(edge, sides):
        s, t = edge
        return curve(side_point(pos[s], sides[0]), sides[0], side_point(pos[t], sides[1]), sides[1], samples)

    def cost(edge, sides):
        s, t = edge
        pts = pts_of(edge, sides)
        total = 0.0
        for name, p in pos.items():
            inner = pts if name not in edge else pts[2:-2]
            if any(_inside(pt, p, 8 if name not in edge else -2) for pt in inner):
                total += 1000
        for other, other_sides in chosen.items():
            if other == edge:
                continue
            total += cross_weight(edge, other) * _crossings(pts, pts_of(other, other_sides))
            crowd = 3 if other in MAIN or edge not in MAIN else 0  # light arrows yield sides
            for node, side in ((s, sides[0]), (t, sides[1])):
                if (other[0], other_sides[0]) == (node, side) or (other[1], other_sides[1]) == (node, side):
                    total += crowd
        total += 0.05 * sum(math.dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1))
        return total

    options = [(a, b) for a in SIDES for b in SIDES]
    order = sorted(edges, key=lambda e: (e not in MAIN, math.dist(pos[e[0]], pos[e[1]])))
    for _ in range(passes):  # first pass greedy, then refine with all other edges known
        for edge in order:
            chosen[edge] = min(options, key=lambda sides: (cost(edge, sides), sides))
    return chosen


def attachments(pos, edges):
    """Spread the arrows on each box side: {(edge, "src"|"dst"): (point, side)}.

    Arrows on one side are ordered by where their other end is, so they do not
    cross right next to the box.
    """
    sides = route(pos, edges)
    per_side = {}
    for edge, (src_side, dst_side) in sides.items():
        s, t = edge
        per_side.setdefault((s, src_side), []).append((edge, "src", t))
        per_side.setdefault((t, dst_side), []).append((edge, "dst", s))

    result = {}
    for (node, side), items in per_side.items():
        axis = 1 if side in ("left", "right") else 0
        items.sort(key=lambda it: (pos[it[2]][axis], it[0]))
        for i, (edge, end, _) in enumerate(items):
            result[(edge, end)] = (side_point(pos[node], side, (i + 1) / (len(items) + 1)), side)
    return result


# --- Output -------------------------------------------------------------------

PORT = 2  # size of the invisible attachment node


def _port_node(port_id, point, side, kind):
    px, py = point
    # place the node so its handle (the middle of `side`) lands on `point`
    dx, dy = {"left": (0, -PORT / 2), "right": (-PORT, -PORT / 2), "top": (-PORT / 2, 0), "bottom": (-PORT / 2, -PORT)}[side]
    return (
        f'[[nodes]]\nid = "{port_id}"\ntype = "custom_handles"\n'
        f"position.x = {round(px + dx, 1)}\nposition.y = {round(py + dy, 1)}\n"
        f'style.width = {PORT}\nstyle.height = {PORT}\nstyle.minWidth = 0\nstyle.minHeight = 0\n'
        f'style.padding = 0\nstyle.border = "none"\nstyle.opacity = 0\n'
        f'\n[[nodes.handles]]\ntype = "{kind}"\nposition = "{side}"\nid = "h"\n'
    )


def render(statuses, edges) -> str:
    pos = positions(statuses)
    ends = attachments(pos, edges)

    xs, ys = [p[0] for p in pos.values()], [p[1] for p in pos.values()]
    width = max(xs) - min(xs) + NODE_WIDTH
    height = max(ys) - min(ys) + NODE_HEIGHT
    # The diagram is fit to the column width; match the aspect ratio to avoid empty bands.
    parts = [f"[config]\nheight = {math.ceil(CONTAINER_WIDTH * height / width)}\n"]
    for s in statuses:
        parts.append(
            f'[[nodes]]\nid = "{s}"\ntype = "custom_handles"\nposition.x = {pos[s][0]}\nposition.y = {pos[s][1]}\n'
            f'style.width = {NODE_WIDTH}\ndata.label = "{s.capitalize()}"\n'
        )
    ordered = sorted(edges, key=lambda e: e in MAIN)  # main arrows last, drawn on top
    for s, t in ordered:
        for end, kind in (("src", "source"), ("dst", "target")):
            point, side = ends[((s, t), end)]
            parts.append(_port_node(f"{s}__{t}__{end}", point, side, kind))
    for s, t in ordered:
        stroke, width, z, head = STYLE[(s, t) in MAIN]
        parts.append(
            f'[[edges]]\nid = "{s}__{t}"\nsource = "{s}__{t}__src"\nsourceHandle = "h"\n'
            f'target = "{s}__{t}__dst"\ntargetHandle = "h"\ntype = "default"\nzIndex = {z}\n'
            f'style.strokeWidth = {width}\nstyle.stroke = "{stroke}"\n'
            f'markerEnd.type = "arrowclosed"\nmarkerEnd.width = {head}\nmarkerEnd.height = {head}\n'
            f'markerEnd.color = "{stroke}"\n'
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
    print(f"Wrote {OUT} ({len(statuses)} statuses, {len(edges)} transitions)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
