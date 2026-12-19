"""Scene-Graph IR -> coordinate-exact vector SVG + self-contained offline HTML.

One IR point equals one SVG user unit, so PPTX and SVG share exact frames.
The HTML deck embeds every SVG inline with inline CSS/JS: zero external CDN
references.  v2.0 fixes: inline multi-run tspans, node-local path translation,
valign, arrow markers, line breaks, rotation and real vector native charts.
"""

from __future__ import annotations

import math
import re
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from ..ir.nodes import Canvas, PathCommand, SceneDeck, SceneNode, SceneSlide

__all__ = [
    "SvgHtmlEmitter",
    "render_slide_svg",
    "compile_svg",
    "compile_html",
    "count_external_refs",
]

_EXTERNAL_RE = re.compile(
    r"""(?:<script[^>]*\ssrc\s*=|<link[^>]*\shref\s*=|@import\s|url\(\s*['"]?https?://|(?:src|href)\s*=\s*['"]https?://)""",
    re.IGNORECASE,
)


def _num(value: float) -> str:
    return f"{float(value):.3f}".rstrip("0").rstrip(".") or "0"


def _attrs(pairs: list[tuple[str, str | float]]) -> str:
    return "".join(f" {key}={quoteattr(str(val))}" for key, val in pairs)


def _fill_attrs(node: SceneNode) -> list[tuple[str, str | float]]:
    if not node.fill_hex:
        return [("fill", "none")]
    out: list[tuple[str, str | float]] = [("fill", node.fill_hex)]
    if node.fill_opacity < 0.999:
        out.append(("fill-opacity", _num(round(node.fill_opacity, 4))))
    return out


def _stroke_attrs(node: SceneNode) -> list[tuple[str, str | float]]:
    if not node.stroke_hex or node.stroke_width_pt <= 0:
        return []
    out: list[tuple[str, str | float]] = [
        ("stroke", node.stroke_hex),
        ("stroke-width", _num(node.stroke_width_pt)),
    ]
    if node.stroke_dash == "dashed":
        out.append(("stroke-dasharray", "4 3"))
    elif node.stroke_dash == "dotted":
        out.append(("stroke-dasharray", "1 3"))
    return out


def _arrow_attrs(node: SceneNode, color: str) -> list[tuple[str, str]]:
    marks: list[tuple[str, str]] = []
    for attr, kind in (("marker-start", getattr(node, "arrow_start", "none")),
                       ("marker-end", node.arrow_end)):
        if kind in ("triangle", "open"):
            suffix = "triangle" if kind == "triangle" else "open"
            marks.append((attr, f"url(#arrow-{suffix}-{color.lstrip('#').lower()})"))
    return marks


def _marker_defs(nodes: list[SceneNode]) -> str:
    """Color-keyed arrow markers shared by every path/stroke in the slide."""
    colors: set[str] = set()
    kinds: set[str] = set()

    def visit(node: SceneNode) -> None:
        if getattr(node, "arrow_start", "none") in ("triangle", "open"):
            kinds.add("triangle" if node.arrow_start == "triangle" else "open")
            colors.add(node.stroke_hex or "#000000")
        if node.arrow_end in ("triangle", "open"):
            kinds.add("triangle" if node.arrow_end == "triangle" else "open")
            colors.add(node.stroke_hex or "#000000")
        for child in node.children or []:
            visit(child)

    for node in nodes:
        visit(node)
    defs: list[str] = []
    for color in sorted(colors):
        for kind in sorted(kinds):
            marker_id = f"arrow-{kind}-{color.lstrip('#').lower()}"
            if kind == "triangle":
                shape = f'<path d="M0 0 L8 4 L0 8 Z" fill={quoteattr(color)}/>'
            else:
                shape = (
                    '<path d="M0 0 L8 4 L0 8" fill="none" '
                    f'stroke={quoteattr(color)} stroke-width="1"/>'
                )
            defs.append(
                f'<marker id={quoteattr(marker_id)} viewBox="0 0 8 8" '
                f'refX="7" refY="4" markerWidth="7" markerHeight="7" '
                f'orient="auto-start-reverse">{shape}</marker>'
            )
    return f"<defs>{''.join(defs)}</defs>" if defs else ""


def _path_d(commands: list[PathCommand]) -> str:
    pieces: list[str] = []
    for command in commands:
        pts = [_num(p) for p in command.pts]
        if command.cmd == "M":
            pieces.append("M" + " ".join(pts[:2]))
            for i in range(2, len(pts) - 1, 2):
                pieces.append("L" + " ".join(pts[i : i + 2]))
        elif command.cmd == "L":
            pieces.append("L" + " ".join(pts[:2]))
        elif command.cmd == "C":
            pieces.append("C" + " ".join(pts[:6]))
        elif command.cmd == "Z":
            pieces.append("Z")
    return " ".join(pieces)


def _arc_path(node: SceneNode) -> str:
    params = node.arc_params or {}
    start = float(params.get("start_deg", 0.0))
    end = float(params.get("end_deg", 360.0))
    inner = max(0.0, min(0.95, float(params.get("inner_ratio", 0.6))))
    frame = node.frame
    cx, cy = frame.cx, frame.cy
    rx, ry = frame.w / 2.0, frame.h / 2.0
    irx, iry = rx * inner, ry * inner
    sweep = 1 if end >= start else 0
    large = 1 if abs(end - start) > 180 else 0

    def point(angle: float, outer: bool) -> tuple[float, float]:
        rad = math.radians(angle - 90.0)
        r_x, r_y = (rx, ry) if outer else (irx, iry)
        return cx + r_x * math.cos(rad), cy + r_y * math.sin(rad)

    x1, y1 = point(start, True)
    x2, y2 = point(end, True)
    x3, y3 = point(end, False)
    x4, y4 = point(start, False)
    return (
        f"M{_num(x1)} {_num(y1)} "
        f"A{_num(rx)} {_num(ry)} 0 {large} {sweep} {_num(x2)} {_num(y2)} "
        f"L{_num(x3)} {_num(y3)} "
        f"A{_num(irx)} {_num(iry)} 0 {large} {1 - sweep} {_num(x4)} {_num(y4)} Z"
    )


def _text_xml(node: SceneNode) -> str:
    """Multi-run lines with x only on the first tspan of each line."""
    frame = node.frame
    parts: list[str] = []
    total_h = 0.0
    for para in node.paragraphs or []:
        sizes = [r.size_pt for r in para.runs] or [10.0]
        line_h = max(sizes)
        total_h += line_h * max(1.0, para.leading_mult) + para.space_before_pt
    valign = getattr(node, "valign", "TOP")
    if valign == "MIDDLE":
        baseline = frame.y + max(0.0, (frame.h - total_h) / 2.0)
    elif valign == "BOTTOM":
        baseline = frame.y + max(0.0, frame.h - total_h)
    else:
        baseline = frame.y

    for para in node.paragraphs or []:
        align = {"LEFT": "start", "CENTER": "middle", "RIGHT": "end"}[para.align]
        anchor_x = {
            "start": frame.x,
            "middle": frame.cx,
            "end": frame.x + frame.w,
        }[align]
        sizes = [r.size_pt for r in para.runs] or [10.0]
        ascent = max(sizes)
        baseline += ascent + para.space_before_pt
        line_y = baseline
        tspans: list[str] = []
        first_on_line = True
        for run in para.runs:
            families = f'"{run.latin_font}", "{run.ea_font}"'
            style = "italic" if run.italic else "normal"
            weight = "700" if run.bold else "400"
            attrs: list[tuple[str, str | float]] = [
                ("font-family", families),
                ("font-size", _num(run.size_pt)),
                ("font-style", style),
                ("font-weight", weight),
                ("fill", run.color_hex),
            ]
            if run.tracking_em:
                attrs.append(("letter-spacing", _num(run.tracking_em * run.size_pt)))
            chunks = run.text.split("\n")
            for idx, chunk in enumerate(chunks):
                if idx:
                    # A newline starts a fresh line: the next tspan carries x.
                    line_y += max(sizes) * para.leading_mult
                    first_on_line = True
                if first_on_line:
                    attrs_line = [("x", _num(anchor_x)), ("y", _num(line_y))] + attrs
                    first_on_line = False
                else:
                    # Subsequent inline runs advance horizontally: no x / dy.
                    attrs_line = list(attrs)
                tspans.append(f"<tspan{_attrs(attrs_line)}>{escape(chunk)}</tspan>")
        text_attrs = _attrs([
            ("x", _num(anchor_x)),
            ("y", _num(baseline)),
            ("text-anchor", align),
            ("xml:space", "preserve"),
        ])
        parts.append(f"<text{text_attrs}>{''.join(tspans)}</text>")
        baseline += max(sizes) * (para.leading_mult - 1.0)
    return "".join(parts)


def _native_chart_xml(node: SceneNode) -> str:
    chart = node.native_chart
    frame = node.frame
    if chart is None:
        return ""
    title = escape(chart.chart_kind + ": " + ", ".join(chart.categories))
    body: list[str] = [f"<title>{title}</title>"]
    palette = [s.color_hex for s in chart.series] or ["#0077C8"]
    count = max(1, len(chart.categories))
    if chart.chart_kind in ("bar_clustered", "column_clustered", "column_stacked_100"):
        horizontal = chart.chart_kind == "bar_clustered"
        usable_w = (frame.w - 16.0) / count
        usable_h = frame.h - 24.0
        for idx, category in enumerate(chart.categories):
            for s_idx, series in enumerate(chart.series):
                raw = series.values[idx] if idx < len(series.values) else None
                value = float(raw or 0.0)
                extent = max(0.0, min(1.0, abs(value) / max(1e-9, max(
                    abs(v or 0.0) for s in chart.series for v in s.values
                ))))
                color = series.color_hex or palette[s_idx % len(palette)]
                label = f"{category} · {series.name}: {value:g}"
                if horizontal:
                    bw = extent * usable_w * 0.8
                    body.append(
                        f'<rect x="{_num(frame.x + 8)}" '
                        f'y="{_num(frame.y + 12 + idx * usable_h / count + s_idx * 2)}" '
                        f'width="{_num(bw)}" height="{_num(max(2.0, usable_h / count * 0.6))}" '
                        f'fill="{color}"><title>{escape(label)}</title></rect>'
                    )
                else:
                    bh = extent * usable_h * 0.8
                    body.append(
                        f'<rect x="{_num(frame.x + 8 + idx * usable_w + s_idx * 2)}" '
                        f'y="{_num(frame.y + frame.h - 12 - bh)}" '
                        f'width="{_num(max(2.0, usable_w * 0.6))}" height="{_num(bh)}" '
                        f'fill="{color}"><title>{escape(label)}</title></rect>'
                    )
    else:
        for s_idx, series in enumerate(chart.series):
            pts = []
            for idx, value in enumerate(series.values):
                x = frame.x + 8 + idx * (frame.w - 16) / max(1, len(series.values) - 1)
                y = frame.y + frame.h - 12 - float(value or 0.0) * (frame.h - 24) / 100.0
                pts.append(f"{_num(x)},{_num(y)}")
            color = series.color_hex or palette[s_idx % len(palette)]
            points = " ".join(pts)
            body.append(
                f'<polyline points={quoteattr(points)} fill="none" stroke="{color}" '
                f'stroke-width="1.25"><title>{escape(series.name)}</title></polyline>'
            )
    return "".join(body)


def _node_xml(node: SceneNode) -> str:
    frame = node.frame
    base = _fill_attrs(node) + _stroke_attrs(node)
    common = _attrs([("id", node.name), ("data-kind", node.kind)])
    rot = float(getattr(node, "rotation_deg", 0.0) or 0.0)
    transform = (
        f' transform="rotate({_num(rot)} {_num(frame.cx)} {_num(frame.cy)})"'
        if abs(rot) > 1e-9 else ""
    )
    if node.kind == "group":
        children = "".join(_node_xml(child) for child in node.children or [])
        return f"<g{common}{transform}>{children}</g>"
    if node.path_commands:
        d = _path_d(node.path_commands)
        attrs = _attrs(base + _arrow_attrs(node, node.stroke_hex or "#000000"))
        tr = f"translate({_num(frame.x)}, {_num(frame.y)})"
        if abs(rot) > 1e-9:
            tr += f" rotate({_num(rot)} {_num(frame.cx)} {_num(frame.cy)})"
        return f"<path{common}{attrs} transform={quoteattr(tr)} d={quoteattr(d)}/>"
    if node.kind == "block_arc":
        d = _arc_path(node)
        return (
            f"<path{common}{transform}{_attrs(base + _arrow_attrs(node, node.stroke_hex or '#000000'))} "
            f"d={quoteattr(d)}/>"
        )
    if node.kind == "oval":
        attrs = [
            ("cx", _num(frame.cx)), ("cy", _num(frame.cy)),
            ("rx", _num(frame.w / 2.0)), ("ry", _num(frame.h / 2.0)),
        ]
        return f"<ellipse{common}{transform}{_attrs(attrs + base)}/>"
    if node.kind == "round_tile":
        adj = node.ooxml_round_adj if node.ooxml_round_adj is not None else 5500
        rx = min(frame.w, frame.h) / 2.0 * min(1.0, adj / 50000.0)
        attrs = [
            ("x", _num(frame.x)), ("y", _num(frame.y)),
            ("width", _num(frame.w)), ("height", _num(frame.h)), ("rx", _num(rx)),
        ]
        return f"<rect{common}{transform}{_attrs(attrs + base)}/>"
    if node.kind == "textbox":
        return f"<g{common}{transform}>{_text_xml(node)}</g>"
    if node.kind == "native_chart_slot":
        return f"<g{common}{transform}>{_native_chart_xml(node)}</g>"
    attrs = [
        ("x", _num(frame.x)), ("y", _num(frame.y)),
        ("width", _num(frame.w)), ("height", _num(frame.h)),
    ]
    return f"<rect{common}{transform}{_attrs(attrs + base)}/>"


def render_slide_svg(
    slide: SceneSlide,
    canvas: Canvas | None = None,
    *,
    include_xmlns: bool = True,
) -> str:
    width = canvas.width_pt if canvas else 960.0
    height = canvas.height_pt if canvas else 540.0
    ns = ' xmlns="http://www.w3.org/2000/svg"' if include_xmlns else ""
    bg = slide.background_hex or (canvas.ground_hex if canvas else "#FFFFFF")
    body = "".join(_node_xml(node) for node in slide.nodes)
    return (
        f'<svg{ns} viewBox="0 0 {_num(width)} {_num(height)}" '
        f'width="{_num(width)}pt" height="{_num(height)}pt" '
        f'preserveAspectRatio="xMidYMid meet">'
        f'<rect x="0" y="0" width="{_num(width)}" height="{_num(height)}" fill="{bg}"/>'
        f"{_marker_defs(slide.nodes)}{body}</svg>"
    )


def count_external_refs(html: str) -> int:
    return len(_EXTERNAL_RE.findall(html))


class SvgHtmlEmitter:
    def __init__(self, deck: SceneDeck) -> None:
        deck.validate()
        self.deck = deck

    def render_svg(self, slide: SceneSlide, *, include_xmlns: bool = True) -> str:
        return render_slide_svg(slide, self.deck.canvas, include_xmlns=include_xmlns)

    def compile_svg(self, output_dir: str | Path) -> list[Path]:
        directory = Path(output_dir)
        directory.mkdir(parents=True, exist_ok=True)
        paths: list[Path] = []
        for idx, slide in enumerate(self.deck.slides, start=1):
            target = directory / f"slide-{idx:02d}.svg"
            target.write_text(
                '<?xml version="1.0" encoding="UTF-8"?>\n' + self.render_svg(slide),
                encoding="utf-8",
            )
            paths.append(target)
        return paths

    def render_html(self, *, article: bool = False, title: str = "oh-my-mbb deck") -> str:
        slides = "".join(
            f'<section class="slide" data-index="{idx}">'
            f"{self.render_svg(slide, include_xmlns=False)}</section>"
            for idx, slide in enumerate(self.deck.slides)
        )
        mode = "article" if article else "deck"
        css = """
:root{color-scheme:light}body{margin:0;background:#F3F1EC;font-family:Arial,"PingFang SC",sans-serif}
header{padding:14px 24px;background:#051C2C;color:#fff;font-size:13px;letter-spacing:.04em}
.slide{background:#fff;margin:18px auto;box-shadow:0 2px 12px #0002;max-width:100%}
.slide svg{display:block;width:100%;height:auto}
nav{position:fixed;right:18px;bottom:18px;background:#051C2C;color:#fff;border:0;padding:8px 12px;cursor:pointer;font-size:12px}
body.deck .slide{display:none}body.deck .slide.active{display:block}
"""
        js = """
(function(){var s=document.querySelectorAll('.slide'),i=0;
function show(n){i=(n+s.length)%s.length;for(var k=0;k<s.length;k++)s[k].classList.toggle('active',k===i);}
if(document.body.classList.contains('deck')){show(0);document.addEventListener('keydown',function(e){if(e.key==='ArrowRight')show(i+1);if(e.key==='ArrowLeft')show(i-1);});var b=document.createElement('button');b.textContent='Next slide';b.id='mbb-next';b.onclick=function(){show(i+1)};document.body.appendChild(b);}})();
"""
        return (
            '<!doctype html><html><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f"<title>{escape(title)}</title><style>{css}</style></head>"
            f'<body class="{mode}"><header>{escape(title)}</header><main>{slides}</main>'
            f"<script>{js}</script></body></html>"
        )

    def compile_html(
        self, output_path: str | Path, *, article: bool = False, title: str = "oh-my-mbb deck"
    ) -> Path:
        html = self.render_html(article=article, title=title)
        if count_external_refs(html):
            raise RuntimeError("Refusing to emit HTML with external resource references")
        target = Path(output_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(html, encoding="utf-8")
        return target


def compile_svg(deck: SceneDeck, output_dir: str | Path) -> list[Path]:
    return SvgHtmlEmitter(deck).compile_svg(output_dir)


def compile_html(deck: SceneDeck, output_path: str | Path, **kwargs: object) -> Path:
    return SvgHtmlEmitter(deck).compile_html(output_path, **kwargs)  # type: ignore[arg-type]
