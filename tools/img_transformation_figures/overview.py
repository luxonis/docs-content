"""Figures for the ImgTransformations overview page.

Run from the repository root:
    python tools/img_transformation_figures/overview.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import depthai as dai

sys.path.insert(0, str(Path(__file__).parent))
from svg import Panel, Svg, draw_rect, fmt  # noqa: E402

OUT = Path(__file__).resolve().parents[2] / "assets/static/images/software/depthai/img-transformations"


def full_frame(tf: dai.ImgTransformation) -> dai.RotatedRect:
    w, h = tf.getSize()
    return dai.RotatedRect(dai.Point2f(w / 2, h / 2, False), dai.Size2f(w, h, False), 0)


# ---------------------------------------------------------------------------
# Figure 1: one object, three frames of one camera.
# ---------------------------------------------------------------------------
INTRINSICS = [[3000, 0, 2000], [0, 3000, 1500], [0, 0, 1]]


def sensor() -> dai.ImgTransformation:
    return dai.ImgTransformation(4000, 3000, INTRINSICS)


def preview() -> dai.ImgTransformation:
    return sensor().addCrop(0, 375, 4000, 2250).addScale(0.48, 0.48)


def nn_input() -> dai.ImgTransformation:
    return preview().addRotation(20, dai.Point2f(960, 540)).addCrop(420, 0, 1080, 1080).addScale(512 / 1080, 512 / 1080)


def frame_chain() -> dict:
    src, prev, nn = sensor(), preview(), nn_input()
    box = dai.RotatedRect(dai.Point2f(300, 250, False), dai.Size2f(130, 190, False), 0)

    svg = Svg(900, 360, "One object box in the sensor, preview and NN input frames of one camera")
    panels = [
        (src, Panel(20, 40, 0.065), "Sensor", ["4000 × 3000"]),
        (prev, Panel(330, 65, 0.135), "Preview", ["1920 × 1080", "crop to 16:9, scale 0.48"]),
        (nn, Panel(650, 40, 0.38), "NN input", ["512 × 512", "turn 20°, crop 1080 × 1080,", "scale 0.474"]),
    ]
    boxes = {}
    for tf, panel, name, sub in panels:
        w, h = tf.getSize()
        svg.rect(panel.x, panel.y, w * panel.scale, h * panel.scale, "frame")
        svg.text(panel.x, 24, name, "th")
        for i, line in enumerate(sub):
            svg.text(panel.x, 262 + 15 * i, line, "ts")
        if tf is not prev and tf is not nn:
            draw_rect(svg, panel, prev.remapRectTo(tf, full_frame(prev)), "region", False)
        if tf is not nn:
            draw_rect(svg, panel, nn.remapRectTo(tf, full_frame(nn)), "region", False)
        mapped = nn.remapRectTo(tf, box)
        draw_rect(svg, panel, mapped, "box", False)
        boxes[name] = mapped

    svg.arrow(290, 140, 322, 140)
    svg.arrow(601, 140, 642, 140)
    y = 322
    svg.rect(20, y - 9, 22, 11, "box")
    svg.text(48, y, "box from the NN, mapped with remapRectTo()", "tm")
    svg.add(f'<rect class="region" x="330" y="{y - 9}" width="22" height="11"/>')
    svg.text(358, y, "area of a later frame", "tm")
    svg.text(20, y + 22, "The box is axis-aligned in the NN input. In the preview and the sensor it is turned by −20°.", "tm")
    svg.save(OUT / "frame-chain.svg")
    return {k: (v.center.x, v.center.y, v.size.width, v.size.height, v.angle) for k, v in boxes.items()}


# ---------------------------------------------------------------------------
# Figure 2: a point from one camera in another camera, with and without depth.
# ---------------------------------------------------------------------------
def calibrated(width, height, f, translation_cm) -> dai.ImgTransformation:
    e = dai.Extrinsics()
    e.rotationMatrix = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
    e.translation = dai.Point3f(translation_cm, 0, 0)
    e.toCameraSocket = dai.CameraBoardSocket.CAM_A
    k = [[f, 0, width / 2], [0, f, height / 2], [0, 0, 1]]
    return dai.ImgTransformation(width, height, k, dai.CameraModel.Perspective, [], e)


def cross_camera() -> dict:
    mono = calibrated(1280, 800, 800, 7.5)  # 7.5 cm to the right of CAM_A
    rgb = calibrated(1920, 1080, 1500, 0.0)  # CAM_A
    point = dai.Point2f(640, 400, False)
    depths = [300, 500, 1000]
    projected = {d: mono.projectPointTo(rgb, point, d) for d in depths}
    remapped = mono.remapPointTo(rgb, point)

    svg = Svg(900, 380, "A pixel of one camera in a second camera, at several depths")
    left, right = Panel(20, 40, 0.25), Panel(400, 40, 0.25)
    svg.text(left.x, 24, "Camera 1 · 1280 × 800", "th")
    svg.text(right.x, 24, "Camera 2 · 1920 × 1080, 7.5 cm to the left", "th")
    svg.rect(left.x, left.y, 320, 200, "frame")
    svg.rect(right.x, right.y, 480, 270, "frame")
    svg.circle(*left.p(point.x, point.y), 5, "dot")
    svg.text(left.x + 160, left.y + 125, "pixel (640, 400)", "ts", "middle")

    ry = right.p(0, 540)[1]
    svg.line(right.x, ry, right.x + 480, ry, "axis")
    rx, _ = right.p(remapped.x, remapped.y)
    svg.circle(rx, ry, 7, "ring")
    svg.text(rx, ry + 24, "remapPointTo()", "ts", "middle")
    svg.text(rx, ry + 38, "(no depth)", "ts", "middle")
    for i, d in enumerate(depths):
        x, y = right.p(projected[d].x, projected[d].y)
        svg.circle(x, y, 5, "dot")
        svg.text(x, y - 12 - 14 * (i % 2), f"{fmt(d / 1000)} m", "ts", "middle")
    svg.text(right.x + 470, ry - 50, "projectPointTo(…, depth)", "ts", "end")
    svg.arrow(352, 140, 392, 140)
    svg.text(20, 345, "Without depth, the point is mapped as if it were infinitely far: only the rotation between the cameras is used.", "tm")
    svg.text(20, 363, "With depth, the translation (baseline) is used too, so near points move further from that position.", "tm")
    svg.save(OUT / "cross-camera-depth.svg")
    return {"remap": (remapped.x, remapped.y), **{d: (p.x, p.y) for d, p in projected.items()}}


if __name__ == "__main__":
    print("depthai", dai.__version__)
    print("frame chain", frame_chain())
    print("cross camera", cross_camera())
