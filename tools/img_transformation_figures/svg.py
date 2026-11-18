"""Small SVG writer for the ImgTransformations figures.

Only drawing lives here. Every coordinate that the figures show comes from
depthai calls in the figure scripts, so the drawings stay true to the library.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from html import escape
from pathlib import Path

# Light palette. The docs site has no dark theme, so the colors are fixed.
COLORS = {
    "bg": "#ffffff",
    "frame": "#f3f3f0",
    "edge": "#b9b9b3",
    "grid": "#e4e4e0",
    "fg": "#18181b",
    "muted": "#66666c",
    "faint": "#9a9aa0",
    "box": "#2a78d6",
    "boxFill": "rgba(42,120,214,0.14)",
    "side": "#eb6834",
    "bounds": "#129a69",
    "wrong": "#e34948",
    "region": "#8a5cd1",
}

FONT = "Inter, ui-sans-serif, system-ui, -apple-system, 'Segoe UI', Roboto, Arial, sans-serif"
MONO = "'JetBrains Mono', ui-monospace, Menlo, Consolas, monospace"

STYLE = f"""
.frame {{ fill: {COLORS['frame']}; stroke: {COLORS['edge']}; stroke-width: 1; }}
.box {{ fill: {COLORS['boxFill']}; stroke: {COLORS['box']}; stroke-width: 1.8; stroke-linejoin: round; }}
.side {{ stroke: {COLORS['side']}; stroke-width: 3.5; stroke-linecap: round; }}
.sidedot {{ fill: {COLORS['side']}; stroke: {COLORS['bg']}; stroke-width: 1.5; }}
.bounds {{ fill: none; stroke: {COLORS['bounds']}; stroke-width: 1.8; }}
.wrong {{ fill: none; stroke: {COLORS['wrong']}; stroke-width: 1.8; stroke-dasharray: 5 4; }}
.region {{ fill: none; stroke: {COLORS['region']}; stroke-width: 1.5; stroke-dasharray: 6 4; }}
.ghost {{ fill: none; stroke: {COLORS['faint']}; stroke-width: 1.2; stroke-dasharray: 4 3; }}
.ref {{ fill: none; stroke: {COLORS['fg']}; stroke-width: 1.2; stroke-dasharray: 2 3; }}
.tight {{ fill: none; stroke: {COLORS['muted']}; stroke-width: 1.2; stroke-dasharray: 6 3; }}
.axis {{ stroke: {COLORS['faint']}; stroke-width: 1; stroke-dasharray: 3 3; }}
.arrow {{ stroke: {COLORS['muted']}; stroke-width: 1.4; fill: none; }}
.dot {{ fill: {COLORS['box']}; stroke: {COLORS['bg']}; stroke-width: 1.5; }}
.ring {{ fill: none; stroke: {COLORS['fg']}; stroke-width: 1.5; }}
.t {{ font: 12px {FONT}; fill: {COLORS['fg']}; }}
.tm {{ font: 12px {FONT}; fill: {COLORS['muted']}; }}
.th {{ font: 600 13px {FONT}; fill: {COLORS['fg']}; }}
.tc {{ font: 600 11px {MONO}; fill: {COLORS['fg']}; }}
.ts {{ font: 11px {FONT}; fill: {COLORS['muted']}; }}
"""


def fmt(v: float) -> str:
    return f"{v:.2f}".rstrip("0").rstrip(".")


@dataclass
class Svg:
    width: float
    height: float
    title: str
    parts: list[str] = field(default_factory=list)

    def add(self, s: str) -> None:
        self.parts.append(s)

    def rect(self, x, y, w, h, cls, rx=0) -> None:
        self.add(f'<rect class="{cls}" x="{fmt(x)}" y="{fmt(y)}" width="{fmt(w)}" height="{fmt(h)}" rx="{rx}"/>')

    def poly(self, pts, cls) -> None:
        self.add(f'<polygon class="{cls}" points="{" ".join(f"{fmt(x)},{fmt(y)}" for x, y in pts)}"/>')

    def line(self, x1, y1, x2, y2, cls, extra="") -> None:
        self.add(f'<line class="{cls}" x1="{fmt(x1)}" y1="{fmt(y1)}" x2="{fmt(x2)}" y2="{fmt(y2)}" {extra}/>')

    def circle(self, x, y, r, cls) -> None:
        self.add(f'<circle class="{cls}" cx="{fmt(x)}" cy="{fmt(y)}" r="{fmt(r)}"/>')

    def text(self, x, y, s, cls="t", anchor="start") -> None:
        self.add(f'<text class="{cls}" x="{fmt(x)}" y="{fmt(y)}" text-anchor="{anchor}">{escape(s)}</text>')

    def arrow(self, x1, y1, x2, y2) -> None:
        self.line(x1, y1, x2, y2, "arrow", 'marker-end="url(#head)"')

    def render(self) -> str:
        head = (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {fmt(self.width)} {fmt(self.height)}" '
            f'width="{fmt(self.width)}" height="{fmt(self.height)}" role="img" aria-label="{escape(self.title)}">'
            f"<title>{escape(self.title)}</title>"
            f"<style>{STYLE}</style>"
            '<defs><marker id="head" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" '
            f'orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="{COLORS["muted"]}"/></marker></defs>'
            f'<rect width="100%" height="100%" fill="{COLORS["bg"]}"/>'
        )
        return head + "".join(self.parts) + "</svg>\n"

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.render())


@dataclass
class Panel:
    """Maps frame pixels into an area of the figure."""

    x: float
    y: float
    scale: float

    def p(self, px: float, py: float) -> tuple[float, float]:
        return self.x + px * self.scale, self.y + py * self.scale

    def pts(self, points) -> list[tuple[float, float]]:
        return [self.p(q.x, q.y) for q in points]


def draw_rect(svg: Svg, panel: Panel, rect, cls="box", width_side=True) -> None:
    """Draws a pixel RotatedRect. The width side (corner 0 -> 1) is orange."""
    corners = panel.pts(rect.getPoints())
    svg.poly(corners, cls)
    if width_side:
        (x0, y0), (x1, y1) = corners[0], corners[1]
        svg.line(x0, y0, x1, y1, "side")
        svg.circle(x0, y0, 3.4, "sidedot")
