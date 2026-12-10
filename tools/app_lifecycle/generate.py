#!/usr/bin/env python3
"""Generate flows/software-v3.oak-apps.app-lifecycle.toml from the oak-agent source.

Usage: tools/app_lifecycle/generate.py <path-to-oak-agent-repo> [--check]
       tools/app_lifecycle/generate.py --unguarded
  (no flag)    rewrite the flow file
  --check      do not write; exit 1 if the file is out of date (for CI)
  --unguarded  print the hand-kept transitions (UNGUARDED) as a Markdown list

What comes from where
---------------------
From the code:  statuses (the `AppStatus` enum) and guarded transitions (the
                `change_status` guard table in libraries/agent-state/src/entity/app.rs).
Kept here:      box positions (LAYOUT), transitions that have no guard (UNGUARDED)
                and which transitions are the main lifecycle (MAIN). Other
                transitions are drawn in a lighter color, so a transition that is
                new in the code shows up light until someone adds it to MAIN.

How the drawing works
---------------------
The page renders the flow with React Flow (@xyflow/react v12) through the
docs-runtime Flow component. That component's source is private, but its
compiled code on the public site shows what the TOML may contain:
  - edges: `style` keeps only `stroke` and `strokeWidth`; `markerEnd` may be
    {type, width, height, color};
  - nodes: `style` is passed through as inline CSS; handles take only
    id/type/position (no offset along a side);
  - `config.height` is a minimum height and the diagram is fit to the width.

Several handles on the same side would all sit in the middle of it, so instead
every arrow end gets its own tiny invisible node (opacity 0) placed on the box
border, carrying a single handle. The status boxes have no handles at all, so no
dots are drawn and no two arrows meet in one spot.

Routing pipeline (attachments()):
  1. route()     pick (source side, target side) per arrow, greedily, as if every
                 arrow started in the middle of a side;
  2. _refine()   re-pick sides with the real, spread-out attachment points; also
                 move the two arrows of a two-way pair together;
  3. ordering    try every order of the points on each shared side.
Every step minimizes the same cost (see "Scoring"), computed on the exact cubic
bezier React Flow draws ("default" edge type), so the preview math matches the
page. Crossings dominate the cost: the reviewer prefers a curvier arrow to an
extra crossing.

Tuning: render candidates with a throwaway previewer that imports this module
(curve(), attachments()) and draws a PNG; the docs PR preview shows the real one.
"""

import itertools
import math
import re
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parents[2] / "flows" / "software-v3.oak-apps.app-lifecycle.toml"
SRC = "libraries/agent-state/src/entity/app.rs"

# --- Hand-kept input ------------------------------------------------------------

# Box positions (x, y) of the top-left corner. A status missing here is placed in
# a spare column and reported. The main path reads left to right along the
# Ready -> Starting row and then down. Things that were tuned against each other:
#   - Running is lower than Starting so Starting -> Stopping can arc over it
#     instead of crossing the arrows around Running.
#   - Restarting sits right below Running, inside the Running/Stopping/Stopped
#     loop, so Running <-> Restarting is a straight vertical pair and
#     Restarting -> Stopped stays short.
#   - Unknown sits below and left of Restarting, so its arrows reach Stopped
#     and Running from below: under Restarting, Unknown -> Running would have to
#     bend around it; far right, Unknown -> Stopped would enter sideways.
#     Its exact spot is sensitive: at (660, 640) its two top arrows cross, and
#     at (640, 620) Starting -> Stopping flips to a hook off Starting's top.
#   - Stopping is about level with Stopped: higher up, Stopping -> Stopped hooks
#     into Stopped's side with a skewed arrowhead. Stopped sits up and left of
#     the gap under Restarting, so the arrows into it do not crowd together.
#   - Deleted is right below Deleting, leaving Deleting's right side free for
#     the arrow from Unknown.
#   - Failed sits under the gap between Building and Ready, so Failed -> Ready
#     runs up almost straight and Building -> Failed enters its left side,
#     instead of three arrows sharing Failed's top.
LAYOUT = {
    "installing": (0, 150),
    "building": (0, 310),
    "failed": (200, 480),
    "ready": (240, 70),
    "starting": (520, 70),
    "running": (820, 200),
    "restarting": (820, 360),
    "stopping": (1180, 440),
    "stopped": (500, 430),
    "deleting": (360, 600),
    "deleted": (360, 720),
    "unknown": (640, 610),
}
NODE_WIDTH = 110
NODE_HEIGHT = 54  # rendered height of a one-line box (measured from a screenshot), used for routing only
CONTAINER_WIDTH = 820  # approximate article column width in px, to size config.height

# Transitions that `change_status` does not guard, so they are not in the table.
# Installing, Building and Unknown are also unguarded but have no single source status.
# The code cannot tell whether these still happen, so `--unguarded` lists them
# with the reason below for a review by hand (the CI job puts it in its PR).
UNGUARDED = {
    ("starting", "running"): "the container process is up",
    ("restarting", "running"): "the restart finished (Starting is not allowed after Restarting)",
    ("deleting", "deleted"): "the files are removed",
    ("failed", "ready"): (
        "an update is committed: `change_update_status` sets the status directly, "
        "bypassing `change_status`, since the new container is a complete build"
    ),
}

# The lifecycle a reader should follow first. Everything else (failed installs
# and builds, recovery from Unknown or Failed, aborts while starting or
# restarting, failed stops and deletes) is drawn lighter.
MAIN = {
    ("installing", "ready"),
    ("building", "ready"),
    ("ready", "starting"),
    ("starting", "running"),
    ("running", "stopping"),
    ("running", "stopped"),  # the app exits on its own
    ("running", "restarting"),
    ("restarting", "running"),
    ("restarting", "stopped"),  # the relaunch failed and the restart policy gives up
    ("stopping", "stopped"),
    ("stopped", "starting"),
    ("ready", "deleting"),
    ("stopped", "deleting"),
    ("failed", "deleting"),
    ("deleting", "deleted"),
}

# Edge look, keyed by "is main": (stroke, line width, zIndex). Main arrows are
# drawn on top. React Flow scales the arrowhead with the line width, so the
# marker size is ARROWHEAD / width to keep every arrowhead the same size.
STYLE = {
    True: ("#475569", 1.75, 60),
    False: ("#cbd5e1", 1.25, 40),
}
ARROWHEAD = 26  # marker size times line width

SIDES = ("left", "right", "top", "bottom")
INWARD = {"left": (1, 0), "right": (-1, 0), "top": (0, 1), "bottom": (0, -1)}  # direction into the box

# --- Scoring weights ----------------------------------------------------------------
# Rough order of importance: box hit >> crossing > arrowhead angle > sharp turn /
# S-shape / facing > closeness > length. Changing one weight can flip several
# routes; re-render the preview after any change.

W_BOX_HIT = 5000  # arrow passes through a box that is not one of its ends
W_CROSS = {2: 400, 1: 250, 0: 150}  # per crossing, keyed by how many of the two arrows are main
W_APPROACH = 300  # last ~45 units not heading into the box (skewed arrowhead)
W_KINK = 2000  # line meeting its arrowhead at an angle within the last ~25 units ...
KINK_OK = 0.2  # ... beyond this misalignment (1 - cos, 0.2 is about 37 degrees); below it looks fine
W_DEPART = 300  # first ~25 units not leaving the box (curve hugs the edge it starts from)
W_COUNTER_TURN = 60  # per radian turned against the main bend (S-shapes)
W_SHARP = 1000  # bending energy: tight hooks cost far more than wide arcs
W_FACING = 100  # leaving/entering on a side that faces away from the other box
W_CLOSE = 25  # per sample point running within 20 units of another arrow
PAIR_GAP = 16  # ... or within this many units, for the two arrows of a two-way pair
W_LENGTH = 0.05  # per unit of length, a tie breaker
W_UNMIRRORED_PAIR = 100  # two-way pair not using the same two sides
W_ROUTE_SHARE = 3  # route() only: sharing a side midpoint with an earlier arrow

# --- Parsing the agent code -----------------------------------------------------------


def parse(code: str):
    """Return (statuses, transitions) from app.rs. Statuses are lowercase."""
    enum = re.search(r"pub enum AppStatus \{(.*?)\}", code, re.S)
    if not enum:
        sys.exit(f"AppStatus enum not found in {SRC}")
    statuses = [s.lower() for s in re.findall(r"^\s*(\w+),", enum.group(1), re.M)]

    # The guard table is `let condition = match new_status { Target => Some(&[sources]), ... };`
    table = re.search(
        r"pub fn change_status\(.*?let condition.*?= match new_status \{(.*?)\n        \};",
        code,
        re.S,
    )
    if not table:
        sys.exit(f"change_status guard table not found in {SRC}")

    edges = []
    # Arms may be wrapped in braces (`X => { Some(&[...]) }`), hence the optional `\{`.
    for to, froms in re.findall(r"AppStatus::(\w+)\s*=>\s*\{?\s*Some\(\s*&\[(.*?)\]\s*\)", table.group(1), re.S):
        edges += [(f.lower(), to.lower()) for f in re.findall(r"AppStatus::(\w+)", froms)]
    edges += list(UNGUARDED)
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


# --- Geometry -------------------------------------------------------------------------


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
    # React Flow's calculateControlOffset: half the distance when the target lies
    # ahead of the handle, a short sqrt-based hook when it lies behind it.
    return 0.5 * distance if distance >= 0 else curvature * 25 * math.sqrt(-distance)


def _control(side, x1, y1, x2, y2):
    # React Flow's getControlWithCurvature: the control point sticks out of the
    # handle perpendicular to its side.
    if side == "left":
        return x1 - _control_offset(x1 - x2), y1
    if side == "right":
        return x1 + _control_offset(x2 - x1), y1
    if side == "top":
        return x1, y1 - _control_offset(y1 - y2)
    return x1, y1 + _control_offset(y2 - y1)


def curve(src, src_side, dst, dst_side, samples=48):
    """Points along the cubic bezier React Flow draws between two handle points."""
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
    """Is `pt` inside the box at `p`, grown by `margin` on every side?"""
    return (
        p[0] - margin < pt[0] < p[0] + NODE_WIDTH + margin
        and p[1] - margin < pt[1] < p[1] + NODE_HEIGHT + margin
    )


def _segments_cross(a, b, c, d):
    def orient(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    return orient(a, b, c) * orient(a, b, d) < 0 and orient(c, d, a) * orient(c, d, b) < 0


def _crossings(pts_a, pts_b):
    """Number of times two polylines cross (bounding-box check first, it is the hot path)."""
    xa, ya = [p[0] for p in pts_a], [p[1] for p in pts_a]
    xb, yb = [p[0] for p in pts_b], [p[1] for p in pts_b]
    if max(xa) < min(xb) or max(xb) < min(xa) or max(ya) < min(yb) or max(yb) < min(ya):
        return 0
    return sum(
        _segments_cross(pts_a[i], pts_a[i + 1], pts_b[j], pts_b[j + 1])
        for i in range(len(pts_a) - 1)
        for j in range(len(pts_b) - 1)
    )


# --- Scoring --------------------------------------------------------------------------
# Single-arrow terms feed _edge_cost(); terms between two arrows feed _pair_cost().
# Single-arrow terms need a fine curve (48 samples): at 12 samples a curve can skip
# over a box corner and a tight hook looks mild. Pair terms are quadratic in the
# number of samples, so the search computes them on a coarse curve.


def _cross_weight(a, b):
    return W_CROSS[(a in MAIN) + (b in MAIN)]


def _approach(pts, side, reach=45):
    """How straight the arrow enters `side` over its last `reach` units: 1 straight, -1 backwards."""
    end = pts[-1]
    start = next((p for p in reversed(pts[:-1]) if math.dist(p, end) >= reach), pts[0])
    length = math.dist(start, end) or 1
    nx, ny = INWARD[side]
    return ((end[0] - start[0]) * nx + (end[1] - start[1]) * ny) / length


def _entry_kink(pts, side, reach=25):
    """Worst misalignment (1 - cos) of the last `reach` units with the side's inward direction.

    The arrowhead always points straight into the side, so a curve that still
    turns within its last few units meets the head at a visible angle. _approach()
    alone misses this: averaged over 45 units such a curve still looks straight.
    """
    nx, ny = INWARD[side]
    worst, run = 0.0, 0.0
    for a, b in zip(reversed(pts[:-1]), reversed(pts[1:])):
        length = math.dist(a, b)
        if length:
            worst = max(worst, 1 - ((b[0] - a[0]) * nx + (b[1] - a[1]) * ny) / length)
        run += length
        if run >= reach:
            break
    return worst


def _counter_turn(pts):
    """How much an arrow turns against its main bending direction, in radians.

    An arrow that bends one way only scores 0; an S-shaped arrow scores the
    smaller of its two turns.
    """
    left = right = 0.0
    headings = [math.atan2(b[1] - a[1], b[0] - a[0]) for a, b in zip(pts, pts[1:]) if a != b]
    for h1, h2 in zip(headings, headings[1:]):
        turn = (h2 - h1 + math.pi) % (2 * math.pi) - math.pi
        if turn > 0:
            left += turn
        else:
            right -= turn
    return min(left, right)


def _sharpness(pts):
    """Bending energy: sum of turn^2 / length. A tight hook costs far more than a
    wide arc that turns by the same angle."""
    total = 0.0
    for a, b, c in zip(pts, pts[1:], pts[2:]):
        l1, l2 = math.dist(a, b), math.dist(b, c)
        if not l1 or not l2:
            continue
        turn = (math.atan2(c[1] - b[1], c[0] - b[0]) - math.atan2(b[1] - a[1], b[0] - a[0]) + math.pi) % (
            2 * math.pi
        ) - math.pi
        total += turn * turn / ((l1 + l2) / 2)
    return total


def _edge_cost(pos, edge, pts, sides):
    """Cost of one arrow on its own (see the weights for what each term means)."""
    total = 0.0
    for name, p in pos.items():
        # Near its own boxes the curve starts/ends on the border, so skip its ends there.
        inner = pts if name not in edge else pts[2:-2]
        if any(_inside(pt, p, 8 if name not in edge else -2) for pt in inner):
            total += W_BOX_HIT
    total += W_APPROACH * (1 - _approach(pts, sides[1]))
    total += W_KINK * max(0.0, _entry_kink(pts, sides[1]) - KINK_OK)
    # Reversed, _approach() measures how straight the arrow leaves its source side.
    total += W_DEPART * (1 - _approach(pts[::-1], sides[0], reach=25))
    total += W_COUNTER_TURN * _counter_turn(pts)
    total += W_SHARP * _sharpness(pts)
    # Facing: the source side should point toward the target box, the target side toward the source.
    s, t = (pos[n] for n in edge)
    dx, dy = t[0] - s[0], t[1] - s[1]
    norm = math.hypot(dx, dy) or 1
    for side, sign in ((sides[0], -1), (sides[1], 1)):  # outward normal at the source, inward at the target
        nx, ny = INWARD[side]
        total += W_FACING * (1 - sign * (nx * dx + ny * dy) / norm)
    total += W_LENGTH * sum(math.dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1))
    return total


def _closeness(pts_a, pts_b, gap=20, skip=15):
    """Points of one arrow running within `gap` of the other, ignoring both arrows' ends
    (arrows sharing a box legitimately start or end close to each other)."""
    ends = (pts_a[0], pts_a[-1], pts_b[0], pts_b[-1])
    fa = [p for p in pts_a if all(math.dist(p, e) >= skip for e in ends)]
    fb = [q for q in pts_b if all(math.dist(q, e) >= skip for e in ends)]
    if not fa or not fb:
        return 0
    if (
        max(p[0] for p in fa) + gap < min(q[0] for q in fb)
        or max(q[0] for q in fb) + gap < min(p[0] for p in fa)
        or max(p[1] for p in fa) + gap < min(q[1] for q in fb)
        or max(q[1] for q in fb) + gap < min(p[1] for p in fa)
    ):
        return 0
    return sum(1 for p in fa if any(math.dist(p, q) < gap for q in fb))


def _pair_cost(a, pts_a, b, pts_b):
    """Cost between two arrows: crossings first, then running too close to each other.

    The two arrows of a two-way pair are meant to run side by side, so for them
    only a tighter gap counts as "too close".
    """
    close = W_CLOSE * _closeness(pts_a, pts_b, gap=PAIR_GAP if b == a[::-1] else 20)
    return _cross_weight(a, b) * _crossings(pts_a, pts_b) + close


def _crowding(sides, min_gap=20):
    """Penalty for attachment points closer than `min_gap` on a side, growing fast as they squeeze.

    Two arrows on a short (54) side are fine (18 apart); three or more are not,
    while a long (110) side takes four comfortably.
    """
    counts = {}
    for (s, t), (a, b) in sides.items():
        counts[(s, a)] = counts.get((s, a), 0) + 1
        counts[(t, b)] = counts.get((t, b), 0) + 1
    total = 0.0
    for (_, side), n in counts.items():
        gap = (NODE_HEIGHT if side in ("left", "right") else NODE_WIDTH) / (n + 1)
        total += (n - 1) * max(0.0, min_gap - gap) ** 2
    return total


# --- Routing --------------------------------------------------------------------------


def route(pos, edges, samples=16, passes=3):
    """Step 1: pick (source side, target side) for every edge, with ends at side midpoints.

    Greedy: main arrows first, shortest first, each against the arrows already
    placed; later passes revisit every arrow with all others known.
    """
    chosen = {}

    def pts_of(edge, sides):
        s, t = edge
        return curve(side_point(pos[s], sides[0]), sides[0], side_point(pos[t], sides[1]), sides[1], samples)

    def cost(edge, sides):
        s, t = edge
        pts = pts_of(edge, sides)
        total = _edge_cost(pos, edge, pts, sides)
        for other, other_sides in chosen.items():
            if other == edge:
                continue
            total += _pair_cost(edge, pts, other, pts_of(other, other_sides))
            share = W_ROUTE_SHARE if other in MAIN or edge not in MAIN else 0  # light arrows yield sides
            for node, side in ((s, sides[0]), (t, sides[1])):
                if (other[0], other_sides[0]) == (node, side) or (other[1], other_sides[1]) == (node, side):
                    total += share
        return total

    options = [(a, b) for a in SIDES for b in SIDES]
    order = sorted(edges, key=lambda e: (e not in MAIN, math.dist(pos[e[0]], pos[e[1]])))
    for _ in range(passes):
        for edge in order:
            chosen[edge] = min(options, key=lambda sides: (cost(edge, sides), sides))
    return chosen


def _group(pos, sides):
    """{(node, side): [(edge, "src"|"dst", other node)]}, first guess at the order
    along each side: by where the other box is."""
    per_side = {}
    for edge, (src_side, dst_side) in sides.items():
        s, t = edge
        per_side.setdefault((s, src_side), []).append((edge, "src", t))
        per_side.setdefault((t, dst_side), []).append((edge, "dst", s))
    for (node, side), items in per_side.items():
        axis = 1 if side in ("left", "right") else 0
        items.sort(key=lambda it: (pos[it[2]][axis], it[0]))
    return per_side


def _spread(pos, sides, samples=12):
    """Curves of all edges with the arrows spread evenly along each side (first-guess order)."""
    ends = {}
    groups = _group(pos, sides)
    for (node, side), items in groups.items():
        for i, (edge, end, _) in enumerate(items):
            ends[(edge, end)] = (side_point(pos[node], side, (i + 1) / (len(items) + 1)), side)
    curves = {e: curve(*ends[(e, "src")], *ends[(e, "dst")], samples) for e in sides}

    def redraw(*es):
        for x in es:
            curves[x] = curve(*ends[(x, "src")], *ends[(x, "dst")], samples)

    # The first-guess order only looks at where the other box is, not at which
    # side the arrow reaches it on. Two arrows sharing a side can then come out
    # crossed: the two arrows of a mirrored two-way pair (same other box), or an
    # arrow arcing over a nearer box to reach a farther one. The final ordering
    # step would fix that, but scoring it crossed here would reject a good choice
    # of sides, so swap such points when that untangles them.
    for items in groups.values():
        for (e1, end1, _), (e2, end2, _) in itertools.combinations(items, 2):
            if e1 == e2:
                continue
            before = _crossings(curves[e1], curves[e2])
            if not before:
                continue
            ends[(e1, end1)], ends[(e2, end2)] = ends[(e2, end2)], ends[(e1, end1)]
            redraw(e1, e2)
            if _crossings(curves[e1], curves[e2]) >= before:
                ends[(e1, end1)], ends[(e2, end2)] = ends[(e2, end2)], ends[(e1, end1)]
                redraw(e1, e2)
    return curves


def _refine(pos, edges, sides, passes=2):
    """Step 2: re-pick sides with the arrows spread along each side.

    Local search: for each unit (one arrow, or both arrows of a two-way pair) try
    every side combination and keep the best. Only arrows on the affected sides
    are re-scored, because only their points move.
    """
    options = [(a, b) for a in SIDES for b in SIDES]

    def local(trial, focus):
        fine = _spread(pos, trial, 48)
        coarse = _spread(pos, trial)
        total = 0.0
        for a in focus:
            total += _edge_cost(pos, a, fine[a], trial[a])
            for b in edges:
                if b != a and (b not in focus or a < b):
                    total += _pair_cost(a, coarse[a], b, coarse[b])
            # A two-way pair reads as one connection when both arrows use the same two sides.
            rev = a[::-1]
            if rev in trial and (rev not in focus or a < rev) and trial[rev] != trial[a][::-1]:
                total += W_UNMIRRORED_PAIR
        return total + _crowding(trial)

    sides = dict(sides)
    order = sorted(edges, key=lambda e: (e not in MAIN, math.dist(pos[e[0]], pos[e[1]])))
    # Moving only one arrow of a two-way pair usually makes the pair cross, so the
    # clean pair (e.g. two parallel vertical arrows) is only reachable by moving both.
    units = [(e,) for e in order] + [(e, e[::-1]) for e in order if e[::-1] in sides and e < e[::-1]]
    for _ in range(passes):
        for unit in units:
            current = tuple(sides[e] for e in unit)
            best = (0.0, current)
            for opts in itertools.product(options, repeat=len(unit)):
                if opts == current:
                    continue
                trial = dict(sides)
                trial.update(zip(unit, opts))
                keys = {(e[i], sd[e][i]) for e in unit for sd in (sides, trial) for i in (0, 1)}
                focus = {e for sd in (sides, trial) for e, (a, b) in sd.items() if (e[0], a) in keys or (e[1], b) in keys}
                delta = local(trial, focus) - local(sides, focus)
                if delta < best[0] - 1e-6:
                    best = (delta, opts)
            sides.update(zip(unit, best[1]))
    return sides


def attachments(pos, edges):
    """Where every arrow starts and ends: {(edge, "src"|"dst"): (point, side)}.

    Runs the three routing steps; step 3 tries every order of the points on each
    shared side (sides hold at most ~4 arrows, so permutations are cheap).
    """
    sides = _refine(pos, edges, route(pos, edges))
    per_side = _group(pos, sides)

    def place(node, side, items):
        for i, (edge, end, _) in enumerate(items):
            result[(edge, end)] = (side_point(pos[node], side, (i + 1) / (len(items) + 1)), side)

    def pts_of(edge, samples=16):
        return curve(*result[(edge, "src")], *result[(edge, "dst")], samples)

    def order_cost(group):
        # Moving a point along a side changes the whole curve, so check the arrow
        # itself (box hits, arrowhead angle, sharp turns) as well as its crossings.
        touched = {it[0] for it in group}
        total = 0.0
        for a in touched:
            total += _edge_cost(pos, a, pts_of(a, 48), sides[a])
            pa = pts_of(a)
            for b in edges:
                if b != a and (b not in touched or a < b):
                    total += _pair_cost(a, pa, b, pts_of(b))
        return total

    result = {}
    for (node, side), items in per_side.items():
        place(node, side, items)
    for _ in range(2):  # a second pass, since reordering one side changes the best order on others
        for (node, side), items in sorted(per_side.items()):
            if len(items) < 2:
                continue
            best = None
            for perm in itertools.permutations(items):
                place(node, side, perm)
                score = order_cost(perm)
                if best is None or score < best[0]:
                    best = (score, perm)
            per_side[(node, side)] = list(best[1])
            place(node, side, best[1])
    return result


# --- Output ---------------------------------------------------------------------------

PORT = 2  # size of the invisible attachment node


def _port_node(port_id, point, side, kind):
    """An invisible 2x2 node whose single handle lands exactly on `point`."""
    px, py = point
    # React Flow puts a handle in the middle of its side; shift the node so that middle is `point`.
    dx, dy = {"left": (0, -PORT / 2), "right": (-PORT, -PORT / 2), "top": (-PORT / 2, 0), "bottom": (-PORT / 2, -PORT)}[side]
    return (
        f'[[nodes]]\nid = "{port_id}"\ntype = "custom_handles"\n'
        f"position.x = {round(px + dx, 1)}\nposition.y = {round(py + dy, 1)}\n"
        # Inline styles override the site's node CSS; opacity hides the node and its
        # handle dot but not the edge, which React Flow draws in a separate layer.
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
    # config.height is a minimum height and the diagram is fit to the column width:
    # match the diagram's aspect ratio to avoid empty bands above and below.
    parts = [f"[config]\nheight = {math.ceil(CONTAINER_WIDTH * height / width)}\n"]
    for s in statuses:
        # Status boxes carry no handles, so the renderer draws no dots on them.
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
        stroke, width, z = STYLE[(s, t) in MAIN]
        head = round(ARROWHEAD / width, 1)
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
    if args == ["--unguarded"]:
        for (src, dst), reason in UNGUARDED.items():
            print(f"- {src.title()} -> {dst.title()}: {reason}")
        return 0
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
