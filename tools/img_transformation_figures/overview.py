"""Figures for the ImgTransformations overview page.

Run from the repository root:
    python tools/img_transformation_figures/overview.py

The figures show a small scene (a person, a plant and a box) seen by a
4000 x 3000 sensor. Every frame, box and point is mapped with depthai.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import depthai as dai

sys.path.insert(0, str(Path(__file__).parent))
from svg import COLORS, Panel, Svg, draw_rect, fmt  # noqa: E402

OUT = Path(__file__).resolve().parents[2] / "assets/static/images/software/depthai/img-transformations"

# ---------------------------------------------------------------------------
# One camera: sensor -> preview -> NN input
# ---------------------------------------------------------------------------
INTRINSICS = [[3000, 0, 2000], [0, 3000, 1500], [0, 0, 1]]


def sensor() -> dai.ImgTransformation:
    return dai.ImgTransformation(4000, 3000, INTRINSICS)


def preview() -> dai.ImgTransformation:
    return sensor().addCrop(0, 375, 4000, 2250).addScale(0.48, 0.48)


def nn_input() -> dai.ImgTransformation:
    return preview().addRotation(20, dai.Point2f(960, 540)).addCrop(420, 0, 1080, 1080).addScale(512 / 1080, 512 / 1080)


def circle(cx, cy, r, n=28):
    return [(cx + r * math.cos(2 * math.pi * i / n), cy + r * math.sin(2 * math.pi * i / n)) for i in range(n)]


# Scene in sensor pixels: (name, fill, polygons). Only the first polygon list item names an object.
SCENE = [
    ("floor", "#e7e2d6", [[(0, 2150), (4000, 2150), (4000, 3000), (0, 3000)]]),
    ("window", "#d6e6f5", [[(2750, 500), (3550, 500), (3550, 1400), (2750, 1400)]]),
    ("plant", "#8cbf88", [circle(1250, 1500, 260), [(1130, 1700), (1370, 1700), (1330, 2150), (1170, 2150)]]),
    ("box", "#d2b48c", [[(2800, 1750), (3350, 1750), (3350, 2150), (2800, 2150)]]),
    ("person", "#f0b98a", [circle(2100, 950, 150), [(1880, 1150), (2320, 1150), (2380, 1650), (2300, 2150), (1900, 2150), (1820, 1650)]]),
]
OBJECTS = ("person", "plant", "box")


def map_points(points, to: dai.ImgTransformation):
    """Sensor pixels -> pixels of `to`."""
    out = []
    for x, y in points:
        q = to.transformPoint(dai.Point2f(x, y, False))
        out.append((q.x, q.y))
    return out


def object_box(name: str, tf: dai.ImgTransformation) -> dai.RotatedRect:
    """The axis-aligned box a detector would report for an object in frame `tf`."""
    pts = [p for poly in dict((n, ps) for n, _, ps in SCENE)[name] for p in map_points(poly, tf)]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return dai.RotatedRect(dai.Point2f((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, False), dai.Size2f(max(xs) - min(xs), max(ys) - min(ys), False), 0)


def frame(svg: Svg, tf: dai.ImgTransformation, panel: Panel, title=None, sub=None) -> None:
    """Draws the frame of `tf` with the scene, clipped to the frame."""
    w, h = tf.getSize()
    x, y = panel.p(0, 0)
    clip = f"f{len(svg.parts)}"
    svg.add(f'<clipPath id="{clip}"><rect x="{fmt(x)}" y="{fmt(y)}" width="{fmt(w * panel.scale)}" height="{fmt(h * panel.scale)}"/></clipPath>')
    svg.add(f'<g clip-path="url(#{clip})"><rect x="{fmt(x)}" y="{fmt(y)}" width="{fmt(w * panel.scale)}" height="{fmt(h * panel.scale)}" fill="#f6f4ee"/>')
    for _, fill, polys in SCENE:
        for poly in polys:
            pts = " ".join(f"{fmt(px)},{fmt(py)}" for px, py in (panel.p(*q) for q in map_points(poly, tf)))
            svg.add(f'<polygon points="{pts}" fill="{fill}"/>')
    svg.add("</g>")
    svg.add(f'<rect x="{fmt(x)}" y="{fmt(y)}" width="{fmt(w * panel.scale)}" height="{fmt(h * panel.scale)}" fill="none" stroke="{COLORS["edge"]}"/>')
    if title:
        svg.text(x, y - 10, title, "th")
    if sub:
        for i, line in enumerate(sub if isinstance(sub, list) else [sub]):
            svg.text(x, y + h * panel.scale + 18 + 15 * i, line, "ts")


def full(tf):
    w, h = tf.getSize()
    return dai.RotatedRect(dai.Point2f(w / 2, h / 2, False), dai.Size2f(w, h, False), 0)


def label(svg, panel, r: dai.RotatedRect, text):
    pts = panel.pts(r.getPoints())
    x = min(p[0] for p in pts)
    y = min(p[1] for p in pts)
    svg.text(x, y - 5, text, "tc")


def virtual_camera() -> dict:
    src, nn = sensor(), nn_input()
    svg = Svg(900, 400, "The image you receive and the virtual camera that would take it")
    frame(svg, src, Panel(20, 50, 0.07), "What the sensor sees")
    draw_rect(svg, Panel(20, 50, 0.07), nn.remapRectTo(src, full(nn)), "region", False)
    steps = ["crop to 16:9", "scale to 1920 × 1080", "turn by 20°", "crop 1080 × 1080", "scale to 512 × 512"]
    svg.text(330, 70, "Steps on the way", "th")
    for i, s in enumerate(steps):
        svg.text(330, 96 + 22 * i, f"{i + 1}. {s}", "t")
    svg.arrow(330, 220, 560, 220)
    frame(svg, nn, Panel(590, 50, 0.48), "The image you receive")
    cards = [
        (20, "Real camera", [f"4000 × 3000 px", f"HFOV {src.getHFov():.1f}°", "lens: as calibrated"]),
        (590, "Virtual camera (ImgTransformation)", [f"512 × 512 px", f"HFOV {nn.getHFov():.1f}°", "turned by 20°, same lens and position"]),
    ]
    for x, title, lines in cards:
        svg.text(x, 330, title, "th")
        for i, line in enumerate(lines):
            svg.text(x, 350 + 16 * i, line, "tm")
    svg.save(OUT / "virtual-camera.svg")
    return {"hfov sensor": src.getHFov(), "hfov nn": nn.getHFov()}


def frame_chain() -> dict:
    src, prev, nn = sensor(), preview(), nn_input()
    box = object_box("person", nn)  # what the NN reports
    head = nn.transformPoint(dai.Point2f(2100, 950, False))
    svg = Svg(900, 390, "One object box and one point in the sensor, preview and NN input frames")
    panels = [
        (src, Panel(20, 50, 0.065), "Sensor", ["4000 × 3000"]),
        (prev, Panel(330, 75, 0.135), "Preview", ["1920 × 1080", "crop to 16:9, scale 0.48"]),
        (nn, Panel(650, 50, 0.38), "NN input", ["512 × 512", "turn 20°, crop 1080 × 1080,", "scale 0.474"]),
    ]
    out = {}
    for tf, panel, name, sub in panels:
        frame(svg, tf, panel, name)
        for i, line in enumerate(sub):
            svg.text(panel.x, 272 + 15 * i, line, "ts")
        if tf is src:
            draw_rect(svg, panel, prev.remapRectTo(tf, full(prev)), "region", False)
        if tf is not nn:
            draw_rect(svg, panel, nn.remapRectTo(tf, full(nn)), "region", False)
        mapped = nn.remapRectTo(tf, box)
        draw_rect(svg, panel, mapped, "box", False)
        p = nn.remapPointTo(tf, head)
        svg.circle(*panel.p(p.x, p.y), 4, "dot")
        out[name] = (mapped.center.x, mapped.center.y, mapped.size.width, mapped.size.height, mapped.angle, p.x, p.y)
    svg.arrow(290, 150, 322, 150)
    svg.arrow(601, 150, 642, 150)
    y = 345
    svg.rect(20, y - 9, 22, 11, "box")
    svg.text(48, y, "the person's box, found in the NN input", "tm")
    svg.circle(340, y - 4, 4, "dot")
    svg.text(350, y, "the person's head", "tm")
    svg.add(f'<rect class="region" x="500" y="{y - 9}" width="22" height="11"/>')
    svg.text(528, y, "area of a later frame", "tm")
    svg.text(20, y + 24, "The box is axis-aligned in the NN input. In the preview and on the sensor it is turned by −20°, like the image.", "tm")
    svg.save(OUT / "frame-chain.svg")
    return out


def transform_to() -> dict:
    nn, prev = nn_input(), preview()
    msg = dai.ImgDetections()
    msg.setTransformation(nn)
    dets = []
    for i, name in enumerate(OBJECTS):
        r = object_box(name, nn)
        d = dai.ImgDetection()
        d.setBoundingBox(r.normalize(512, 512), 512, 512)
        d.label = i
        dets.append(d)
    msg.detections = dets
    moved = msg.transformTo(prev)

    svg = Svg(900, 370, "Detections before and after transformTo()")
    left, right = Panel(20, 50, 0.45), Panel(390, 50, 0.255)
    frame(svg, nn, left, "detections (NN input, 512 × 512)")
    frame(svg, prev, right, "previewDetections (preview, 1920 × 1080)")
    out = {}
    for name, d0, d1 in zip(OBJECTS, msg.detections, moved.detections):
        b0 = d0.getBoundingBox().denormalize(512, 512)
        b1 = d1.getBoundingBox().denormalize(1920, 1080)
        draw_rect(svg, left, b0, "box", False)
        draw_rect(svg, right, b1, "box", False)
        label(svg, left, b0, name)
        label(svg, right, b1, name)
        out[name] = (b1.center.x, b1.center.y, b1.angle)
    svg.arrow(260, 165, 382, 165)
    svg.text(321, 155, "transformTo()", "ts", "middle")
    svg.text(20, 352, "Each box, keypoint and label moves with the image. Boxes and labels drawn on the preview now line up with it.", "tm")
    svg.save(OUT / "transform-to.svg")
    return out


def align_pipeline() -> None:
    svg = Svg(900, 170, "A pipeline that aligns detections to a preview with the Align node")
    nodes = {
        "Camera": (20, 60, 120),
        "DetectionNetwork": (230, 20, 170),
        "Align": (520, 60, 150),
        "your app": (760, 60, 120),
    }
    for name, (x, y, w) in nodes.items():
        svg.add(f'<rect x="{x}" y="{y}" width="{w}" height="44" rx="8" fill="#eef3fb" stroke="{COLORS["box"]}"/>')
        svg.text(x + w / 2, y + 27, name, "th", "middle")
    svg.arrow(140, 74, 228, 42)
    svg.text(150, 46, "NN input", "ts")
    svg.arrow(400, 42, 518, 74)
    svg.text(425, 46, "→ input", "ts")
    svg.arrow(140, 92, 518, 92)
    svg.text(330, 86, "preview → inputAlignTo", "ts", "middle")
    svg.arrow(670, 82, 758, 82)
    svg.text(678, 74, "outputAligned", "ts")
    svg.text(20, 150, "Align reads the ImgTransformation of both inputs and sends the detections in the preview frame.", "tm")
    svg.save(OUT / "align-pipeline.svg")


def focus_region() -> dict:
    src, prev = sensor(), preview()
    head = object_box("person", prev)
    roi = dai.RotatedRect(dai.Point2f(head.center.x, head.center.y - head.size.height * 0.36, False), dai.Size2f(170, 170, False), 0)
    mapped = prev.invTransformRect(roi)
    sx, sy = 4000 / 1920, 3000 / 1080  # what scaling by getSourceSize() / getSize() gives
    naive = dai.RotatedRect(dai.Point2f(roi.center.x * sx, roi.center.y * sy, False), dai.Size2f(roi.size.width * sx, roi.size.height * sy, False), 0)
    svg = Svg(900, 330, "A box drawn on the preview, mapped to the sensor for auto focus and exposure")
    lp, rp = Panel(20, 60, 0.2), Panel(460, 40, 0.0875)
    frame(svg, prev, lp, "Preview, 1920 × 1080")
    draw_rect(svg, lp, roi, "box", False)
    frame(svg, src, rp, "Sensor, 4000 × 3000")
    draw_rect(svg, rp, prev.remapRectTo(src, full(prev)), "region", False)
    draw_rect(svg, rp, mapped, "box", False)
    draw_rect(svg, rp, naive, "wrong", False)
    svg.arrow(410, 160, 452, 160)
    y = 318
    svg.rect(20, y - 9, 22, 11, "box")
    svg.text(48, y, "region the overloads send", "tm")
    svg.add(f'<rect class="wrong" x="230" y="{y - 9}" width="22" height="11"/>')
    svg.text(258, y, "scaling by source size ÷ frame size (wrong)", "tm")
    svg.add(f'<rect class="region" x="560" y="{y - 9}" width="22" height="11"/>')
    svg.text(588, y, "area of the preview", "tm")
    svg.save(OUT / "focus-region.svg")
    return {"roi": (roi.center.x, roi.center.y), "sensor": (mapped.center.x, mapped.center.y, mapped.size.width, mapped.size.height),
            "naive": (naive.center.x, naive.center.y, naive.size.width, naive.size.height)}


# ---------------------------------------------------------------------------
# Two cameras
# ---------------------------------------------------------------------------
def calibrated(width, height, f, translation_cm) -> dai.ImgTransformation:
    e = dai.Extrinsics()
    e.rotationMatrix = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
    e.translation = dai.Point3f(translation_cm, 0, 0)
    e.toCameraSocket = dai.CameraBoardSocket.CAM_A
    k = [[f, 0, width / 2], [0, f, height / 2], [0, 0, 1]]
    return dai.ImgTransformation(width, height, k, dai.CameraModel.Perspective, [], e)


def cam1():
    return calibrated(1280, 800, 800, 7.5)  # 7.5 cm to the right of camera 2


def cam2():
    return calibrated(1920, 1080, 1500, 0.0)  # reference camera, CAM_A


def cross_camera() -> dict:
    a, b = cam1(), cam2()
    pixel = dai.Point2f(640, 400, False)
    depths = [300, 500, 1000]
    projected = {d: a.projectPointTo(b, pixel, d) for d in depths}
    remapped = a.remapPointTo(b, pixel)

    svg = Svg(900, 470, "Why the same pixel lands elsewhere in a second camera, depending on depth")
    # Left: top view. x is drawn 4x larger than z so the angles can be seen.
    ox, oy, zs, xs = 120, 410, 0.26, 1.04  # px per mm
    tx = lambda xmm: ox + xmm * xs  # noqa: E731
    tz = lambda zmm: oy - zmm * zs  # noqa: E731
    svg.text(20, 24, "Top view", "th")
    svg.line(tx(75), tz(0), tx(75), tz(1150), "axis")
    for x, name in ((75, "camera 1"), (0, "camera 2")):
        svg.add(f'<path d="M{fmt(tx(x) - 9)},{fmt(oy + 14)} L{fmt(tx(x) + 9)},{fmt(oy + 14)} L{fmt(tx(x))},{fmt(oy)} z" fill="{COLORS["fg"]}"/>')
        svg.text(tx(x), oy + 32, name, "ts", "middle")
    for d in depths:
        svg.line(tx(0), tz(0), tx(75), tz(d), "arrow")
        svg.circle(tx(75), tz(d), 5, "dot")
        svg.text(tx(75) + 10, tz(d) + 4, f"{fmt(d / 1000)} m away", "ts")
    svg.line(tx(0), tz(0), tx(0), tz(1150), "", f'stroke="{COLORS["fg"]}" stroke-dasharray="2 3"')
    svg.text(tx(0) - 6, tz(1130), "far away", "ts", "end")
    svg.text(20, 462, "Sideways distances are drawn 4× larger.", "ts")
    svg.text(20, 46, "Camera 1 sees all three dots on one ray.", "tm")
    svg.text(20, 62, "Camera 2 sees each one in another direction.", "tm")

    # Right: the image of camera 2
    right = Panel(400, 60, 0.25)
    svg.text(right.x, 24, "Image of camera 2 (1920 × 1080)", "th")
    svg.text(right.x, 46, "Where camera 1's center pixel (640, 400) lands", "tm")
    svg.rect(right.x, right.y, 480, 270, "frame")
    ry = right.p(0, 540)[1]
    svg.line(right.x, ry, right.x + 480, ry, "axis")
    rx, _ = right.p(remapped.x, remapped.y)
    svg.circle(rx, ry, 7, "ring")
    svg.text(rx, ry + 24, "remapPointTo()", "ts", "middle")
    svg.text(rx, ry + 38, "far away (no depth)", "ts", "middle")
    for i, d in enumerate(depths):
        x, y = right.p(projected[d].x, projected[d].y)
        svg.circle(x, y, 5, "dot")
        svg.text(x, y - 12 - 14 * (i % 2), f"{fmt(d / 1000)} m", "ts", "middle")
    svg.text(right.x + 470, ry - 50, "projectPointTo(…, depth)", "ts", "end")
    svg.save(OUT / "cross-camera-depth.svg")
    return {"remap": (remapped.x, remapped.y), **{d: (p.x, p.y) for d, p in projected.items()}}


def cross_camera_box() -> dict:
    a, b = cam1(), cam2()
    depth = 500
    # A person 0.5 m in front of camera 1, in camera 1 pixels.
    person = [circle(560, 250, 45), [(495, 305), (625, 305), (645, 450), (620, 600), (500, 600), (475, 450)]]
    xs = [x for poly in person for x, _ in poly]
    ys = [y for poly in person for _, y in poly]
    box = dai.RotatedRect(dai.Point2f((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, False), dai.Size2f(max(xs) - min(xs), max(ys) - min(ys), False), 0)
    remapped = a.remapRectTo(b, box)
    projected = a.projectRectTo(b, box, depth)

    svg = Svg(900, 365, "A person 0.5 m away, boxed in camera 1 and mapped to camera 2")
    left, right = Panel(20, 50, 0.25), Panel(400, 50, 0.25)
    for tf, panel, title, poly_map in (
        (a, left, "Camera 1 (1280 × 800)", lambda p: p),
        (b, right, "Camera 2 (1920 × 1080)", lambda p: (lambda q: (q.x, q.y))(a.projectPointTo(b, dai.Point2f(*p, False), depth))),
    ):
        w, h = tf.getSize()
        svg.add(f'<rect x="{panel.x}" y="{panel.y}" width="{w * panel.scale}" height="{h * panel.scale}" fill="#f6f4ee" stroke="{COLORS["edge"]}"/>')
        svg.text(panel.x, panel.y - 10, title, "th")
        for poly in person:
            pts = " ".join(f"{fmt(x)},{fmt(y)}" for x, y in (panel.p(*poly_map(p)) for p in poly))
            svg.add(f'<polygon points="{pts}" fill="#f0b98a"/>')
    draw_rect(svg, left, box, "box", False)
    draw_rect(svg, right, remapped, "wrong", False)
    draw_rect(svg, right, projected, "box", False)
    svg.arrow(352, 150, 392, 150)
    y = 352
    svg.add(f'<rect class="wrong" x="20" y="{y - 9}" width="22" height="11"/>')
    svg.text(48, y, "remapRectTo(): as if the person were far away", "tm")
    svg.rect(400, y - 9, 22, 11, "box")
    svg.text(428, y, "projectRectTo(…, 500): at the person's depth", "tm")
    svg.save(OUT / "cross-camera-box.svg")
    return {"remap x": remapped.center.x, "project x": projected.center.x}


if __name__ == "__main__":
    print("depthai", dai.__version__)
    print("virtual camera", virtual_camera())
    print("frame chain", frame_chain())
    print("transformTo", transform_to())
    align_pipeline()
    print("focus region", focus_region())
    print("cross camera", cross_camera())
    print("cross camera box", cross_camera_box())
