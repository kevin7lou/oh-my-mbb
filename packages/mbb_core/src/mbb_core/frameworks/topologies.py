"""F1..F8 parametric conceptual-framework topology solvers (v2.0 clean).

Layout constraints:
* zero ``SLOP-03`` decorative left accent strips of any kind;
* zero ellipsis truncation — every label wraps through word/CJK-aware line
  breaking (``FontAtlas.wrap_kinsoku`` when an atlas is supplied) and peer slots
  are harmonised with ``PeerFontHarmonizer`` to a shared size ``>= 9.0pt``;
* ``F3`` arcs normalised to ``[0, 360)`` with arrows on the clockwise circle tangent;
* ``F1`` structured pillar sub-cards + optional pitched pediment roof;
* ``F5`` populated swimlanes (milestone pills, task bars, owner tags) + funnel/staircase;
* ``F6`` explicit ``parent_id -> slot_id`` edges with ``r=4pt`` rounded elbows
  (no arithmetic badges on qualitative MECE trees);
* ``F7`` true circular-wedge Harvey Balls + Value Curve mode;
* ``F8`` single focal slot capped at ``<= 12%`` area + standard 9-block BMC grid.

Arc-angle convention (shared by F3 and documented for both targets):
``0 deg = 12 o'clock, increasing clockwise``; a point at angle ``t`` is
``P(t) = (cx + r*sin t, cy - r*cos t)`` and the clockwise tangent is
``T(t) = (cos t, sin t) == (-sin(t - 90deg), cos(t - 90deg))``.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence

from ..ir import (
    DualScriptRun,
    FramePt,
    Paragraph,
    bezier_path,
    block_arc,
    group,
    hairline_rule,
    oval,
    rect,
    round_tile,
    textbox,
)
from ..ir.collision import PeerFontHarmonizer
from ..tokens.font_atlas import is_cjk_char
from ..tokens.profiles import StyleProfile

__all__ = [
    "SlotView",
    "TOPOLOGIES",
    "TOPOLOGY_IDS",
    "PEER_MIN_PT",
    "compile_topology",
    "normalize_arc_deg",
    "flywheel_point",
    "flywheel_clockwise_tangent",
    "harvey_ball_nodes",
    "rounded_elbow_path",
    "solve_temple_house",
    "solve_matrix_grid",
    "solve_cyclic_flywheel",
    "solve_hub_and_network",
    "solve_stage_chain_chevron",
    "solve_cascade_tree",
    "solve_comparison_scorecard",
    "solve_structured_bento_canvas",
]

#: Peer typography floor for every framework slot label.
PEER_MIN_PT = 9.0

_ARITH_OPS = {"×", "+", "−", "-", "÷", "/", "*", "x", "X"}
_LINE_FACTOR = 1.20


@dataclass(frozen=True)
class SlotView:
    """One semantic framework slot bound to display content."""

    slot_id: str
    role: str
    label: str
    detail: str | None = None
    emphasis: bool = False
    items: tuple[Any, ...] = ()
    style: str | None = None
    parent_id: str | None = None


# --------------------------------------------------------------------------
# Theme + measurement
# --------------------------------------------------------------------------


def _hex_rgb(value: str) -> tuple[int, int, int]:
    v = value.lstrip("#")
    return int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16)


def _on_fill(fill_hex: str | None) -> str:
    if not fill_hex:
        return "#051C2C"
    r, g, b = _hex_rgb(fill_hex)
    lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
    return "#FFFFFF" if lum < 150 else "#111111"


def _sub_on(fill_hex: str | None) -> str:
    return "#DCE4EA" if _on_fill(fill_hex) == "#FFFFFF" else "#5B6770"


def _theme(tokens: StyleProfile) -> dict[str, Any]:
    try:
        sem = tokens.brand_engine().semantic
        pos, neg = sem.positive_hex, sem.negative_hex
    except Exception:  # pragma: no cover - defensive only
        pos, neg = "#0F766E", "#9F1239"
    return {
        "ink": tokens.primary_ink_hex,
        "muted": tokens.muted_fill_hex,
        "focal": tokens.focal_accent_hex,
        "surface": tokens.recessed_surface_hex,
        "ground": tokens.canvas_ground_hex,
        "pos": pos,
        "neg": neg,
        "ramp": list(tokens.sequential_ramp),
        "body_latin": tokens.fonts.body_latin_primary,
        "body_ea": tokens.fonts.body_ea_primary,
        "head_latin": tokens.fonts.headline_latin_primary,
        "head_ea": tokens.fonts.headline_ea_primary,
    }


def _measure(text: str, size_pt: float, *, bold: bool = False, atlas: Any | None = None) -> float:
    if atlas is not None:
        try:
            return float(atlas.measure(text, size_pt, bold=bold))
        except Exception:
            pass
    total = 0.0
    for ch in text:
        if is_cjk_char(ch):
            total += 1.0
        elif ch in "ilI.,:;|!' ":
            total += 0.30
        elif ch.isupper() or ch.isdigit():
            total += 0.62
        else:
            total += 0.54
    return total * size_pt * (1.04 if bold else 1.0)


def _atomic_units(text: str) -> list[str]:
    """Whole Latin words (never chopped mid-word) + individual CJK ideographs."""
    units: list[str] = []
    buf: list[str] = []
    for ch in text:
        if is_cjk_char(ch):
            if buf:
                units.append("".join(buf))
                buf = []
            units.append(ch)
        elif ch == " ":
            if buf:
                buf.append(ch)
                units.append("".join(buf))
                buf = []
            elif units:
                units[-1] += ch
            else:
                units.append(" ")
        else:
            buf.append(ch)
    if buf:
        units.append("".join(buf))
    return units


def _wrap_lines(
    text: str,
    max_w: float,
    size_pt: float,
    *,
    bold: bool = False,
    atlas: Any | None = None,
) -> list[str]:
    """Word-boundary + CJK-aware greedy wrap. Never drops characters."""
    text = str(text)
    if not text.strip():
        return []
    if atlas is not None:
        try:
            from ..tokens.font_atlas import wrap_kinsoku

            wrapped = wrap_kinsoku(text, atlas=atlas, max_width_pt=max_w, size_pt=size_pt)
            if wrapped:
                return [ln.rstrip() for ln in wrapped] or [text]
        except Exception:
            pass
    lines: list[str] = []
    for hard in text.split("\n"):
        units = _atomic_units(hard)
        if not units:
            continue
        cur = ""
        for unit in units:
            trial = cur + unit
            if cur and _measure(trial.rstrip(), size_pt, bold=bold, atlas=atlas) > max_w:
                lines.append(cur.rstrip())
                cur = unit.lstrip()
                # single atomic unit wider than the frame -> split by character
                while cur and _measure(cur, size_pt, bold=bold, atlas=atlas) > max_w and len(cur) > 1:
                    cut = len(cur) - 1
                    while cut > 1 and _measure(cur[:cut], size_pt, bold=bold, atlas=atlas) > max_w:
                        cut -= 1
                    lines.append(cur[:cut])
                    cur = cur[cut:]
            else:
                cur = trial
        if cur.strip():
            lines.append(cur.rstrip())
    return lines or [text]


def _fit_block(
    text: str,
    max_w: float,
    max_h: float,
    size_pt: float,
    *,
    bold: bool = False,
    atlas: Any | None = None,
    floor: float = PEER_MIN_PT,
    leading: float = 1.12,
) -> tuple[float, list[str]]:
    """Shrink font down to *floor* until wrapped copy fits *max_h* (never truncate)."""
    size = max(floor, float(size_pt))
    floor = max(6.5, min(floor, size))
    lines = _wrap_lines(text, max(8.0, max_w), size, bold=bold, atlas=atlas)
    while size > floor + 1e-6:
        needed = len(lines) * size * _LINE_FACTOR * leading
        if needed <= max_h + 0.5:
            break
        size = max(floor, round(size - 0.5, 2))
        lines = _wrap_lines(text, max(8.0, max_w), size, bold=bold, atlas=atlas)
    return size, lines


def _harmonize(sizes: Sequence[float]) -> list[float]:
    """PeerFontHarmonizer clamp with the v2.0 9.0pt floor."""
    if not sizes:
        return []
    target = max(PEER_MIN_PT, PeerFontHarmonizer.harmonize(list(sizes))[0])
    return [target for _ in sizes]


def _runs(text: str, size_pt: float, color_hex: str, tokens: Mapping[str, Any], *, bold: bool = False) -> list[DualScriptRun]:
    size_pt = max(6.5, float(size_pt))
    runs: list[DualScriptRun] = []
    buf: list[str] = []
    cur: str | None = None
    for ch in str(text):
        sc = "CJK" if is_cjk_char(ch) else "LATIN_NUMERAL"
        if cur is None:
            cur = sc
        elif sc != cur:
            runs.append(DualScriptRun("".join(buf), cur, tokens["body_latin"], tokens["body_ea"], size_pt, color_hex, bold=bold))
            buf = []
            cur = sc
        buf.append(ch)
    if buf:
        runs.append(DualScriptRun("".join(buf), cur or "LATIN_NUMERAL", tokens["body_latin"], tokens["body_ea"], size_pt, color_hex, bold=bold))
    if not runs:
        runs.append(DualScriptRun(" ", "LATIN_NUMERAL", tokens["body_latin"], tokens["body_ea"], size_pt, color_hex, bold=bold))
    return runs


def _tb(
    name: str,
    frame: FramePt | Sequence[float],
    lines: Sequence[tuple[str, float, str, bool]],
    tokens: Mapping[str, Any],
    *,
    align: str = "LEFT",
    valign: str = "MIDDLE",
    leading: float = 1.08,
) -> Any:
    """Multi-paragraph text box; each tuple is ``(text, size_pt, colour, bold)``."""
    paras: list[Paragraph] = []
    for text, size, color, bold in lines:
        if not str(text).strip():
            continue
        paras.append(Paragraph(runs=_runs(str(text), size, color, tokens, bold=bold), align=align, leading_mult=leading, space_before_pt=0.0))
    if not paras:
        paras = [Paragraph(runs=_runs(" ", 9.0, tokens["ink"], tokens), align=align, leading_mult=leading)]
    return textbox(name, frame, paragraphs=paras, valign=valign, word_wrap=True, align=align)


def _wrapped_tb(
    name: str,
    frame: FramePt,
    text: str,
    tokens: Mapping[str, Any],
    size_pt: float,
    *,
    color: str,
    bold: bool = False,
    align: str = "LEFT",
    valign: str = "MIDDLE",
    atlas: Any | None = None,
    leading: float = 1.10,
    floor: float = PEER_MIN_PT,
) -> tuple[Any, float]:
    """Wrapped, vertically-fitted text box (no ellipsis). Returns ``(node, size)``."""
    size, lines = _fit_block(
        text, max(8.0, frame.w), max(8.0, frame.h), size_pt,
        bold=bold, atlas=atlas, floor=floor, leading=leading,
    )
    payload = [(ln, size, color, bold) for ln in lines] or [(" ", size, color, bold)]
    return _tb(name, frame, payload, tokens, align=align, valign=valign, leading=leading), size


def _block_height(lines: Sequence[str], size_pt: float, leading: float = 1.10) -> float:
    return len(lines) * size_pt * _LINE_FACTOR * leading


def _card_text(
    name: str,
    frame: FramePt,
    label: str,
    detail: str | None,
    th: Mapping[str, Any],
    *,
    fill: str | None,
    atlas: Any | None,
    align: str = "LEFT",
    label_pt: float = 9.5,
    detail_pt: float = 9.0,
    pad: float = 6.0,
    bold: bool = True,
) -> list[Any]:
    """One wrapped text block: label (+ optional detail), peer-harmonised, never truncated."""
    fg = _on_fill(fill) if fill else th["ink"]
    sub = _sub_on(fill) if fill else "#5B6770"
    inner = FramePt(frame.x + pad, frame.y + 3.0, max(8.0, frame.w - 2 * pad), max(8.0, frame.h - 6.0))
    lpt, dpt = _harmonize([label_pt, detail_pt])
    if detail and inner.h >= 34.0 and inner.w >= 54.0:
        lh = max(12.0, inner.h * 0.45)
        lsize, llines = _fit_block(label, inner.w, lh, lpt, bold=True, atlas=atlas)
        dsize, dlines = _fit_block(detail, inner.w, max(8.0, inner.h - lh - 2.0), dpt, bold=False, atlas=atlas)
        return [
            _tb(
                f"{name}.label", FramePt(inner.x, inner.y, inner.w, lh),
                [(ln, lsize, fg, True) for ln in llines], th, align=align, valign="BOTTOM",
            ),
            _tb(
                f"{name}.detail", FramePt(inner.x, inner.y + lh + 2.0, inner.w, max(8.0, inner.h - lh - 2.0)),
                [(ln, dsize, sub, False) for ln in dlines], th, align=align, valign="TOP",
            ),
        ]
    size, lines = _fit_block(label, inner.w, inner.h, lpt, bold=bold, atlas=atlas)
    return [
        _tb(
            f"{name}.label", inner,
            [(ln, size, fg, bold) for ln in lines], th, align=align, valign="MIDDLE",
        )
    ]


# --------------------------------------------------------------------------
# Geometry primitives (arcs, Harvey balls, rounded elbows)
# --------------------------------------------------------------------------


def _by_role(slots: Sequence[SlotView], role: str) -> list[SlotView]:
    return [s for s in slots if s.role == role]


def _frame_of(raw: Any) -> FramePt:
    if raw is None:
        return FramePt(0.0, 0.0, 960.0, 540.0)
    if isinstance(raw, FramePt):
        return raw
    x, y, w, h = (float(v) for v in raw)
    return FramePt(x, y, w, h)


def _poly(
    name: str, pts: Sequence[tuple[float, float]], *,
    fill: str | None = None, stroke: str | None = None, width: float = 0.75, close: bool = False,
) -> Any:
    x0 = min(p[0] for p in pts)
    y0 = min(p[1] for p in pts)
    x1 = max(p[0] for p in pts)
    y1 = max(p[1] for p in pts)
    frame = FramePt(x0, y0, max(0.5, x1 - x0), max(0.5, y1 - y0))
    cmds: list[dict[str, Any]] = []
    for i, (x, y) in enumerate(pts):
        cmds.append({"cmd": "M" if i == 0 else "L", "pts": [round(x - x0, 3), round(y - y0, 3)]})
    if close:
        cmds.append({"cmd": "Z", "pts": []})
    return bezier_path(name, frame, cmds, stroke_hex=stroke, stroke_width_pt=width, fill_hex=fill)


def _diamond(name: str, cx: float, cy: float, d: float, fill: str) -> list[Any]:
    pts = [(cx, cy - d / 2), (cx + d / 2, cy), (cx, cy + d / 2), (cx - d / 2, cy)]
    return [_poly(name, pts, fill=fill, close=True)]


def _dash_line(name: str, x1: float, y1: float, x2: float, y2: float, color: str, *, width: float = 0.75, dash: str = "dashed") -> Any:
    """Dashed vector connector (axis-aligned hairline_rule drops stroke_dash)."""
    f = FramePt(min(x1, x2), min(y1, y2), max(0.5, abs(x2 - x1)), max(0.5, abs(y2 - y1)))
    node = bezier_path(
        name, f,
        [{"cmd": "M", "pts": [round(x1 - f.x, 3), round(y1 - f.y, 3)]},
         {"cmd": "L", "pts": [round(x2 - f.x, 3), round(y2 - f.y, 3)]}],
        stroke_hex=color, stroke_width_pt=width,
    )
    node.stroke_dash = dash
    return node


def _rect_with_border(name: str, frame: FramePt, fill: str, border: str, width: float = 0.5) -> Any:
    return rect(name, frame, fill, stroke_hex=border, stroke_width_pt=width)


# -- F3 arc convention: 0 deg = 12 o'clock, increasing clockwise ----------


def normalize_arc_deg(deg: float) -> float:
    """Normalise any arc angle into ``[0, 360)`` degrees."""
    v = float(deg) % 360.0
    if v >= 360.0 or math.isclose(v, 360.0, abs_tol=1e-9):
        v = 0.0
    return round(v, 4)


def flywheel_point(cx: float, cy: float, r: float, theta_deg: float) -> tuple[float, float]:
    """Point on a circle at ``theta_deg`` (0 deg = 12 o'clock, clockwise)."""
    t = math.radians(theta_deg)
    return cx + r * math.sin(t), cy - r * math.cos(t)


def flywheel_clockwise_tangent(theta_deg: float) -> tuple[float, float]:
    """Unit tangent along the clockwise sweep: ``(cos t, sin t) == (-sin(t-90), cos(t-90))``."""
    t = math.radians(theta_deg)
    return math.cos(t), math.sin(t)


# -- True circular-wedge Harvey Balls --------------------------------------


def _pie_wedge(name: str, cx: float, cy: float, r: float, sweep_deg: float, fill: str) -> Any:
    """Filled pie sector starting at 12 o'clock sweeping clockwise by *sweep_deg*."""
    r = float(r)
    steps = max(1, int(round(sweep_deg / 90.0)))
    step = sweep_deg / steps
    k = (4.0 / 3.0) * math.tan(math.radians(step) / 4.0) * r

    def pt(deg: float) -> tuple[float, float]:
        t = math.radians(deg)
        return r * math.sin(t), -r * math.cos(t)

    def tg(deg: float) -> tuple[float, float]:
        t = math.radians(deg)
        return math.cos(t), math.sin(t)

    cmds: list[dict[str, Any]] = [{"cmd": "M", "pts": [r, r]}]
    a = 0.0
    p0 = pt(a)
    cmds.append({"cmd": "L", "pts": [round(r + p0[0], 3), round(r + p0[1], 3)]})
    for _ in range(steps):
        a1 = a + step
        p1 = pt(a1)
        t0, t1 = tg(a), tg(a1)
        c1 = (p0[0] + k * t0[0], p0[1] + k * t0[1])
        c2 = (p1[0] - k * t1[0], p1[1] - k * t1[1])
        cmds.append({
            "cmd": "C",
            "pts": [
                round(r + c1[0], 3), round(r + c1[1], 3),
                round(r + c2[0], 3), round(r + c2[1], 3),
                round(r + p1[0], 3), round(r + p1[1], 3),
            ],
        })
        a, p0 = a1, p1
    cmds.append({"cmd": "Z", "pts": []})
    return bezier_path(name, FramePt(cx - r, cy - r, 2.0 * r, 2.0 * r), cmds, stroke_hex=None, stroke_width_pt=0.0, fill_hex=fill)


def harvey_ball_nodes(
    name: str,
    cx: float,
    cy: float,
    r: float,
    quarters: int,
    *,
    ink: str,
    ground: str,
    ring: str | None = None,
) -> list[Any]:
    """True circular-wedge Harvey Ball: ring outline + clockwise pie sector."""
    q = max(0, min(4, int(round(quarters))))
    ring_color = ring or ink
    if q >= 4:
        return [oval(name, FramePt(cx - r, cy - r, 2.0 * r, 2.0 * r), ink)]
    nodes: list[Any] = [
        oval(
            f"{name}.ring", FramePt(cx - r, cy - r, 2.0 * r, 2.0 * r), ground,
            stroke_hex=ring_color, stroke_width_pt=0.65,
        )
    ]
    if q > 0:
        nodes.append(_pie_wedge(f"{name}.wedge", cx, cy, r, q * 90.0, ink))
    return nodes


# -- Rounded orthogonal elbows (r = 4pt) -----------------------------------


def rounded_elbow_path(
    name: str, x0: float, y0: float, x1: float, y1: float, *,
    r: float = 4.0, stroke: str, width: float = 0.75,
) -> Any:
    """Orthogonal elbow from ``(x0, y0)`` to ``(x1, y1)`` with ``r pt`` corner arcs."""
    y_lo, y_hi = min(y0, y1), max(y0, y1)
    frame = FramePt(min(x0, x1), y_lo, max(0.5, abs(x1 - x0)), max(0.5, abs(y1 - y0)))
    fx, fy = frame.x, frame.y

    def rel(x: float, y: float) -> list[float]:
        return [round(x - fx, 3), round(y - fy, 3)]

    xm = (x0 + x1) / 2.0
    dy = y1 - y0
    cmds: list[dict[str, Any]] = [{"cmd": "M", "pts": rel(x0, y0)}]
    if abs(dy) < 1e-6:
        cmds.append({"cmd": "L", "pts": rel(x1, y1)})
    elif abs(dy) < 2.0 * r + 0.5:
        cmds.append({"cmd": "L", "pts": rel(xm, y0)})
        cmds.append({"cmd": "L", "pts": rel(xm, y1)})
        cmds.append({"cmd": "L", "pts": rel(x1, y1)})
    else:
        rr = min(float(r), abs(dy) / 2.0)
        sgn = 1.0 if dy > 0 else -1.0
        kk = 0.5522847498 * rr
        cmds.append({"cmd": "L", "pts": rel(xm - rr, y0)})
        cmds.append({
            "cmd": "C",
            "pts": [
                *rel(xm - rr + kk, y0),
                *rel(xm, y0 + sgn * (rr - kk)),
                *rel(xm, y0 + sgn * rr),
            ],
        })
        cmds.append({"cmd": "L", "pts": rel(xm, y1 - sgn * rr)})
        cmds.append({
            "cmd": "C",
            "pts": [
                *rel(xm, y1 - sgn * (rr - kk)),
                *rel(xm + rr - kk, y1),
                *rel(xm + rr, y1),
            ],
        })
        cmds.append({"cmd": "L", "pts": rel(x1, y1)})
    return bezier_path(name, frame, cmds, stroke_hex=stroke, stroke_width_pt=width)


def _focal_allowed(frame: FramePt, canvas_area: float) -> bool:
    """Focal-fill guard: a highlighted region may cover at most 12 % of canvas."""
    return canvas_area > 0 and (frame.w * frame.h) <= 0.12 * canvas_area + 1e-6


# ==========================================================================
# F1 · temple-house
# ==========================================================================


def _pillar_subitems(slot: SlotView) -> list[tuple[str, str | None]]:
    """Structured pillar body items: explicit ``items`` else clamped ``detail`` clauses."""
    out: list[tuple[str, str | None]] = []
    for it in slot.items or ():
        if isinstance(it, Mapping):
            lab = str(it.get("label") or it.get("title") or "").strip()
            det = str(it["detail"]) if it.get("detail") not in (None, "") else None
            if lab or det:
                out.append((lab or (det or ""), det if lab else None))
        elif it not in (None, ""):
            out.append((str(it), None))
    if out:
        return out
    if slot.detail:
        parts = [
            p.strip()
            for seg in str(slot.detail).replace("\n", ";").split(";")
            for p in seg.split("·")
        ]
        parts = [p for p in parts if p]
        if len(parts) >= 2:
            return [(p, None) for p in parts[:4]]
        if parts:
            return [(parts[0], None)]
    return []


def solve_temple_house(slots: Sequence[SlotView], tokens: StyleProfile, frame: FramePt, *, name: str, atlas: Any | None = None) -> list[Any]:
    th = _theme(tokens)
    roofs = _by_role(slots, "roof")
    pillars = _by_role(slots, "pillar")
    founds = _by_role(slots, "foundation")
    rails = _by_role(slots, "rail")
    extras = [s for s in slots if s.role not in ("roof", "pillar", "foundation", "rail")]
    pillars = pillars + extras
    canvas_area = frame.w * frame.h

    nodes: list[Any] = []
    rail_gap = 10.0 if rails else 0.0
    rail_w = min(max(120.0, frame.w * 0.20), 210.0) if rails else 0.0
    main_w = frame.w - rail_w - rail_gap
    x0 = frame.x
    y = frame.y
    gap = 6.0

    # --- roof banners (flat band or optional pitched pediment) ------------
    if roofs:
        rh = 44.0 if len(roofs) == 1 else 32.0
        for i, s in enumerate(roofs):
            f = FramePt(x0, y, main_w, rh)
            pediment = (s.style or "").lower() in ("pediment", "gable", "pitched")
            focal_ok = s.emphasis
            fill = th["focal"] if focal_ok else th["ink"]
            if pediment:
                pts = [
                    (f.x, f.y + rh),
                    (f.x, f.y + rh * 0.42),
                    (f.x + main_w / 2.0, f.y),
                    (f.x + f.w, f.y + rh * 0.42),
                    (f.x + f.w, f.y + rh),
                ]
                nodes.append(_poly(f"{name}.roof_{i}", pts, fill=fill, close=True))
                tf = FramePt(f.x + 12.0, f.y + rh * 0.44, main_w - 24.0, rh * 0.52)
            else:
                nodes.append(round_tile(f"{name}.roof_{i}", f, fill, corner_radius_pt=3.0))
                tf = FramePt(f.x + 10.0, f.y, main_w - 20.0, rh)
            size, lines = _fit_block(s.label, tf.w, tf.h, 11.0, bold=True, atlas=atlas)
            nodes.append(_tb(f"{name}.roof_{i}.label", tf, [(ln, size, _on_fill(fill), True) for ln in lines], th, align="CENTER", valign="MIDDLE"))
            y += rh + gap

    # --- foundation layers (pinned to bottom) -----------------------------
    fh = 23.0
    found_total = (len(founds) * fh + (len(founds) - 1) * gap) if founds else 0.0
    fy = frame.y + frame.h - found_total if founds else frame.y + frame.h

    # --- pillars ----------------------------------------------------------
    if pillars and fy - y > 26.0:
        ph = fy - y - gap
        n = len(pillars)
        pgap = 8.0
        pw = (main_w - pgap * (n - 1)) / n
        for i, s in enumerate(pillars):
            px = x0 + i * (pw + pgap)
            f = FramePt(px, y, pw, ph)
            focal_ok = s.emphasis
            fill = th["focal"] if focal_ok else th["surface"]
            fg = _on_fill(fill) if focal_ok else th["ink"]
            nodes.append(
                round_tile(
                    f"{name}.pillar_{i}", f, fill, corner_radius_pt=3.5,
                    stroke_hex=None if focal_ok else th["muted"], stroke_width_pt=0.0 if focal_ok else 0.5,
                )
            )
            subs = _pillar_subitems(s)
            pad = 8.0
            if subs and ph >= 96.0:
                title_h = min(34.0, max(20.0, ph * 0.15))
                tf = FramePt(px + pad, y + 6.0, pw - 2.0 * pad, title_h)
                nodes.append(
                    _wrapped_tb(
                        f"{name}.pillar_{i}.title", tf, s.label, th, 10.5,
                        color=fg, bold=True, align="LEFT", valign="BOTTOM", atlas=atlas,
                    )[0]
                )
                body_y = tf.y + title_h + 5.0
                body_h = max(10.0, y + ph - body_y - 8.0)
                k = len(subs)
                cg = 6.0
                ch = max(14.0, (body_h - cg * (k - 1)) / k)
                for j, (lab, det) in enumerate(subs):
                    cy = body_y + j * (ch + cg)
                    card_fill = th["ground"] if fill != th["ground"] else th["surface"]
                    cf = FramePt(px + pad, cy, pw - 2.0 * pad, ch)
                    nodes.append(_rect_with_border(f"{name}.pillar_{i}.sub_{j}", cf, card_fill, th["muted"], 0.5))
                    nodes.extend(
                        _card_text(
                            f"{name}.pillar_{i}.sub_{j}", cf, lab, det, th,
                            fill=card_fill, atlas=atlas, align="LEFT",
                            label_pt=9.5, detail_pt=9.0, pad=5.0, bold=True,
                        )
                    )
            else:
                inner = FramePt(px + pad, y + 8.0, pw - 2.0 * pad, max(8.0, ph - 16.0))
                nodes.extend(
                    _card_text(
                        f"{name}.pillar_{i}", inner, s.label, s.detail, th,
                        fill=fill, atlas=atlas,
                        align="LEFT" if (s.detail or focal_ok) else "CENTER",
                        label_pt=10.0, detail_pt=9.0, pad=0.0, bold=True,
                    )
                )

    # --- foundation layers -------------------------------------------------
    for i, s in enumerate(founds):
        f = FramePt(x0, fy + i * (fh + gap), main_w, fh)
        focal_ok = s.emphasis
        fill = th["focal"] if focal_ok else th["surface"]
        nodes.append(_rect_with_border(f"{name}.foundation_{i}", f, fill, th["muted"], 0.5))
        nodes.append(
            _wrapped_tb(
                f"{name}.foundation_{i}.label", FramePt(f.x + 8.0, f.y, main_w - 16.0, fh),
                s.label, th, 9.5, color=_on_fill(fill) if focal_ok else th["ink"],
                bold=True, align="CENTER", valign="MIDDLE", atlas=atlas,
            )[0]
        )

    # --- right commentary rail (border only, no stripe) --------------------
    if rails:
        rx = x0 + main_w + rail_gap
        ry = frame.y
        n = len(rails)
        avail = frame.h - (n - 1) * gap
        for i, s in enumerate(rails):
            rh = avail / n
            f = FramePt(rx, ry, rail_w, rh)
            focal_ok = s.emphasis
            fill = th["focal"] if focal_ok else th["surface"]
            nodes.append(_rect_with_border(f"{name}.rail_{i}", f, fill, th["muted"], 0.5))
            inner = FramePt(rx + 8.0, ry + 4.0, rail_w - 16.0, max(8.0, rh - 8.0))
            nodes.extend(
                _card_text(
                    f"{name}.rail_{i}", inner, s.label, s.detail, th,
                    fill=fill if focal_ok else None, atlas=atlas, align="LEFT",
                    label_pt=9.5, detail_pt=9.0, pad=0.0, bold=True,
                )
            )
            ry += rh + gap
    return nodes


# ==========================================================================
# F2 · matrix-grid
# ==========================================================================


def _quad_index(i: int) -> str:
    letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    return letters[i % 26] if i < 26 else str(i + 1)


def solve_matrix_grid(slots: Sequence[SlotView], tokens: StyleProfile, frame: FramePt, *, name: str, atlas: Any | None = None) -> list[Any]:
    th = _theme(tokens)
    axis_x = _by_role(slots, "axis_x")
    axis_y = _by_role(slots, "axis_y")
    corners = _by_role(slots, "corner_tag")
    quads = _by_role(slots, "quadrant") + _by_role(slots, "card")
    if not quads:
        quads = [s for s in slots if s.role not in ("axis_x", "axis_y", "corner_tag")]
    canvas_area = frame.w * frame.h

    n = len(quads)
    cols = 2 if n <= 4 else (3 if n <= 9 else int(math.ceil(math.sqrt(n))))
    rows = int(math.ceil(n / cols))

    left = 42.0 if axis_y else 0.0
    top = 18.0 if corners else 0.0
    bottom = 15.0 if axis_x else 0.0
    gx = frame.x + left + (6.0 if left else 0.0)
    gy = frame.y + top + (4.0 if top else 0.0)
    gw = frame.w - left - (6.0 if left else 0.0)
    gh = frame.h - top - bottom - (9.0 if top else 0.0)

    nodes: list[Any] = []
    if axis_y:
        nodes.append(
            _wrapped_tb(
                f"{name}.axis_y", FramePt(frame.x, gy, left - 2.0, gh),
                axis_y[0].label, th, 9.0, color=th["muted"], bold=False,
                align="CENTER", valign="MIDDLE", atlas=atlas,
            )[0]
        )
    if axis_x:
        nodes.append(
            _wrapped_tb(
                f"{name}.axis_x", FramePt(gx, gy + gh + 3.0, gw, bottom - 1.0),
                axis_x[0].label, th, 9.0, color=th["muted"], bold=False,
                align="CENTER", valign="TOP", atlas=atlas,
            )[0]
        )
    if corners:
        tag = corners[0]
        tw = min(gw * 0.6, max(40.0, _measure(tag.label, 9.0, bold=True, atlas=atlas) + 16.0))
        tf = FramePt(frame.x + frame.w - tw, frame.y, tw, 14.0)
        nodes.append(round_tile(f"{name}.tag", tf, th["ink"], corner_radius_pt=2.0))
        nodes.append(
            _wrapped_tb(
                f"{name}.tag.txt", FramePt(tf.x + 4.0, tf.y, tw - 8.0, 14.0),
                tag.label, th, 9.0, color="#FFFFFF", bold=True,
                align="CENTER", valign="MIDDLE", atlas=atlas,
            )[0]
        )

    cw = gw / cols
    ch = gh / rows
    for i, s in enumerate(quads):
        r, c = divmod(i, cols)
        f = FramePt(gx + c * cw + 2.0, gy + r * ch + 2.0, cw - 4.0, ch - 4.0)
        focal_ok = s.emphasis
        fill = th["focal"] if focal_ok else (th["surface"] if (r == 0 and c == 0) else th["ground"])
        if focal_ok:
            nodes.append(round_tile(f"{name}.quad_{i}", f, fill, corner_radius_pt=2.0))
        else:
            nodes.append(_rect_with_border(f"{name}.quad_{i}", f, fill, th["muted"], 0.5))
        nodes.append(
            _tb(
                f"{name}.quad_{i}.idx", FramePt(f.x + 6.0, f.y + 3.0, 22.0, 10.0),
                [(_quad_index(i), 7.5, _sub_on(fill) if focal_ok else th["muted"], True)],
                th, align="LEFT", valign="TOP",
            )
        )
        inner = FramePt(f.x + 5.0, f.y + 15.0, f.w - 10.0, max(6.0, f.h - 19.0))
        if s.detail and f.h >= 58.0:
            nodes.append(
                _wrapped_tb(
                    f"{name}.quad_{i}.label", FramePt(inner.x, inner.y, inner.w, inner.h * 0.50),
                    s.label, th, 10.0, color=_on_fill(fill), bold=True,
                    align="CENTER", valign="BOTTOM", atlas=atlas,
                )[0]
            )
            nodes.append(
                _wrapped_tb(
                    f"{name}.quad_{i}.detail", FramePt(inner.x, inner.y + inner.h * 0.50 + 2.0, inner.w, inner.h * 0.50 - 2.0),
                    s.detail, th, 9.0, color=_sub_on(fill), bold=False,
                    align="CENTER", valign="TOP", atlas=atlas,
                )[0]
            )
        else:
            nodes.append(
                _wrapped_tb(
                    f"{name}.quad_{i}.label", inner, s.label, th, 10.0,
                    color=_on_fill(fill), bold=True, align="CENTER", valign="MIDDLE", atlas=atlas,
                )[0]
            )
    return nodes


# ==========================================================================
# F3 · cyclic-flywheel
# ==========================================================================


def solve_cyclic_flywheel(slots: Sequence[SlotView], tokens: StyleProfile, frame: FramePt, *, name: str, atlas: Any | None = None) -> list[Any]:
    th = _theme(tokens)
    cores = _by_role(slots, "core") or [SlotView("core", "core", "Core", emphasis=True)]
    nodes_s = _by_role(slots, "radial_node")
    callouts = _by_role(slots, "callout") + [
        s for s in slots if s.role not in ("core", "radial_node", "arc_arrow", "callout")
    ]
    canvas_area = frame.w * frame.h

    nodes: list[Any] = []
    gap = 10.0
    strip_w = min(max(120.0, frame.w * 0.20), 190.0) if callouts else 0.0
    ox, oy = frame.x, frame.y
    ow = frame.w - strip_w - (gap if callouts else 0.0)
    oh = frame.h
    cx, cy = ox + ow / 2.0, oy + oh / 2.0

    core_d = max(56.0, min(124.0, min(ow, oh) * 0.30))
    n = len(nodes_s)
    d_node, r = 0.0, 0.0
    if n:
        d_node = max(40.0, min(68.0, min(ow, oh) * 0.17))
        r_max = (min(ow, oh) - d_node) / 2.0 - 6.0
        r_min = core_d / 2.0 + d_node / 2.0 + 12.0
        r = max(r_min, r_max) if r_max >= r_min else max(10.0, r_max)

    # --- arcs (angles normalised in [0, 360); node i at i*step, 0 = 12h) ---
    if n >= 2:
        step = 360.0 / n
        S = 2.0 * (r + d_node / 2.0 + 6.0)
        arc_frame = FramePt(cx - S / 2.0, cy - S / 2.0, S, S)
        pad = min(16.0, step * 0.20)
        r_mid = 0.95 * (S / 2.0)
        for i in range(n):
            a0 = normalize_arc_deg(i * step + pad)
            a1 = normalize_arc_deg((i + 1) * step - pad)
            nodes.append(block_arc(f"{name}.arc_{i}", arc_frame, a0, a1, inner_ratio=0.90, fill_hex=th["muted"]))
        # clockwise tangent arrowheads at each arc's leading (end) angle
        hd = 7.5
        for i in range(n):
            a_end = (i + 1) * step - pad
            px, py = flywheel_point(cx, cy, r_mid, a_end)
            tx, ty = flywheel_clockwise_tangent(a_end)
            nx, ny = -ty, tx
            tip = (px + tx * hd * 0.60, py + ty * hd * 0.60)
            b1 = (px - tx * hd * 0.40 + nx * hd * 0.50, py - ty * hd * 0.40 + ny * hd * 0.50)
            b2 = (px - tx * hd * 0.40 - nx * hd * 0.50, py - ty * hd * 0.40 - ny * hd * 0.50)
            nodes.append(_poly(f"{name}.arrow_{i}", [tip, b1, b2], fill=th["muted"], close=True))

    # --- core hub ----------------------------------------------------------
    core = cores[0]
    cf = FramePt(cx - core_d / 2.0, cy - core_d / 2.0, core_d, core_d)
    core_focal = core.emphasis
    core_fill = th["focal"] if core_focal else th["ink"]
    nodes.append(oval(f"{name}.core", cf, core_fill))
    nodes.append(
        _wrapped_tb(
            f"{name}.core.label", FramePt(cf.x + 6.0, cf.y + 6.0, core_d - 12.0, core_d - 12.0),
            core.label, th, 10.0, color=_on_fill(core_fill), bold=True,
            align="CENTER", valign="MIDDLE", atlas=atlas,
        )[0]
    )

    # --- radial nodes (clockwise from 12 o'clock) --------------------------
    if n:
        step = 360.0 / n
        for i, s in enumerate(nodes_s):
            ang = normalize_arc_deg(i * step)
            nx, ny = flywheel_point(cx, cy, r, ang)
            nf = FramePt(nx - d_node / 2.0, ny - d_node / 2.0, d_node, d_node)
            focal_ok = s.emphasis
            fill = th["focal"] if focal_ok else th["surface"]
            nodes.append(
                oval(
                    f"{name}.node_{i}", nf, fill,
                    stroke_hex=None if focal_ok else th["muted"], stroke_width_pt=0.0 if focal_ok else 0.75,
                )
            )
            nodes.append(
                _wrapped_tb(
                    f"{name}.node_{i}.label", FramePt(nf.x + 3.0, nf.y + 3.0, d_node - 6.0, d_node - 6.0),
                    s.label, th, 9.0, color=_on_fill(fill), bold=True,
                    align="CENTER", valign="MIDDLE", atlas=atlas, leading=1.04,
                )[0]
            )

    # --- external callout stack (border only, no stripe) -------------------
    if callouts:
        sx = ox + ow + gap
        m = len(callouts)
        cgap = 6.0
        ch = (oh - cgap * (m - 1)) / m
        cy_pos = oy
        for i, s in enumerate(callouts):
            f = FramePt(sx, cy_pos, strip_w, ch)
            focal_ok = s.emphasis
            fill = th["focal"] if focal_ok else th["ground"]
            nodes.append(_rect_with_border(f"{name}.callout_{i}", f, fill, th["muted"], 0.5))
            inner = FramePt(f.x + 6.0, f.y + 3.0, strip_w - 12.0, max(8.0, ch - 6.0))
            nodes.extend(
                _card_text(
                    f"{name}.callout_{i}", inner, s.label, s.detail, th,
                    fill=fill if focal_ok else None, atlas=atlas, align="LEFT",
                    label_pt=9.5, detail_pt=9.0, pad=0.0, bold=True,
                )
            )
            cy_pos += ch + cgap
    return nodes


# ==========================================================================
# F4 · hub-and-network
# ==========================================================================


def solve_hub_and_network(slots: Sequence[SlotView], tokens: StyleProfile, frame: FramePt, *, name: str, atlas: Any | None = None) -> list[Any]:
    th = _theme(tokens)
    hubs = _by_role(slots, "hub")
    wings = _by_role(slots, "wing")
    sats = _by_role(slots, "satellite")
    brackets = _by_role(slots, "feedback_bracket")
    extras = [s for s in slots if s.role not in ("hub", "wing", "satellite", "feedback_bracket")]
    sats = sats + extras
    hub = hubs[0] if hubs else SlotView("hub", "hub", "Hub", emphasis=True)
    canvas_area = frame.w * frame.h

    nodes: list[Any] = []
    gap = 10.0
    bracket_h = 26.0 if brackets else 0.0
    avail_h = frame.h - (bracket_h + gap if brackets else 0.0)
    y0 = frame.y

    if wings:
        sat_h = max(24.0, min(46.0, avail_h * 0.22)) if sats else 0.0
        upper_h = avail_h - (sat_h + gap if sats else 0.0)
        wing_w = frame.w * 0.26
        hub_w = frame.w - 2 * wing_w - 2 * gap
        hub_d = max(48.0, min(hub_w, upper_h) * 0.80)

        split = (len(wings) + 1) // 2
        left_wings, right_wings = wings[:split], wings[split:]
        for side, group_w in (("left", left_wings), ("right", right_wings)):
            if not group_w:
                continue
            k = len(group_w)
            wg = 8.0
            wh = (upper_h - wg * (k - 1)) / k
            wx = frame.x if side == "left" else frame.x + frame.w - wing_w
            wy = y0
            for i, s in enumerate(group_w):
                f = FramePt(wx, wy, wing_w, wh)
                focal_ok = s.emphasis
                fill = th["focal"] if focal_ok else th["surface"]
                nodes.append(
                    round_tile(
                        f"{name}.wing_{side}_{i}", f, fill, corner_radius_pt=4.0,
                        stroke_hex=None if focal_ok else th["muted"], stroke_width_pt=0.0 if focal_ok else 0.5,
                    )
                )
                nodes.extend(
                    _card_text(
                        f"{name}.wing_{side}_{i}", f, s.label, s.detail, th,
                        fill=fill if focal_ok else None, atlas=atlas, align="CENTER",
                        label_pt=10.0, detail_pt=9.0, pad=6.0, bold=True,
                    )
                )
                wy += wh + wg

        hf = FramePt(frame.x + (frame.w - hub_d) / 2.0, y0 + (upper_h - hub_d) / 2.0, hub_d, hub_d)
        hub_focal = hub.emphasis
        hub_fill = th["focal"] if hub_focal else th["ink"]
        nodes.append(oval(f"{name}.hub", hf, hub_fill))
        nodes.append(
            _wrapped_tb(
                f"{name}.hub.label", FramePt(hf.x + 6.0, hf.y + 6.0, hub_d - 12.0, hub_d - 12.0),
                hub.label, th, 10.0, color=_on_fill(hub_fill), bold=True,
                align="CENTER", valign="MIDDLE", atlas=atlas,
            )[0]
        )
        mid_y = hf.y + hub_d / 2.0
        nodes.append(_dash_line(f"{name}.link_l", hf.x, mid_y, frame.x + wing_w, mid_y, th["muted"], width=0.75))
        if right_wings:
            nodes.append(_dash_line(f"{name}.link_r", hf.x + hub_d, mid_y, frame.x + frame.w - wing_w, mid_y, th["muted"], width=0.75))

        if sats:
            sy = y0 + upper_h + gap
            m = len(sats)
            sg = 8.0
            sw = (frame.w - sg * (m - 1)) / m
            for i, s in enumerate(sats):
                f = FramePt(frame.x + i * (sw + sg), sy, sw, sat_h)
                focal_ok = s.emphasis
                fill = th["focal"] if focal_ok else th["ground"]
                nodes.append(_rect_with_border(f"{name}.sat_{i}", f, fill, th["muted"], 0.5))
                nodes.append(
                    _wrapped_tb(
                        f"{name}.sat_{i}.label", FramePt(f.x + 4.0, f.y + 2.0, sw - 8.0, sat_h - 4.0),
                        s.label, th, 9.5, color=_on_fill(fill) if focal_ok else th["ink"],
                        bold=True, align="CENTER", valign="MIDDLE", atlas=atlas,
                    )[0]
                )
    else:
        d_hub = max(58.0, min(124.0, min(frame.w, avail_h) * 0.28))
        m = len(sats)
        d_sat = max(36.0, min(58.0, min(frame.w, avail_h) * 0.12)) if sats else 0.0
        r = 0.0
        if m:
            r = min((frame.w - d_sat) / 2.0 - 6.0, (avail_h - d_sat) / 2.0 - 6.0)
            need = d_hub / 2.0 + d_sat / 2.0 + 10.0
            r = max(r, need) if r >= need else max(10.0, r)
        cx, cy = frame.x + frame.w / 2.0, y0 + avail_h / 2.0
        step = 360.0 / m if m else 0.0
        for i in range(m):
            ang = normalize_arc_deg(i * step)
            sx, sy = flywheel_point(cx, cy, r, ang)
            nodes.append(_dash_line(f"{name}.spoke_{i}", cx, cy, sx, sy, th["muted"], width=0.6))
        hf = FramePt(cx - d_hub / 2.0, cy - d_hub / 2.0, d_hub, d_hub)
        hub_focal = hub.emphasis
        hub_fill = th["focal"] if hub_focal else th["ink"]
        nodes.append(oval(f"{name}.hub", hf, hub_fill))
        nodes.append(
            _wrapped_tb(
                f"{name}.hub.label", FramePt(hf.x + 6.0, hf.y + 6.0, d_hub - 12.0, d_hub - 12.0),
                hub.label, th, 10.0, color=_on_fill(hub_fill), bold=True,
                align="CENTER", valign="MIDDLE", atlas=atlas,
            )[0]
        )
        for i, s in enumerate(sats):
            ang = normalize_arc_deg(i * step)
            sx, sy = flywheel_point(cx, cy, r, ang)
            sf = FramePt(sx - d_sat / 2.0, sy - d_sat / 2.0, d_sat, d_sat)
            focal_ok = s.emphasis
            fill = th["focal"] if focal_ok else th["surface"]
            nodes.append(
                oval(
                    f"{name}.sat_{i}", sf, fill,
                    stroke_hex=None if focal_ok else th["muted"], stroke_width_pt=0.0 if focal_ok else 0.75,
                )
            )
            nodes.append(
                _wrapped_tb(
                    f"{name}.sat_{i}.label", FramePt(sf.x + 3.0, sf.y + 3.0, d_sat - 6.0, d_sat - 6.0),
                    s.label, th, 9.0, color=_on_fill(fill), bold=True,
                    align="CENTER", valign="MIDDLE", atlas=atlas, leading=1.04,
                )[0]
            )

    for i, s in enumerate(brackets[:2]):
        bh = bracket_h if len(brackets) == 1 else (bracket_h - 2.0) / 2.0
        by = frame.y + frame.h - bracket_h + (0.0 if len(brackets) == 1 else i * (bh + 2.0))
        f = FramePt(frame.x, by, frame.w, bh)
        focal_ok = s.emphasis
        fill = th["focal"] if focal_ok else th["ink"]
        nodes.append(rect(f"{name}.bracket_{i}", f, fill))
        nodes.append(
            _wrapped_tb(
                f"{name}.bracket_{i}.label", FramePt(f.x + 8.0, f.y, frame.w - 16.0, bh),
                s.label, th, 9.5, color=_on_fill(fill), bold=True,
                align="CENTER", valign="MIDDLE", atlas=atlas,
            )[0]
        )
    return nodes


# ==========================================================================
# F5 · stage-chain-chevron (chevron | funnel | staircase + populated lanes)
# ==========================================================================


def _lane_item_nodes(
    name: str, item: Any, idx: int, count: int,
    track_x: float, track_w: float, ry: float, row_h: float,
    th: Mapping[str, Any], atlas: Any | None,
) -> list[Any]:
    out: list[Any] = []
    if isinstance(item, Mapping):
        lab = str(item.get("label") or item.get("title") or "")
        owner = str(item.get("owner") or "")
        milestone = bool(item.get("milestone", False))
        start = item.get("start")
        end = item.get("end")
    else:
        lab, owner, milestone, start, end = str(item), "", False, None, None

    if milestone:
        frac = float(start) if start is not None else (idx + 0.5) / max(1, count)
        frac = max(0.0, min(1.0, frac))
        cx = track_x + track_w * frac
        pw = min(max(48.0, _measure(lab, 9.0, bold=True, atlas=atlas) + 18.0), track_w * 0.5)
        ph = min(16.0, max(8.0, row_h - 2.0))
        px = min(max(track_x, cx - pw / 2.0), track_x + track_w - pw)
        py = ry + (row_h - ph) / 2.0
        out.append(round_tile(name, FramePt(px, py, pw, ph), th["ink"], corner_radius_pt=ph / 2.0))
        out.append(
            _wrapped_tb(
                f"{name}.label", FramePt(px + 4.0, py, pw - 8.0, ph), lab, th, 9.0,
                color=_on_fill(th["ink"]), bold=True, align="CENTER", valign="MIDDLE", atlas=atlas,
            )[0]
        )
        return out

    s_frac = idx / max(1, count) if start is None else float(start)
    e_frac = (idx + 1) / max(1, count) if end is None else float(end)
    x0 = track_x + track_w * max(0.0, min(1.0, s_frac))
    x1 = track_x + track_w * max(0.0, min(1.0, e_frac))
    if x1 - x0 < 8.0:
        x1 = min(track_x + track_w, x0 + 8.0)
    bh = min(18.0, max(9.0, row_h - 2.0))
    by = ry + (row_h - bh) / 2.0
    bar = FramePt(x0, by, max(8.0, x1 - x0), bh)
    bar_fill = th["ramp"][min(len(th["ramp"]) - 1, 2)]
    out.append(round_tile(name, bar, bar_fill, corner_radius_pt=3.0))
    out.append(
        _wrapped_tb(
            f"{name}.label", FramePt(bar.x + 4.0, bar.y, max(8.0, bar.w - 8.0), bh), lab, th, 9.0,
            color=_on_fill(bar_fill), bold=True, align="LEFT", valign="MIDDLE", atlas=atlas,
        )[0]
    )
    if owner:
        ox = bar.x + bar.w + 4.0
        room = track_x + track_w - ox
        ow = min(max(22.0, _measure(owner, 9.0, bold=True, atlas=atlas) + 8.0), max(0.0, room))
        if ow >= 18.0:
            out.append(
                _wrapped_tb(
                    f"{name}.owner", FramePt(ox, ry, ow, row_h), owner, th, 9.0,
                    color=th["muted"], bold=True, align="LEFT", valign="MIDDLE", atlas=atlas,
                )[0]
            )
    return out


def solve_stage_chain_chevron(slots: Sequence[SlotView], tokens: StyleProfile, frame: FramePt, *, name: str, atlas: Any | None = None) -> list[Any]:
    th = _theme(tokens)
    stages = _by_role(slots, "stage")
    lanes = _by_role(slots, "swimlane")
    gates = _by_role(slots, "gate")
    extras = [s for s in slots if s.role not in ("stage", "swimlane", "gate")]
    if not stages:
        stages = extras or [SlotView("stage-0", "stage", "Stage")]
    canvas_area = frame.w * frame.h

    mode = "chevron"
    for s in stages:
        st = (s.style or "").lower()
        if st in ("chevron", "chevrons", "funnel", "staircase"):
            mode = "chevron" if st == "chevrons" else st
            break

    nodes: list[Any] = []
    n = len(stages)
    chev_h = 38.0 if n <= 5 else 34.0
    sw = frame.w / n

    if mode == "chevron":
        notch = min(10.0, sw * 0.16)
        for i, s in enumerate(stages):
            sx = frame.x + i * sw
            x_l = sx + (1.5 if i else 0.0)
            x_r = sx + sw - 1.5
            pts = [
                (x_l, frame.y), (x_r - notch, frame.y), (x_r, frame.y + chev_h / 2.0),
                (x_r - notch, frame.y + chev_h), (x_l, frame.y + chev_h), (x_l + notch, frame.y + chev_h / 2.0),
            ]
            focal_ok = s.emphasis
            fill = th["focal"] if focal_ok else th["surface"]
            nodes.append(_poly(f"{name}.stage_{i}", pts, fill=fill, stroke=th["muted"], width=0.5, close=True))
            tf = FramePt(sx + notch + 4.0, frame.y + 2.0, max(8.0, sw - 2.0 * notch - 6.0), chev_h - 4.0)
            nodes.append(
                _wrapped_tb(
                    f"{name}.stage_{i}.label", tf, s.label, th, 10.0,
                    color=_on_fill(fill) if focal_ok else th["ink"], bold=True,
                    align="CENTER", valign="MIDDLE", atlas=atlas,
                )[0]
            )
    elif mode == "funnel":
        mid_y = frame.y + chev_h / 2.0
        for i, s in enumerate(stages):
            sx = frame.x + i * sw
            h_l = chev_h * (1.0 - 0.58 * (i / n))
            h_r = chev_h * (1.0 - 0.58 * ((i + 1) / n))
            pts = [(sx, mid_y - h_l / 2.0), (sx + sw, mid_y - h_r / 2.0), (sx + sw, mid_y + h_r / 2.0), (sx, mid_y + h_l / 2.0)]
            focal_ok = s.emphasis
            fill = th["focal"] if focal_ok else th["surface"]
            nodes.append(_poly(f"{name}.stage_{i}", pts, fill=fill, stroke=th["muted"], width=0.5, close=True))
            tf = FramePt(sx + 4.0, mid_y - h_r / 2.0 + 1.0, max(8.0, sw - 8.0), max(8.0, h_r - 2.0))
            nodes.append(
                _wrapped_tb(
                    f"{name}.stage_{i}.label", tf, s.label, th, 9.5,
                    color=_on_fill(fill) if focal_ok else th["ink"], bold=True,
                    align="CENTER", valign="MIDDLE", atlas=atlas,
                )[0]
            )
    else:  # staircase
        rect_h = chev_h * 0.58
        step_y = (chev_h - rect_h) / max(1, n - 1)
        for i, s in enumerate(stages):
            sx = frame.x + i * sw
            sy = frame.y + chev_h - rect_h - i * step_y
            f = FramePt(sx + 1.5, sy, sw - 3.0, rect_h)
            focal_ok = s.emphasis
            fill = th["focal"] if focal_ok else th["surface"]
            nodes.append(round_tile(f"{name}.stage_{i}", f, fill, corner_radius_pt=2.5, stroke_hex=th["muted"], stroke_width_pt=0.5))
            nodes.append(
                _wrapped_tb(
                    f"{name}.stage_{i}.label", FramePt(f.x + 3.0, f.y, f.w - 6.0, f.h), s.label, th, 9.5,
                    color=_on_fill(fill) if focal_ok else th["ink"], bold=True,
                    align="CENTER", valign="MIDDLE", atlas=atlas,
                )[0]
            )

    y = frame.y + chev_h + 5.0
    if gates:
        gh = 16.0
        g = len(gates)
        spacing = frame.w / (g + 1)
        d = min(14.0, gh - 2.0)
        for i, s in enumerate(gates):
            gc = frame.x + spacing * (i + 1)
            nodes.extend(_diamond(f"{name}.gate_{i}", gc, y + gh / 2.0, d, th["focal"] if s.emphasis else th["ink"]))
            lw = max(12.0, spacing - d - 8.0)
            nodes.append(
                _wrapped_tb(
                    f"{name}.gate_{i}.label", FramePt(gc + d / 2.0 + 3.0, y, lw, gh), s.label, th, 9.0,
                    color=th["ink"], bold=True, align="CENTER", valign="MIDDLE", atlas=atlas,
                )[0]
            )
        y += gh + 6.0

    if lanes:
        avail = frame.y + frame.h - y
        g = 6.0
        n_l = len(lanes)
        lh = max(20.0, (avail - g * (n_l - 1)) / n_l)
        gutter = min(max(110.0, frame.w * 0.20), 210.0)
        track_x = frame.x + gutter + 4.0
        track_w = max(20.0, frame.w - gutter - 8.0)
        for i in range(1, n):
            gx = frame.x + i * sw
            nodes.append(
                _dash_line(f"{name}.lane_guide_{i}", gx, y + 2.0, gx, y + n_l * lh + (n_l - 1) * g - 2.0, th["muted"], width=0.4)
            )
        for i, s in enumerate(lanes):
            ly = y + i * (lh + g)
            f = FramePt(frame.x, ly, frame.w, lh)
            nodes.append(_rect_with_border(f"{name}.lane_{i}", f, th["surface"], th["muted"], 0.5))
            nodes.append(
                _wrapped_tb(
                    f"{name}.lane_{i}.label", FramePt(f.x + 8.0, ly, gutter - 12.0, lh), s.label, th, 9.5,
                    color=th["ink"], bold=True, align="LEFT", valign="MIDDLE", atlas=atlas,
                )[0]
            )
            items = list(s.items or ())
            if items:
                k = len(items)
                tg = 4.0
                row_h = max(12.0, (lh - 6.0 - tg * (k - 1)) / k)
                for j, it in enumerate(items):
                    ry = ly + 3.0 + j * (row_h + tg)
                    nodes.extend(_lane_item_nodes(f"{name}.lane_{i}.task_{j}", it, j, k, track_x, track_w, ry, row_h, th, atlas))
    return nodes


# ==========================================================================
# F6 · cascade-tree (explicit parent_id edges, rounded elbows, no MECE badges)
# ==========================================================================


def solve_cascade_tree(slots: Sequence[SlotView], tokens: StyleProfile, frame: FramePt, *, name: str, atlas: Any | None = None) -> list[Any]:
    th = _theme(tokens)
    roots = _by_role(slots, "root") or [SlotView("root", "root", "Root", emphasis=True)]
    branches = _by_role(slots, "branch")
    leaves = _by_role(slots, "leaf")
    ops = _by_role(slots, "operator")
    root = roots[0]
    canvas_area = frame.w * frame.h

    # Arithmetic badges ONLY when an explicit arithmetic operator slot is bound;
    # qualitative MECE trees carry no ×/+ badges.
    op_label: str | None = None
    for o in ops:
        cand = o.label.strip()
        if cand in _ARITH_OPS:
            op_label = cand
            break

    levels: list[list[SlotView]] = [[root]]
    if branches:
        levels.append(branches)
    if leaves:
        levels.append(leaves)
    k = len(levels)
    col_gap = 32.0
    card_w = max(70.0, (frame.w - col_gap * (k - 1)) / k)
    col_x = [frame.x + i * (card_w + col_gap) for i in range(k)]

    placed: list[list[tuple[SlotView, FramePt, float]]] = []
    for li, items in enumerate(levels):
        if li == 0:
            ch = max(28.0, min(56.0, frame.h * 0.30))
            cy = frame.y + frame.h / 2.0
            placed.append([(items[0], FramePt(col_x[0], cy - ch / 2.0, card_w, ch), cy)])
        else:
            m = len(items)
            slot = frame.h / max(1, m)
            ch = max(12.0, min(48.0, slot * 0.80))
            row: list[tuple[SlotView, FramePt, float]] = []
            for i, s in enumerate(items):
                cy = frame.y + slot * (i + 0.5)
                row.append((s, FramePt(col_x[li], cy - ch / 2.0, card_w, ch), cy))
            placed.append(row)

    index: dict[str, tuple[int, int, float]] = {}
    for li, row in enumerate(placed):
        for ci, (s, _f, cy) in enumerate(row):
            if s.slot_id:
                index.setdefault(s.slot_id, (li, ci, cy))

    links: list[tuple[int, int, int]] = []
    for li in range(1, k):
        pars = placed[li - 1]
        kids = placed[li]
        for ci, (s, _f, _cy) in enumerate(kids):
            pi: int | None = None
            if s.parent_id and s.parent_id in index:
                p_li, p_ci, _ = index[s.parent_id]
                if p_li == li - 1:
                    pi = p_ci
            if pi is None:
                pi = int(math.floor(ci * len(pars) / len(kids))) if len(kids) > len(pars) else ci % len(pars)
            links.append((li, ci, pi))

    nodes: list[Any] = []
    for li, ci, pi in links:
        _ps, pf, pcy = placed[li - 1][pi]
        _cs, cf, ccy = placed[li][ci]
        nodes.append(
            rounded_elbow_path(
                f"{name}.elbow_{li}_{ci}", pf.x + pf.w, pcy, cf.x, ccy,
                r=4.0, stroke=th["muted"], width=0.75,
            )
        )

    if op_label is not None:
        for li, ci, pi in links:
            _ps, pf, _pcy = placed[li - 1][pi]
            _cs, cf, ccy = placed[li][ci]
            xm = (pf.x + pf.w + cf.x) / 2.0
            d = 15.0
            nodes.append(
                oval(
                    f"{name}.op_{li}_{ci}", FramePt(xm - d / 2.0, ccy - d / 2.0, d, d),
                    th["ground"], stroke_hex=th["ink"], stroke_width_pt=0.75,
                )
            )
            nodes.append(
                _wrapped_tb(
                    f"{name}.op_{li}_{ci}.txt", FramePt(xm - d / 2.0, ccy - d / 2.0, d, d),
                    op_label, th, 9.0, color=th["ink"], bold=True,
                    align="CENTER", valign="MIDDLE", atlas=atlas,
                )[0]
            )

    for li, row in enumerate(placed):
        for ci, (s, f, _cy) in enumerate(row):
            is_root = li == 0
            focal_ok = (is_root or s.emphasis)
            fill = th["focal"] if focal_ok else th["surface"]
            if is_root:
                nodes.append(round_tile(f"{name}.card_{li}_{ci}", f, fill, corner_radius_pt=3.5))
            else:
                nodes.append(
                    round_tile(
                        f"{name}.card_{li}_{ci}", f, fill, corner_radius_pt=3.0,
                        stroke_hex=None if focal_ok else th["muted"], stroke_width_pt=0.0 if focal_ok else 0.5,
                    )
                )
            inner = FramePt(f.x + (6.0 if not is_root else 3.0), f.y + 1.0, max(8.0, f.w - (12.0 if not is_root else 6.0)), max(8.0, f.h - 2.0))
            nodes.extend(
                _card_text(
                    f"{name}.card_{li}_{ci}", inner, s.label,
                    s.detail if f.h >= 30.0 else None, th,
                    fill=fill if focal_ok else None, atlas=atlas,
                    align="CENTER" if is_root else "LEFT",
                    label_pt=10.0 if is_root else 9.5, detail_pt=9.0,
                    pad=0.0 if is_root else 3.0, bold=True,
                )
            )
    return nodes


# ==========================================================================
# F7 · comparison-scorecard (true Harvey Balls + Value Curve)
# ==========================================================================


def _status_fill(text: str, th: Mapping[str, Any]) -> str:
    t = text.lower()
    if any(k in t for k in ("go", "yes", "priorit", "pass", "green", "advance", "invest")):
        return th["pos"]
    if any(k in t for k in ("no", "hold", "defer", "red", "reject", "stop", "exit")):
        return th["neg"]
    return th["ink"]


def _parse_matrix(text: str, n_rows: int, n_cols: int) -> list[list[str]] | None:
    """Parse a ``score_cell`` label like ``"3,2,4;4,4,3"`` into a cell matrix."""
    rows = [r.strip() for r in text.split(";") if r.strip()]
    if not rows:
        return None
    cells = [[c.strip() for c in r.split(",")] for r in rows]
    if any(len(r) != n_cols for r in cells):
        return None
    if len(cells) == 1 and n_rows > 1:
        cells = [list(cells[0]) for _ in range(n_rows)]
    if len(cells) != n_rows:
        return None
    flat = [c for r in cells for c in r]
    if not all(c == "" or c in ("—", "-") or c.replace(".", "", 1).replace("/", "", 1).isdigit() for c in flat):
        return None
    return cells


def _parse_statuses(label: str) -> list[str] | None:
    for sep in ("|", ";"):
        if sep in label:
            parts = [p.strip() for p in label.split(sep) if p.strip()]
            if len(parts) >= 2:
                return parts
    return None


def _score_value(token: str) -> tuple[int, int] | None:
    """Return ``(quarters_0_4, out_of)`` for a numeric score token, else ``None``."""
    tok = token.strip()
    if not tok:
        return None
    try:
        if "/" in tok:
            a, b = tok.split("/", 1)
            val, total = float(a), float(b)
        else:
            val, total = float(tok), 4.0
    except ValueError:
        return None
    total_i = max(1, int(round(total)))
    quarters = int(max(0, min(4, round(4.0 * val / total_i))))
    return quarters, total_i


def _value_curve_nodes(
    name: str, frame: FramePt, criteria: Sequence[SlotView], options: Sequence[SlotView],
    matrix: list[list[str]] | None, th: Mapping[str, Any], atlas: Any | None,
) -> list[Any]:
    """Blue-Ocean style multi-attribute value curve with direct end labels."""
    nodes: list[Any] = []
    n_rows, n_opts = len(criteria), len(options)
    label_w = min(max(80.0, frame.w * 0.24), 190.0)
    right_margin = min(max(70.0, frame.w * 0.16), 150.0)
    bottom_h = 26.0
    top = frame.y + 6.0
    plot_x = frame.x + label_w
    plot_w = max(30.0, frame.w - label_w - right_margin)
    plot_h = max(20.0, frame.h - bottom_h - 6.0)

    def y_of(v: float) -> float:
        return top + plot_h - (v / 4.0) * plot_h

    xs = [plot_x + (plot_w * (i / max(1, n_rows - 1)) if n_rows > 1 else plot_w / 2.0) for i in range(n_rows)]
    for tick in range(5):
        gy = y_of(float(tick))
        nodes.append(rect(f"{name}.grid_{tick}", FramePt(plot_x, gy - 0.25, plot_w, 0.5), th["muted"], fill_opacity=0.45))
        nodes.append(_tb(f"{name}.ytick_{tick}", FramePt(frame.x, max(frame.y, gy - 12.0), label_w - 8.0, 11.0), [(str(tick), 9.0, th["muted"], False)], th, align="RIGHT", valign="BOTTOM"))

    if matrix is None:
        nodes.append(
            _wrapped_tb(
                f"{name}.empty", FramePt(plot_x, top + plot_h / 2.0 - 10.0, plot_w, 22.0),
                "No score matrix supplied for the value curve", th, 9.5, color=th["muted"],
                align="CENTER", valign="MIDDLE", atlas=atlas,
            )[0]
        )
        return nodes

    end_points: list[tuple[float, str, bool, str]] = []
    for oi, opt in enumerate(options):
        pts: list[tuple[float, float]] = []
        for ri in range(min(n_rows, len(matrix))):
            token = matrix[ri][oi] if oi < len(matrix[ri]) else ""
            sv = _score_value(token)
            if sv is None:
                continue
            val = sv[0] * sv[1] / 4.0
            pts.append((xs[ri], y_of(val)))
        focal_opt = bool(opt.emphasis)
        color = th["focal"] if focal_opt else th["ramp"][min(len(th["ramp"]) - 1, 2 + (oi % 2))]
        if len(pts) >= 2:
            cmds_pts = pts
            x0 = min(p[0] for p in cmds_pts)
            y0 = min(p[1] for p in cmds_pts)
            x1 = max(p[0] for p in cmds_pts)
            y1 = max(p[1] for p in cmds_pts)
            frame_ = FramePt(x0, y0, max(0.5, x1 - x0), max(0.5, y1 - y0))
            cmds = [{"cmd": "M" if i == 0 else "L", "pts": [round(px - x0, 2), round(py - y0, 2)]} for i, (px, py) in enumerate(cmds_pts)]
            nodes.append(bezier_path(f"{name}.curve_{oi}", frame_, cmds, stroke_hex=color, stroke_width_pt=2.0 if focal_opt else 1.2))
        for pi, (px, py) in enumerate(pts):
            nodes.append(oval(f"{name}.pt_{oi}_{pi}", FramePt(px - 2.4, py - 2.4, 4.8, 4.8), color))
        if pts:
            end_points.append((pts[-1][1], opt.label, focal_opt, color))

    # direct end-of-line labels stacked without overlap (right margin)
    gap = 12.0
    end_points.sort(key=lambda t: t[0])
    ys: list[float] = []
    for desired, _lbl, _f, _c in end_points:
        ys.append(desired if not ys else max(desired, ys[-1] + gap))
    overflow = (ys[-1] if ys else 0.0) - (top + plot_h - 4.0)
    if overflow > 0:
        ys = [y - overflow for y in ys]
        for i in range(len(ys) - 2, -1, -1):
            ys[i] = min(ys[i], ys[i + 1] - gap)
    lx = plot_x + plot_w + 8.0
    lw = max(24.0, frame.x + frame.w - lx)
    for i, ((_ey, lbl, focal_opt, color), y) in enumerate(zip(end_points, ys)):
        nodes.append(
            _wrapped_tb(
                f"{name}.serieslab_{i}", FramePt(lx, y - 6.0, lw, 12.0), lbl, th, 9.0,
                color=color if focal_opt else th["ink"], bold=focal_opt,
                align="LEFT", valign="MIDDLE", atlas=atlas,
            )[0]
        )

    # criteria labels along the bottom, slots aligned to x positions
    slot_w = (plot_w + plot_w / max(1, n_rows - 1)) / max(1, n_rows) if n_rows > 1 else plot_w
    for ri, crit in enumerate(criteria):
        lx0 = min(max(frame.x, xs[ri] - slot_w / 2.0), frame.x + frame.w - slot_w)
        nodes.append(
            _wrapped_tb(
                f"{name}.crit_{ri}", FramePt(lx0 + 1.0, top + plot_h + 4.0, max(10.0, slot_w - 2.0), bottom_h - 4.0),
                crit.label, th, 9.0, color=th["ink"], bold=crit.emphasis,
                align="CENTER", valign="TOP", atlas=atlas,
            )[0]
        )
    return nodes


def solve_comparison_scorecard(slots: Sequence[SlotView], tokens: StyleProfile, frame: FramePt, *, name: str, atlas: Any | None = None) -> list[Any]:
    th = _theme(tokens)
    criteria = _by_role(slots, "criterion")
    options = _by_role(slots, "option")
    scores = [s for s in slots if s.role in ("score_cell", "score")]
    pills = _by_role(slots, "status_pill")
    extras = [s for s in slots if s.role not in ("criterion", "option", "score_cell", "status_pill", "score")]
    if not criteria:
        criteria = extras or [SlotView("c0", "criterion", "")]
    if not options:
        options = [SlotView("o0", "option", "Option")]
        extras = []
    n_rows, n_opts = len(criteria), len(options)
    matrix = _parse_matrix(scores[0].label, n_rows, n_opts) if scores else None

    value_curve = any((s.style or "").strip().lower() in ("value-curve", "value_curve", "valuecurve") for s in list(criteria) + list(options))
    if value_curve:
        return _value_curve_nodes(name, frame, criteria, options, matrix, th, atlas)

    row_statuses: list[str] | None = None
    if pills:
        if len(pills) >= n_rows:
            row_statuses = [p.label for p in pills[:n_rows]]
        else:
            row_statuses = _parse_statuses(pills[0].label)
            if row_statuses is not None and len(row_statuses) < n_rows:
                row_statuses = None
    has_pill_col = row_statuses is not None and len(row_statuses) >= n_rows

    legend_parts: list[str] = []
    if scores and matrix is None:
        legend_parts.append(scores[0].label)
    if pills and not has_pill_col:
        legend_parts.append(pills[0].label)
    legend_h = 15.0 if legend_parts else 0.0
    grid_h = frame.h - (legend_h + 5.0 if legend_parts else 0.0)

    crit_w = frame.w * (0.26 if has_pill_col else 0.28)
    pill_w = frame.w * 0.13 if has_pill_col else 0.0
    opts_w = frame.w - crit_w - pill_w
    col_w = opts_w / n_opts
    header_h = min(28.0, max(18.0, grid_h / (n_rows + 1.0) * 0.9))
    row_h = max(12.0, (grid_h - header_h) / n_rows)

    nodes: list[Any] = []
    for oi, opt in enumerate(options):
        f = FramePt(frame.x + crit_w + oi * col_w + 1.0, frame.y, col_w - 2.0, header_h - 2.0)
        opt_focal = opt.emphasis
        fill = th["focal"] if opt_focal else th["surface"]
        nodes.append(round_tile(f"{name}.opt_{oi}", f, fill, corner_radius_pt=2.5))
        nodes.append(
            _wrapped_tb(
                f"{name}.opt_{oi}.label", FramePt(f.x + 4.0, f.y + 1.0, max(8.0, f.w - 8.0), max(8.0, f.h - 2.0)),
                opt.label, th, 9.5, color=_on_fill(fill) if opt_focal else th["ink"], bold=True,
                align="CENTER", valign="MIDDLE", atlas=atlas,
            )[0]
        )
    if has_pill_col:
        pf = FramePt(frame.x + crit_w + opts_w + 1.0, frame.y, pill_w - 2.0, header_h - 2.0)
        nodes.append(rect(f"{name}.pill_head", pf, th["ink"]))
        nodes.append(_wrapped_tb(f"{name}.pill_head.label", FramePt(pf.x + 2.0, pf.y, max(8.0, pf.w - 4.0), pf.h), "Status", th, 9.0, color="#FFFFFF", bold=True, align="CENTER", valign="MIDDLE", atlas=atlas)[0])

    for ri, crit in enumerate(criteria):
        ry = frame.y + header_h + ri * row_h
        # 1.5pt vertical inset keeps the criterion label clear of the 0.4pt row
        # hairline drawn on both band boundaries (no 0.2pt boundary touch).
        cf = FramePt(frame.x, ry + 1.5, crit_w - 4.0, max(6.0, row_h - 3.0))
        nodes.append(
            _wrapped_tb(
                f"{name}.crit_{ri}", cf, crit.label, th, 9.5, color=th["ink"], bold=crit.emphasis,
                align="LEFT", valign="MIDDLE", atlas=atlas,
            )[0]
        )
        nodes.append(hairline_rule(f"{name}.rule_{ri}", frame.x, ry + row_h, frame.x + frame.w, ry + row_h, th["muted"], width_pt=0.4))
        for oi in range(n_opts):
            cf2 = FramePt(frame.x + crit_w + oi * col_w, ry, col_w, row_h)
            token = (matrix[ri][oi] if matrix is not None and ri < len(matrix) and oi < len(matrix[ri]) else "").strip()
            sv = _score_value(token) if token else None
            r_ball = min(9.5, max(5.0, min(row_h * 0.34, col_w * 0.13)))
            ball_ink = th["focal"] if options[oi].emphasis else th["ink"]
            if sv is not None:
                quarters, _total = sv
                nodes.extend(
                    harvey_ball_nodes(
                        f"{name}.h_{ri}_{oi}", cf2.x + col_w / 2.0, ry + row_h / 2.0, r_ball, quarters,
                        ink=ball_ink, ground=th["ground"], ring=th["muted"],
                    )
                )
            elif token and token not in ("—", "-"):
                nodes.append(
                    _wrapped_tb(
                        f"{name}.cell_{ri}_{oi}", FramePt(cf2.x + 4.0, ry + 1.5, max(8.0, col_w - 8.0), max(6.0, row_h - 3.0)),
                        token, th, 9.0, color=th["ink"], bold=False,
                        align="CENTER", valign="MIDDLE", atlas=atlas,
                    )[0]
                )
            else:
                nodes.extend(
                    harvey_ball_nodes(
                        f"{name}.h_{ri}_{oi}", cf2.x + col_w / 2.0, ry + row_h / 2.0, r_ball, 0,
                        ink=ball_ink, ground=th["ground"], ring=th["muted"],
                    )
                )
        if has_pill_col and row_statuses is not None:
            pill_txt = row_statuses[ri]
            pw = pill_w - 8.0
            ph = min(16.0, max(10.0, row_h - 6.0))
            px = frame.x + crit_w + opts_w + 4.0
            py = ry + (row_h - ph) / 2.0
            fill = _status_fill(pill_txt, th)
            nodes.append(round_tile(f"{name}.status_{ri}", FramePt(px, py, pw, ph), fill, corner_radius_pt=ph / 2.0))
            nodes.append(
                _wrapped_tb(
                    f"{name}.status_{ri}.txt", FramePt(px + 3.0, py, max(8.0, pw - 6.0), ph),
                    pill_txt, th, 9.0, color=_on_fill(fill), bold=True,
                    align="CENTER", valign="MIDDLE", atlas=atlas,
                )[0]
            )

    if legend_parts:
        ly = frame.y + frame.h - legend_h
        half_w = frame.w * 0.56
        nodes.append(
            _wrapped_tb(
                f"{name}.legend", FramePt(frame.x, ly, half_w, legend_h),
                "  ·  ".join(legend_parts), th, 9.0, color=th["muted"],
                align="LEFT", valign="MIDDLE", atlas=atlas,
            )[0]
        )
        if pills and not has_pill_col:
            nodes.append(
                _wrapped_tb(
                    f"{name}.status_legend", FramePt(frame.x + half_w + 4.0, ly, max(8.0, frame.w - half_w - 4.0), legend_h),
                    str(pills[0].label), th, 9.0, color=th["muted"],
                    align="LEFT", valign="MIDDLE", atlas=atlas,
                )[0]
            )
    return nodes


# ==========================================================================
# F8 · structured-bento-canvas (single focal <=12% + 9-block BMC grid)
# ==========================================================================

_BMC_REGIONS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("partners", ("partner",)),
    ("activities", ("activit",)),
    ("resources", ("resource",)),
    ("value", ("value-prop", "value prop", "proposition", "value proposition")),
    ("relationships", ("relationship",)),
    ("channels", ("channel",)),
    ("segments", ("segment",)),
    ("costs", ("cost",)),
    ("revenue", ("revenue",)),
)


def _match_bmc_regions(slots: Sequence[SlotView]) -> dict[str, SlotView] | None:
    regions: dict[str, SlotView] = {}
    for s in slots:
        hay = f"{s.slot_id} {s.label}".lower()
        matched: str | None = None
        for region, keys in _BMC_REGIONS:
            if any(k in hay for k in keys):
                matched = region
                break
        if matched is None or matched in regions:
            return None
        regions[matched] = s
    return regions if len(regions) == 9 else None


def _bento_tile(
    name: str, frame: FramePt, slot: SlotView, th: Mapping[str, Any],
    *, focal: bool, atlas: Any | None, label_pt: float = 9.5, align: str = "LEFT",
) -> list[Any]:
    fill = th["focal"] if focal else th["surface"]
    fg = _on_fill(fill) if focal else th["ink"]
    nodes: list[Any] = [
        round_tile(
            f"{name}", frame, fill, corner_radius_pt=4.0,
            stroke_hex=None if focal else th["muted"], stroke_width_pt=0.0 if focal else 0.5,
        )
    ]
    inner = FramePt(frame.x + 6.0, frame.y + 6.0, max(8.0, frame.w - 12.0), max(8.0, frame.h - 12.0))
    lpt, dpt = _harmonize([label_pt, PEER_MIN_PT])
    if slot.detail and inner.h >= 34.0 and inner.w >= 54.0:
        lh = max(12.0, inner.h * 0.44)
        lsize, llines = _fit_block(slot.label, inner.w, lh, lpt, bold=True, atlas=atlas)
        dsize, dlines = _fit_block(slot.detail, inner.w, max(8.0, inner.h - lh - 2.0), dpt, atlas=atlas)
        nodes.append(_tb(f"{name}.label", FramePt(inner.x, inner.y, inner.w, lh), [(ln, lsize, fg, True) for ln in llines], th, align=align, valign="BOTTOM"))
        nodes.append(_tb(f"{name}.detail", FramePt(inner.x, inner.y + lh + 2.0, inner.w, max(8.0, inner.h - lh - 2.0)), [(ln, dsize, _sub_on(fill) if focal else "#5B6770", False) for ln in dlines], th, align=align, valign="TOP"))
    else:
        size, lines = _fit_block(slot.label, inner.w, inner.h, lpt, bold=True, atlas=atlas)
        nodes.append(_tb(f"{name}.label", inner, [(ln, size, fg, True) for ln in lines], th, align=align, valign="MIDDLE"))
    return nodes


def solve_structured_bento_canvas(slots: Sequence[SlotView], tokens: StyleProfile, frame: FramePt, *, name: str, atlas: Any | None = None) -> list[Any]:
    th = _theme(tokens)
    heroes = _by_role(slots, "zone_hero")
    footers = _by_role(slots, "zone_footer")
    supports = _by_role(slots, "zone_support") + [
        s for s in slots if s.role not in ("zone_hero", "zone_support", "zone_footer")
    ]
    blocks = heroes + supports
    canvas_area = frame.w * frame.h
    nodes: list[Any] = []
    gap = 8.0
    footer_h = 26.0 if footers else 0.0
    avail_h = frame.h - (footer_h + gap if footers else 0.0)

    # ---- exact 9-block Business Model Canvas asymmetric grid ------------
    regions = _match_bmc_regions(blocks) if len(blocks) == 9 else None
    if regions is not None:
        g = 6.0
        upper_h = (avail_h - g) * 0.60
        lower_h = avail_h - upper_h - g
        col_w = (frame.w - 4.0 * g) / 5.0
        x0, y0 = frame.x, frame.y
        half_h = (upper_h - g) / 2.0
        pos: dict[str, FramePt] = {
            "partners": FramePt(x0, y0, col_w, upper_h),
            "activities": FramePt(x0 + (col_w + g), y0, col_w, half_h),
            "resources": FramePt(x0 + (col_w + g), y0 + half_h + g, col_w, half_h),
            "value": FramePt(x0 + 2.0 * (col_w + g), y0, col_w, upper_h),
            "relationships": FramePt(x0 + 3.0 * (col_w + g), y0, col_w, half_h),
            "channels": FramePt(x0 + 3.0 * (col_w + g), y0 + half_h + g, col_w, half_h),
            "segments": FramePt(x0 + 4.0 * (col_w + g), y0, col_w, upper_h),
            "costs": FramePt(x0, y0 + upper_h + g, (frame.w - g) / 2.0, lower_h),
            "revenue": FramePt(x0 + (frame.w - g) / 2.0 + g, y0 + upper_h + g, (frame.w - g) / 2.0, lower_h),
        }
        focal_slot = next((s for s in blocks if s.emphasis), None)
        for key, slot in regions.items():
            f = pos[key]
            focal = (slot is focal_slot) and _focal_allowed(f, canvas_area)
            nodes.extend(
                _bento_tile(
                    f"{name}.bmc_{key}", f, slot, th, focal=focal, atlas=atlas,
                    label_pt=10.0 if key == "value" else 9.5,
                )
            )
        for i, s in enumerate(footers[:2]):
            fy = frame.y + frame.h - footer_h
            f = FramePt(frame.x, fy, frame.w, footer_h)
            focal = s.emphasis and _focal_allowed(f, canvas_area)
            fill = th["focal"] if focal else th["ink"]
            nodes.append(round_tile(f"{name}.footer_{i}", f, fill, corner_radius_pt=2.5))
            nodes.append(
                _wrapped_tb(
                    f"{name}.footer_{i}.label", FramePt(f.x + 10.0, f.y, frame.w - 20.0, footer_h),
                    s.label, th, 9.5, color=_on_fill(fill), bold=True,
                    align="LEFT", valign="MIDDLE", atlas=atlas,
                )[0]
            )
        return nodes

    # ---- generic asymmetric bento ---------------------------------------
    # The single focal slot is capped at <= 12 % of the canvas area: the hero
    # column is sized so its focal fill stays inside the cap, otherwise it
    # falls back to a neutral surface with an ink keyline.
    focal_slot = next((s for s in blocks if s.emphasis), None)
    if heroes and supports:
        cap_w = (0.12 * canvas_area) / max(1.0, avail_h / len(heroes))
        hero_w = min(frame.w * 0.36, max(96.0, cap_w))
    else:
        hero_w = frame.w if heroes else 0.0

    if heroes:
        hx = frame.x
        hh = avail_h / len(heroes) - (gap if len(heroes) > 1 else 0.0)
        for i, s in enumerate(heroes):
            f = FramePt(hx, frame.y + i * (hh + gap), hero_w, hh)
            focal = (s is focal_slot) and _focal_allowed(f, canvas_area)
            fill = th["focal"] if focal else th["surface"]
            nodes.append(
                round_tile(
                    f"{name}.hero_{i}", f, fill, corner_radius_pt=4.0,
                    stroke_hex=None if focal else th["ink"], stroke_width_pt=0.0 if focal else 0.75,
                )
            )
            inner = FramePt(f.x + 12.0, f.y + 10.0, max(10.0, f.w - 24.0), max(10.0, hh - 20.0))
            fg = _on_fill(fill) if focal else th["ink"]
            if s.detail and hh >= 80.0:
                lh = inner.h * 0.44
                lsize, llines = _fit_block(s.label, inner.w, lh, 14.0, bold=True, atlas=atlas)
                dsize, dlines = _fit_block(s.detail, inner.w, max(10.0, inner.h - lh - 4.0), PEER_MIN_PT, atlas=atlas)
                nodes.append(_tb(f"{name}.hero_{i}.label", FramePt(inner.x, inner.y, inner.w, lh), [(ln, lsize, fg, True) for ln in llines], th, align="LEFT", valign="BOTTOM"))
                nodes.append(_tb(f"{name}.hero_{i}.detail", FramePt(inner.x, inner.y + lh + 4.0, inner.w, max(10.0, inner.h - lh - 4.0)), [(ln, dsize, _sub_on(fill) if focal else "#5B6770", False) for ln in dlines], th, align="LEFT", valign="TOP"))
            else:
                size, lines = _fit_block(s.label, inner.w, inner.h, 13.0, bold=True, atlas=atlas)
                nodes.append(_tb(f"{name}.hero_{i}.label", inner, [(ln, size, fg, True) for ln in lines], th, align="LEFT", valign="MIDDLE"))

    if supports:
        sx = frame.x + hero_w + ((gap) if (hero_w and hero_w < frame.w) else 0.0)
        sw = frame.w - hero_w - (gap if (hero_w and hero_w < frame.w) else 0.0)
        n = len(supports)
        cols = 2 if n <= 4 else 3
        row_count = int(math.ceil(n / cols))
        base, extra = divmod(n, row_count)
        tile_h = (avail_h - gap * (row_count - 1)) / row_count
        cursor = 0
        for r in range(row_count):
            in_row = base + (1 if r < extra else 0)
            tw = (sw - gap * (in_row - 1)) / in_row
            for c in range(in_row):
                s = supports[cursor]
                f = FramePt(sx + c * (tw + gap), frame.y + r * (tile_h + gap), tw, tile_h)
                focal = (s is focal_slot) and _focal_allowed(f, canvas_area)
                nodes.extend(_bento_tile(f"{name}.tile_{cursor}", f, s, th, focal=focal, atlas=atlas, label_pt=9.5))
                cursor += 1

    for i, s in enumerate(footers[:2]):
        fy = frame.y + frame.h - footer_h + (0.0 if len(footers) == 1 else i * (footer_h / 2.0))
        fh = footer_h if len(footers) == 1 else footer_h / 2.0 - 1.0
        f = FramePt(frame.x, fy, frame.w, fh)
        focal = (s is focal_slot) and _focal_allowed(f, canvas_area)
        fill = th["focal"] if focal else th["ink"]
        nodes.append(round_tile(f"{name}.footer_{i}", f, fill, corner_radius_pt=2.5))
        nodes.append(
            _wrapped_tb(
                f"{name}.footer_{i}.label", FramePt(f.x + 10.0, f.y, frame.w - 20.0, fh),
                s.label, th, 9.5, color=_on_fill(fill), bold=True,
                align="LEFT", valign="MIDDLE", atlas=atlas,
            )[0]
        )
    return nodes


# --------------------------------------------------------------------------
# Dispatcher
# --------------------------------------------------------------------------

TOPOLOGIES: dict[str, Callable[..., Any]] = {
    "temple-house": solve_temple_house,
    "matrix-grid": solve_matrix_grid,
    "cyclic-flywheel": solve_cyclic_flywheel,
    "hub-and-network": solve_hub_and_network,
    "stage-chain-chevron": solve_stage_chain_chevron,
    "cascade-tree": solve_cascade_tree,
    "comparison-scorecard": solve_comparison_scorecard,
    "structured-bento-canvas": solve_structured_bento_canvas,
}

TOPOLOGY_IDS: tuple[str, ...] = tuple(TOPOLOGIES)


def _as_slot_view(sl: Any) -> SlotView:
    if isinstance(sl, SlotView):
        return sl
    if isinstance(sl, Mapping):
        raw_items = sl.get("items") or ()
        if isinstance(raw_items, (str, bytes)):
            raw_items = (raw_items,)
        return SlotView(
            slot_id=str(sl.get("slot_id", "")),
            role=str(sl.get("role", "")),
            label=str(sl.get("label", "")),
            detail=(str(sl["detail"]) if sl.get("detail") not in (None, "") else None),
            emphasis=bool(sl.get("emphasis", False)),
            items=tuple(raw_items),
            style=(str(sl["style"]) if sl.get("style") not in (None, "") else None),
            parent_id=(str(sl["parent_id"]) if sl.get("parent_id") not in (None, "") else None),
        )
    raw_items = getattr(sl, "items", ()) or ()
    return SlotView(
        slot_id=str(getattr(sl, "slot_id", "")),
        role=str(getattr(sl, "role", "")),
        label=str(getattr(sl, "label", "")),
        detail=getattr(sl, "detail", None),
        emphasis=bool(getattr(sl, "emphasis", False)),
        items=tuple(raw_items),
        style=getattr(sl, "style", None),
        parent_id=getattr(sl, "parent_id", None),
    )


def _harmonize_peers(nodes: Sequence[Any]) -> None:
    """PeerFontHarmonizer post-pass: sibling slot text boxes share one size >= 9.0pt.

    Peer groups are derived from node names with numeric indices collapsed
    (``pillar_0.label`` / ``pillar_3.label`` -> ``pillar_#.label``).
    """
    groups: dict[str, list[Any]] = {}
    for n in nodes:
        if getattr(n, "kind", None) != "textbox" or not getattr(n, "paragraphs", None):
            continue
        key = re.sub(r"\d+", "#", str(n.name))
        runs = [r for par in n.paragraphs for r in par.runs if str(r.text).strip()]
        groups.setdefault(key, []).extend(runs)
    for runs in groups.values():
        if not runs:
            continue
        target = max(PEER_MIN_PT, PeerFontHarmonizer.harmonize([r.size_pt for r in runs])[0])
        for r in runs:
            r.size_pt = max(PEER_MIN_PT, float(target))
            if r.script == "CJK":
                r.italic = False


def compile_topology(
    topology_id: str,
    slots: Sequence[SlotView | Mapping[str, Any]],
    tokens: StyleProfile,
    frame: FramePt | Sequence[float] | None = None,
    *,
    title: str | None = None,
    name: str = "fw",
    font_atlas: Any | None = None,
) -> Any:
    """Compile semantic slots into a ``group`` SceneNode for *topology_id*."""
    if topology_id not in TOPOLOGIES:
        raise KeyError(f"Unknown framework topology {topology_id!r}; expected {sorted(TOPOLOGIES)}")
    views = [_as_slot_view(sl) for sl in slots]

    outer = _frame_of(frame)
    th = _theme(tokens)
    children: list[Any] = []
    body = outer
    if title:
        th_h = 24.0
        children.append(
            _tb(
                f"{name}.title", FramePt(outer.x, outer.y, outer.w, th_h),
                [(str(title), 12.0, th["ink"], True)], th, align="LEFT", valign="BOTTOM",
            )
        )
        body = FramePt(outer.x, outer.y + th_h + 4.0, outer.w, max(4.0, outer.h - th_h - 4.0))
    rendered = TOPOLOGIES[topology_id](views, tokens, body, name=f"{name}.body", atlas=font_atlas)
    _harmonize_peers(rendered)
    children.extend(rendered)
    return group(name, outer, children)
