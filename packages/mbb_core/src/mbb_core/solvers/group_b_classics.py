"""Group B · Classic MBB, Economist & analytical quantitative solvers (``B1..B9``).

All 12 Group B solvers (``B1..B8`` plus advanced variants ``B1b``,
``B2b``, ``B7b``, ``B9``) conform to the unified ``SolverFn`` signature::

    solve(data, frame, profile, *, annotations=None, node_prefix="exhibit") -> list[SceneNode]

and are automatically registered in :mod:`mbb_core.solvers.registry` on import.
Legacy ``(spec, data, tokens, font_atlas=None) -> SceneNode`` calls on ``B1..B8``
remain supported via dual-dispatch for backward compatibility.

Every solver wires the 3-layer annotation stack (``underlay -> marks -> overlay``),
exposes an ``anchor_map`` to declarative analytical annotations, and stamps
``SceneNode.data_metric`` on quantitative marks for Gate 2 Tufte Lie-Factor checks.
"""

from __future__ import annotations

import datetime as _dt
import math
from typing import Any, Callable, Mapping, Sequence

from ..ir import (
    ChartSeries,
    DualScriptRun,
    FramePt,
    Paragraph,
    SceneNode,
    bezier_path,
    group,
    hairline_rule,
    native_chart_slot,
    oval,
    rect,
    round_tile,
    textbox,
)
from ..tokens.font_atlas import is_cjk_char
from ..tokens.oklch import relative_luminance
from ..tokens.profiles import StyleProfile
from .annotations import AnnotationContext, build_avg_value_pointer, render_annotations
from .registry import register_solver

__all__ = [
    "SOLVERS",
    "SOLVER_IDS",
    "SOLVER_IDS_V2",
    "register_all",
    "harvey_ball_node",
    "solve_waterfall",
    "solve_segmented_waterfall",
    "solve_marimekko",
    "solve_unit_mekko",
    "solve_dumbbell",
    "solve_bar_table",
    "solve_economist_line",
    "solve_cost_curve",
    "solve_diverging",
    "solve_butterfly_tornado",
    "solve_quant_tree",
    "solve_consulting_gantt",
]

# --------------------------------------------------------------------------
# Theme + measurement helpers
# --------------------------------------------------------------------------


def _hex_rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def _on_fill(fill_hex: str) -> str:
    """Return the legible foreground (#FFFFFF or ink) for a fill colour."""
    return "#FFFFFF" if relative_luminance(fill_hex) < 0.42 else "#111111"


def _theme(tokens: StyleProfile) -> dict[str, Any]:
    try:
        sem = tokens.brand_engine().semantic
        pos, neg = sem.positive_hex, sem.negative_hex
    except Exception:  # pragma: no cover - defensive only
        pos, neg = "#0F766E", "#9F1239"
    ramp = list(tokens.sequential_ramp) or [tokens.recessed_surface_hex]
    return {
        "ink": tokens.primary_ink_hex,
        "muted": tokens.muted_fill_hex,
        "focal": tokens.focal_accent_hex,
        "surface": tokens.recessed_surface_hex,
        "ground": tokens.canvas_ground_hex,
        "ramp": ramp,
        "pos": pos,
        "neg": neg,
        "body_latin": tokens.fonts.body_latin_primary,
        "body_ea": tokens.fonts.body_ea_primary,
        "head_latin": tokens.fonts.headline_latin_primary,
        "head_ea": tokens.fonts.headline_ea_primary,
    }


def _measure(
    text: str, size_pt: float, *, bold: bool = False, atlas: Any | None = None
) -> float:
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


def _fit(
    text: str,
    max_w: float,
    size_pt: float,
    *,
    bold: bool = False,
    atlas: Any | None = None,
    max_lines: int = 1,
) -> str:
    text = " ".join(str(text).split())
    budget = max_w * max_lines
    if _measure(text, size_pt, bold=bold, atlas=atlas) <= budget:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if _measure(text[:mid] + "…", size_pt, bold=bold, atlas=atlas) <= budget:
            lo = mid
        else:
            hi = mid - 1
    return (text[:lo].rstrip() + "…") if lo > 0 else "…"


def _runs(
    text: str,
    size_pt: float,
    color_hex: str,
    tokens: dict[str, Any],
    *,
    bold: bool = False,
    headline: bool = False,
) -> list[DualScriptRun]:
    latin = tokens["head_latin"] if headline else tokens["body_latin"]
    ea = tokens["head_ea"] if headline else tokens["body_ea"]
    size_pt = max(6.5, float(size_pt))
    runs: list[DualScriptRun] = []
    buf: list[str] = []
    current: str | None = None
    for ch in str(text):
        script = "CJK" if is_cjk_char(ch) else "LATIN_NUMERAL"
        if current is None:
            current = script
        elif script != current:
            runs.append(DualScriptRun("".join(buf), current, latin, ea, size_pt, color_hex, bold=bold))
            buf = []
            current = script
        buf.append(ch)
    if buf:
        runs.append(
            DualScriptRun("".join(buf), current or "LATIN_NUMERAL", latin, ea, size_pt, color_hex, bold=bold)
        )
    return runs


def _text_node(
    name: str,
    frame: FramePt | Sequence[float],
    lines: Sequence[tuple[str, float, str, bool]],
    tokens: dict[str, Any],
    *,
    align: str = "LEFT",
    valign: str = "MIDDLE",
    leading: float = 1.12,
    word_wrap: bool = True,
) -> Any:
    """One text-box carrying ``lines`` = [(text, size, colour, bold), ...]."""
    paras: list[Paragraph] = []
    for idx, (text, size, color, bold) in enumerate(lines):
        if not str(text).strip():
            continue
        paras.append(
            Paragraph(
                runs=_runs(str(text), size, color, tokens, bold=bold),
                align=align,
                leading_mult=leading,
                space_before_pt=0.0 if idx == 0 else 1.0,
            )
        )
    if not paras:
        paras = [Paragraph(runs=_runs(" ", 8.0, tokens["ink"], tokens), align=align)]
    return textbox(
        name,
        frame,
        paragraphs=paras,
        valign=valign,
        word_wrap=word_wrap,
        align=align,
    )


def _frame_of(spec: Mapping[str, Any], key: str = "frame") -> FramePt:
    raw = spec.get(key)
    if raw is None:
        return FramePt(0.0, 0.0, 960.0, 540.0)
    if isinstance(raw, FramePt):
        return raw
    x, y, w, h = (float(v) for v in raw)
    return FramePt(x, y, w, h)


def _canvas(spec: Mapping[str, Any], tokens: dict[str, Any]):
    """Split the spec frame into a body frame and an optional title node."""
    outer = _frame_of(spec)
    title = spec.get("title")
    root_name = str(spec.get("name") or "b.solver")
    head: Any = None
    body = outer
    if title:
        th = float(spec.get("title_h") or 24.0)
        head = _text_node(
            f"{root_name}.title",
            FramePt(outer.x, outer.y, outer.w, th),
            [(str(title), 12.0, tokens["ink"], True)],
            tokens,
            valign="BOTTOM",
        )
        body = FramePt(outer.x, outer.y + th + 4.0, outer.w, max(4.0, outer.h - th - 4.0))
    return root_name, body, head


def _round(value: float, digits: int = 2) -> float:
    return round(float(value), digits)


def _fmt_number(value: float, digits: int = 1) -> str:
    if abs(value) >= 1000:
        return f"{value:,.0f}"
    return f"{value:,.{digits}f}".rstrip("0").rstrip(".")


def _fmt_variance(value: float, digits: int = 1) -> str:
    prefix = "+" if value > 0 else ("−" if value < 0 else "")
    return f"{prefix}{_fmt_number(abs(value), digits)}"


def _wrap_nodes(root_name: str, frame: FramePt, tokens: dict[str, Any], body: list[Any], head: Any | None) -> Any:
    children = ([head] if head is not None else []) + body
    return group(root_name, frame, children)


def _hairline(name: str, x1: float, y1: float, x2: float, y2: float, color: str, *, width: float = 0.6, dash: str = "solid") -> Any:
    node = hairline_rule(name, x1, y1, x2, y2, color, width_pt=width, dash=dash)
    if dash != "solid":
        # Axis-aligned hairline_rule collapses to a filled flat rect and drops
        # stroke_dash; re-express as a vector stroke so the dash survives.
        f = node.frame
        node = bezier_path(
            name,
            f,
            [{"cmd": "M", "pts": [_round(x1 - f.x, 3), _round(y1 - f.y, 3)]},
             {"cmd": "L", "pts": [_round(x2 - f.x, 3), _round(y2 - f.y, 3)]}],
            stroke_hex=color,
            stroke_width_pt=width,
        )
        node.stroke_dash = dash
    return node


def _polyline(name: str, pts: Sequence[tuple[float, float]], color: str, *, width: float = 1.0, dash: str = "solid", data_metric: dict[str, Any] | None = None) -> Any:
    """Straight polyline routed via a ``bezier_path`` M/L command list."""
    x0 = min(p[0] for p in pts)
    y0 = min(p[1] for p in pts)
    x1 = max(p[0] for p in pts)
    y1 = max(p[1] for p in pts)
    frame = FramePt(x0, y0, max(0.5, x1 - x0), max(0.5, y1 - y0))
    cmds = []
    for i, (x, y) in enumerate(pts):
        cmds.append({"cmd": "M" if i == 0 else "L", "pts": [_round(x - x0, 3), _round(y - y0, 3)]})
    node = bezier_path(name, frame, cmds, stroke_hex=color, stroke_width_pt=width, data_metric=data_metric)
    if dash != "solid":
        node.stroke_dash = dash
    return node


_CURRENCY_PREFIXES = ("$", "€", "£", "¥", "US$", "RMB", "CNY", "USD", "EUR")


def _format_val(value: float, fmt: str = "", *, signed: bool = False, digits: int = 1) -> str:
    """Format a numeric label cleanly without double-printing prefix/suffix."""
    fmt_s = str(fmt or "").strip()
    if signed:
        sign = "+" if value > 0 else ("−" if value < 0 else "")
        mag = _fmt_number(abs(value), digits)
        num_str = f"{sign}{mag}"
    else:
        sign = "−" if value < 0 else ""
        mag = _fmt_number(abs(value), digits)
        num_str = f"{sign}{mag}" if value < 0 else mag

    if not fmt_s:
        return num_str
    if "{" in fmt_s and "}" in fmt_s:
        # Handle both string templates ("{val}", "{}") and numeric templates ("${v:.0f}M", "{:.1f}%")
        try:
            formatted = fmt_s.format(abs(value), v=abs(value), val=abs(value), value=abs(value))
            if sign and not formatted.startswith(("+", "-", "−")):
                return f"{sign}{formatted}"
            return formatted
        except Exception:
            try:
                return fmt_s.format(num_str, v=num_str, val=num_str, value=num_str)
            except Exception:
                return f"{num_str}{fmt_s}"
    if any(fmt_s.startswith(p) for p in _CURRENCY_PREFIXES) and not fmt_s.endswith("%"):
        # Currency prefix sits after sign: +$14, −$9, $120
        return f"{sign}{fmt_s}{mag}" if (signed or value < 0) else f"{fmt_s}{mag}"
    return f"{num_str}{fmt_s}"


def _has_ann(annotations: Sequence[Mapping[str, Any]] | None, types: set[str]) -> bool:
    if not annotations:
        return False
    for spec in annotations:
        t = str(spec.get("type") or "").strip().lower()
        if t in types:
            return True
    return False


_KAPPA_90 = 4.0 / 3.0 * (math.sqrt(2.0) - 1.0)  # 0.5522847498...


def harvey_ball_node(
    name: str,
    cx: float,
    cy: float,
    r: float,
    fill_quarter: int,
    stroke_hex: str,
    fill_hex: str,
    *,
    ground_hex: str = "#FFFFFF",
) -> SceneNode:
    """Shared true circular-wedge Harvey Ball primitive (``fill_quarter`` in ``0..4``).

    Renders a crisp ``0.65pt`` outer circle plus clockwise 90-degree pie sectors
    starting at 12 o'clock using cubic-Bezier ``<a:custGeom>`` / SVG ``<path>``
    wedges (never 4 horizontally spaced dots).
    """
    q_filled = max(0, min(4, int(round(fill_quarter))))
    radius = max(2.0, float(r))
    d = 2.0 * radius
    frame = FramePt(cx - radius, cy - radius, d, d)
    k = _KAPPA_90 * radius

    # 4 clockwise 90-degree quadrants starting from 12 o'clock in local coords:
    # center = (radius, radius)
    quadrants = (
        # Q0: 12:00 -> 3:00
        ((radius, 0.0), (radius + k, 0.0), (d, radius - k), (d, radius)),
        # Q1: 3:00 -> 6:00
        ((d, radius), (d, radius + k), (radius + k, d), (radius, d)),
        # Q2: 6:00 -> 9:00
        ((radius, d), (radius - k, d), (0.0, radius + k), (0.0, radius)),
        # Q3: 9:00 -> 12:00
        ((0.0, radius), (0.0, radius - k), (radius - k, 0.0), (radius, 0.0)),
    )

    children: list[SceneNode] = [
        oval(f"{name}.bg", frame, ground_hex),
    ]
    for q_idx, (p0, c1, c2, p1) in enumerate(quadrants):
        cmds = [
            {"cmd": "M", "pts": [_round(radius, 3), _round(radius, 3)]},
            {"cmd": "L", "pts": [_round(p0[0], 3), _round(p0[1], 3)]},
            {
                "cmd": "C",
                "pts": [
                    _round(c1[0], 3),
                    _round(c1[1], 3),
                    _round(c2[0], 3),
                    _round(c2[1], 3),
                    _round(p1[0], 3),
                    _round(p1[1], 3),
                ],
            },
            {"cmd": "Z", "pts": []},
        ]
        children.append(
            bezier_path(
                f"{name}.ball_{q_idx}",
                frame,
                cmds,
                fill_hex=fill_hex if q_idx < q_filled else None,
                stroke_hex=None,
                stroke_width_pt=0.0,
            )
        )
    children.append(
        oval(f"{name}.ring", frame, None, stroke_hex=stroke_hex, stroke_width_pt=0.65)
    )
    return group(name, frame, children)


def _parse_solver_args(
    first: Mapping[str, Any],
    second: FramePt | Mapping[str, Any],
    third: StyleProfile,
    fourth: Any | None = None,
    *,
    default_prefix: str,
    annotations: Sequence[Mapping[str, Any]] | None = None,
    node_prefix: str | None = None,
    font_atlas: Any | None = None,
    kwargs: Mapping[str, Any] | None = None,
) -> tuple[bool, dict[str, Any], Mapping[str, Any], StyleProfile, Any | None, list[Mapping[str, Any]] | None]:
    """Dual-dispatch parser supporting both canonical v2.0 ``SolverFn`` and legacy v1.0 calls.

    Canonical v2.0: ``(data, frame: FramePt, profile, *, annotations=None, node_prefix="exhibit") -> list[SceneNode]``
    Legacy v1.0:    ``(spec, data, tokens, font_atlas=None) -> SceneNode``
    """
    extra = dict(kwargs or {})
    if isinstance(second, FramePt):
        data = first
        frame = second
        profile = third
        atlas = font_atlas if font_atlas is not None else fourth
        prefix = node_prefix if node_prefix is not None else str(extra.get("node_prefix") or default_prefix)
        spec: dict[str, Any] = {"name": prefix, "frame": frame}
        for key in ("title", "title_h", "native_chart", "value_format", "connectors", "table_frac"):
            if key in extra and extra[key] is not None:
                spec[key] = extra[key]
            elif key in data and data[key] is not None:
                spec[key] = data[key]
        eff_ann = list(annotations) if annotations is not None else (
            list(data["annotations"]) if isinstance(data.get("annotations"), Sequence) else None
        )
        return True, spec, data, profile, atlas, eff_ann

    # Legacy v1.0 signature: (spec, data, tokens, font_atlas=None)
    spec = dict(first)
    data = second
    profile = third
    atlas = fourth if fourth is not None else font_atlas
    eff_ann = list(annotations) if annotations is not None else (
        list(data["annotations"]) if isinstance(data.get("annotations"), Sequence) else (
            list(spec["annotations"]) if isinstance(spec.get("annotations"), Sequence) else None
        )
    )
    return False, spec, data, profile, atlas, eff_ann


def _finalize_3layer(
    *,
    canonical: bool,
    root: str,
    outer_frame: FramePt,
    head: SceneNode | None,
    mark_list: list[SceneNode],
    ctx: AnnotationContext,
    annotations: Sequence[Mapping[str, Any]] | None,
    anchor_out: dict[str, tuple[float, float, float, float, float]] | None = None,
) -> list[SceneNode] | SceneNode:
    """Assemble ``underlay -> marks -> overlay`` and return canonical list or legacy group."""
    if anchor_out is not None and ctx.anchor_map:
        anchor_out.update(ctx.anchor_map)
    underlay = render_annotations(annotations, ctx, layer="underlay") if annotations else []
    overlay = render_annotations(annotations, ctx, layer="overlay") if annotations else []
    body = underlay + mark_list + overlay
    if canonical:
        return ([head] if head is not None else []) + body
    return group(root, outer_frame, ([head] if head is not None else []) + body)


# ==========================================================================
# B1 · waterfall-bridge
# ==========================================================================


@register_solver(
    "B1",
    aliases=("waterfall", "waterfall-bridge"),
    group="B",
    description="Sequential variance bridge with start, deltas, subtotals, and end total.",
)
def solve_waterfall(
    first: Mapping[str, Any],
    second: FramePt | Mapping[str, Any],
    third: StyleProfile,
    fourth: Any | None = None,
    *,
    annotations: Sequence[Mapping[str, Any]] | None = None,
    node_prefix: str | None = None,
    font_atlas: Any | None = None,
    anchor_out: dict[str, tuple[float, float, float, float, float]] | None = None,
    **kwargs: Any,
) -> Any:
    """Bridge / waterfall with delta, subtotal and total pillars."""
    canonical, spec, data, tokens, font_atlas, eff_ann = _parse_solver_args(
        first,
        second,
        third,
        fourth,
        default_prefix="b1_waterfall",
        annotations=annotations,
        node_prefix=node_prefix,
        font_atlas=font_atlas,
        kwargs=kwargs,
    )
    th = _theme(tokens)
    root, body, head = _canvas(spec, th)
    items = list(data.get("items") or [])
    if not items:
        raise ValueError("waterfall requires non-empty data['items']")
    fmt = str(data.get("value_format") or spec.get("value_format") or "")
    show_connectors = bool(data.get("connectors", spec.get("connectors", True)))
    sub_tol = float(data.get("subtotal_tol", 0.5))

    has_cagr = _has_ann(eff_ann, {"sloped_cagr_arrow", "sloped_cagr", "cagr_arrow"})
    has_right_ann = _has_ann(
        eff_ann,
        {
            "total_diff_arrow",
            "total_diff",
            "variance_arrow",
            "level_diff_arrow",
            "level_diff",
            "segment_diff_arrow",
            "avg_value_pointer",
            "avg_pointer",
            "average_line",
            "avg_line",
        },
    )

    label_h = 16.0
    top_pad = 58.0 if has_cagr else 16.0
    right_pad = 84.0 if has_right_ann else 0.0
    plot_w = max(24.0, body.w - right_pad)
    plot_h = max(12.0, body.h - label_h - top_pad)
    plot_y = body.y + top_pad
    plot_bottom = plot_y + plot_h

    # Pre-compute running totals:
    # - start/total/end anchor 0 -> val and set running = val
    # - subtotal anchors 0 -> running WITHOUT adding to running
    # - delta steps from running to running + val
    running = 0.0
    bars: list[dict[str, Any]] = []
    values_for_scale = [0.0]
    for it in items:
        label = str(it.get("label") or it.get("step") or "")
        kind = str(it.get("kind") or it.get("type") or "delta").strip().lower()
        if kind in ("total", "start", "end"):
            val = float(it.get("value", running))
            lo_v, hi_v = (0.0, val) if val >= 0 else (val, 0.0)
            running = val
            bars.append(
                {
                    "label": label,
                    "kind": "total",
                    "lo": lo_v,
                    "hi": hi_v,
                    "value": val,
                    "run_after": running,
                }
            )
        elif kind == "subtotal":
            raw_v = it.get("value")
            if raw_v is not None:
                val = float(raw_v)
                if abs(running - val) > max(sub_tol, abs(running) * 1e-3):
                    raise ValueError(
                        f"Waterfall subtotal {label!r} value={val} does not reconcile "
                        f"with running_total={running}"
                    )
            sub_v = running
            lo_v, hi_v = (0.0, sub_v) if sub_v >= 0 else (sub_v, 0.0)
            bars.append(
                {
                    "label": label,
                    "kind": "subtotal",
                    "lo": lo_v,
                    "hi": hi_v,
                    "value": sub_v,
                    "run_after": running,
                }
            )
        else:
            val = float(it.get("value", 0.0))
            start = running
            running = running + val
            bars.append(
                {
                    "label": label,
                    "kind": "delta",
                    "lo": min(start, running),
                    "hi": max(start, running),
                    "value": val,
                    "run_after": running,
                }
            )
        values_for_scale.extend([bars[-1]["lo"], bars[-1]["hi"]])

    raw_lo = min(values_for_scale)
    raw_hi = max(values_for_scale)
    if math.isclose(raw_lo, raw_hi):
        raw_hi = raw_lo + 1.0
    span = raw_hi - raw_lo
    # All-positive bridges start strictly at y = 0; negative bridges add bottom room.
    lo = 0.0 if raw_lo >= 0.0 else (raw_lo - span * 0.14)
    hi = raw_hi + span * 0.14

    def y_of(v: float) -> float:
        return plot_bottom - (v - lo) / (hi - lo) * plot_h

    n = len(bars)
    cell_w = plot_w / n
    bar_w = max(4.0, cell_w * 0.58)
    nodes: list[SceneNode] = []
    anchor_map: dict[str, tuple[float, float, float, float, float]] = {}
    mark_nodes: dict[str, SceneNode] = {}

    zero_y = y_of(0.0)
    nodes.append(
        _hairline(
            f"{root}.zero",
            body.x,
            zero_y,
            body.x + plot_w,
            zero_y,
            th["ink"] if raw_lo >= 0.0 else th["muted"],
            width=0.75 if raw_lo >= 0.0 else 0.6,
        )
    )

    prev_right: tuple[float, float] | None = None
    for i, bar in enumerate(bars):
        cx = body.x + cell_w * (i + 0.5)
        bx = cx - bar_w / 2.0
        y_hi = y_of(bar["hi"])
        y_lo = y_of(bar["lo"])
        bh = max(0.5, y_lo - y_hi)
        if bar["kind"] == "total":
            fill = th["ink"]
            bar_name = f"{root}.bar_{i}"
        elif bar["kind"] == "subtotal":
            fill = th["ramp"][-1] if th["ramp"] else th["ink"]
            bar_name = f"{root}.bar_{i}"
        elif bar["value"] >= 0:
            fill = th["pos"]
            bar_name = f"{root}.pos_bar_{i}"
        else:
            fill = th["neg"]
            bar_name = f"{root}.neg_bar_{i}"

        dm = (
            {
                "raw_value": abs(bar["value"]),
                "axis": "height",
                "group": f"{root}.bars",
                "scale_span": hi - lo,
            }
            if abs(bar["value"]) > 1e-9 and (y_lo - y_hi) >= 0.5
            else None
        )
        bar_node = rect(bar_name, FramePt(bx, y_hi, bar_w, bh), fill, data_metric=dm)
        nodes.append(bar_node)

        lbl_key = bar["label"] or f"step_{i}"
        anchor_tuple = (cx, y_hi, y_lo, bx, bx + bar_w)
        anchor_map[lbl_key] = anchor_tuple
        anchor_map[str(i)] = anchor_tuple
        mark_nodes[lbl_key] = bar_node
        mark_nodes[str(i)] = bar_node

        # Dotted step connector from previous bar's run level to this bar's start level
        if show_connectors and prev_right is not None:
            conn_y = prev_right[1]
            nodes.append(
                _hairline(
                    f"{root}.step_{i}",
                    prev_right[0],
                    conn_y,
                    bx,
                    conn_y,
                    th["muted"],
                    width=0.5,
                    dash="dotted",
                )
            )
        prev_right = (bx + bar_w, y_of(bar["run_after"]))

        # clean single value_format; negative delta labels sit below bar bottom edge
        is_delta = bar["kind"] == "delta"
        vtxt = _format_val(bar["value"], fmt, signed=is_delta)
        lab_w = min(cell_w - 1.0, max(bar_w + 22.0, 30.0))
        is_neg_label = (is_delta and bar["value"] < 0) or (not is_delta and bar["value"] < 0)
        if is_neg_label and (y_lo + 14.0 <= plot_bottom + 1.0):
            val_y = y_lo + 2.0
            val_valign = "TOP"
        else:
            val_y = max(body.y - 1.0, y_hi - 14.0)
            val_valign = "BOTTOM"
        nodes.append(
            _text_node(
                f"{root}.val_{i}",
                FramePt(cx - lab_w / 2.0, val_y, lab_w, 12.0),
                [(vtxt, 8.0, th["neg"] if is_neg_label else th["ink"], True)],
                th,
                align="CENTER",
                valign=val_valign,
            )
        )
        # Category label in the reserved bottom strip
        nodes.append(
            _text_node(
                f"{root}.cat_{i}",
                FramePt(
                    body.x + cell_w * i + 1.0,
                    plot_bottom + 3.0,
                    max(4.0, cell_w - 2.0),
                    label_h - 3.0,
                ),
                [
                    (
                        _fit(bar["label"], cell_w - 2.0, 8.0, atlas=font_atlas),
                        8.0,
                        th["ink"],
                        bar["kind"] in ("total", "subtotal"),
                    )
                ],
                th,
                align="CENTER",
                valign="TOP",
            )
        )

    ctx = AnnotationContext(
        plot_frame=FramePt(body.x, plot_y, plot_w, plot_h),
        profile=tokens,
        x_to_pt=lambda idx: body.x + cell_w * (float(idx) + 0.5),
        y_to_pt=y_of,
        node_prefix=f"{root}.ann",
        anchor_map=anchor_map,
        mark_nodes=mark_nodes,
    )
    return _finalize_3layer(
        canonical=canonical,
        root=root,
        outer_frame=_frame_of(spec),
        head=head,
        mark_list=nodes,
        ctx=ctx,
        annotations=eff_ann,
        anchor_out=anchor_out,
    )


# ==========================================================================
# B1b · segmented-waterfall (advanced)
# ==========================================================================


@register_solver(
    "B1b",
    aliases=("segmented-waterfall", "stacked-waterfall"),
    group="B",
    description="Multi-segment stacked waterfall bridge with step hairlines and analytical variance arrows.",
)
def solve_segmented_waterfall(
    first: Mapping[str, Any],
    second: FramePt | Mapping[str, Any],
    third: StyleProfile,
    fourth: Any | None = None,
    *,
    annotations: Sequence[Mapping[str, Any]] | None = None,
    node_prefix: str | None = None,
    font_atlas: Any | None = None,
    anchor_out: dict[str, tuple[float, float, float, float, float]] | None = None,
    **kwargs: Any,
) -> Any:
    """Stacked / segmented waterfall bridge."""
    canonical, spec, data, tokens, font_atlas, eff_ann = _parse_solver_args(
        first,
        second,
        third,
        fourth,
        default_prefix="b1b_segmented_waterfall",
        annotations=annotations,
        node_prefix=node_prefix,
        font_atlas=font_atlas,
        kwargs=kwargs,
    )
    th = _theme(tokens)
    root, body, head = _canvas(spec, th)
    items = list(data.get("items") or [])
    if not items:
        raise ValueError("segmented-waterfall requires non-empty data['items']")
    fmt = str(data.get("value_format") or spec.get("value_format") or "")
    show_connectors = bool(data.get("connectors", spec.get("connectors", True)))
    sub_tol = float(data.get("subtotal_tol", 0.5))

    # Build canonical segment-ID -> color map across all pillars
    seg_order: list[str] = []
    seg_labels: dict[str, str] = {}
    for it in items:
        for seg in it.get("segments") or []:
            sk = str(seg.get("id") or seg.get("segment_id") or seg.get("category") or seg.get("label") or "")
            if sk and sk not in seg_order:
                seg_order.append(sk)
                seg_labels[sk] = str(seg.get("label") or sk)

    ramp = th["ramp"] if th["ramp"] else [th["surface"]]
    n_ramp = len(ramp)
    seg_color_map: dict[str, str] = {}
    for idx, sk in enumerate(seg_order):
        if len(seg_order) == 1:
            seg_color_map[sk] = ramp[-1]
        else:
            r_idx = int(round((1.0 - idx / max(1, len(seg_order) - 1)) * (n_ramp - 1)))
            seg_color_map[sk] = ramp[max(0, min(n_ramp - 1, r_idx))]

    has_cagr = _has_ann(eff_ann, {"sloped_cagr_arrow", "sloped_cagr", "cagr_arrow"})
    has_right_ann = _has_ann(
        eff_ann,
        {
            "total_diff_arrow",
            "total_diff",
            "variance_arrow",
            "level_diff_arrow",
            "level_diff",
            "segment_diff_arrow",
            "avg_value_pointer",
            "avg_pointer",
            "average_line",
            "avg_line",
        },
    )
    legend_h = 14.0 if len(seg_order) >= 2 else 0.0
    label_h = 16.0
    top_pad = (58.0 if has_cagr else 16.0) + legend_h
    right_pad = 84.0 if has_right_ann else 0.0
    plot_w = max(24.0, body.w - right_pad)
    plot_h = max(14.0, body.h - label_h - top_pad)
    plot_y = body.y + top_pad
    plot_bottom = plot_y + plot_h

    # Pre-compute pillar & segment intervals
    running = 0.0
    pillars: list[dict[str, Any]] = []
    scale_vals = [0.0]

    for it in items:
        label = str(it.get("label") or it.get("step") or "")
        kind = str(it.get("kind") or it.get("type") or "delta").strip().lower()
        raw_segs = list(it.get("segments") or [])
        if kind in ("total", "start", "end"):
            if raw_segs:
                ptot = sum(float(s.get("value", 0.0)) for s in raw_segs)
            else:
                ptot = float(it.get("value", running))
                raw_segs = [{"id": label, "label": label, "value": ptot}]
            cur_pos = 0.0
            cur_neg = 0.0
            placed_segs: list[dict[str, Any]] = []
            for s in raw_segs:
                sv = float(s.get("value", 0.0))
                sk = str(s.get("id") or s.get("segment_id") or s.get("category") or s.get("label") or label)
                if sv >= 0:
                    s_lo, s_hi = cur_pos, cur_pos + sv
                    cur_pos += sv
                else:
                    s_lo, s_hi = cur_neg + sv, cur_neg
                    cur_neg += sv
                placed_segs.append(
                    {
                        "key": sk,
                        "label": str(s.get("label") or sk),
                        "value": sv,
                        "lo": s_lo,
                        "hi": s_hi,
                        "focal": bool(s.get("focal")),
                        "color_hex": s.get("color_hex"),
                    }
                )
                scale_vals.extend([s_lo, s_hi])
            running = ptot
            p_lo = min(s["lo"] for s in placed_segs) if placed_segs else min(0.0, ptot)
            p_hi = max(s["hi"] for s in placed_segs) if placed_segs else max(0.0, ptot)
            pillars.append(
                {
                    "label": label,
                    "kind": "total",
                    "value": ptot,
                    "lo": p_lo,
                    "hi": p_hi,
                    "run_after": running,
                    "segments": placed_segs,
                }
            )
        elif kind == "subtotal":
            if raw_segs:
                seg_sum = sum(float(s.get("value", 0.0)) for s in raw_segs)
                if abs(running - seg_sum) > max(sub_tol, abs(running) * 1e-3):
                    raise ValueError(
                        f"Segmented waterfall subtotal {label!r} segments sum={seg_sum} "
                        f"does not reconcile with running_total={running}"
                    )
            elif it.get("value") is not None:
                v_exp = float(it["value"])
                if abs(running - v_exp) > max(sub_tol, abs(running) * 1e-3):
                    raise ValueError(
                        f"Segmented waterfall subtotal {label!r} value={v_exp} "
                        f"does not reconcile with running_total={running}"
                    )
            sub_v = running
            if not raw_segs:
                raw_segs = [{"id": label, "label": label, "value": sub_v}]
            cur_pos = 0.0
            cur_neg = 0.0
            placed_segs = []
            for s in raw_segs:
                sv = float(s.get("value", 0.0))
                sk = str(s.get("id") or s.get("segment_id") or s.get("category") or s.get("label") or label)
                if sv >= 0:
                    s_lo, s_hi = cur_pos, cur_pos + sv
                    cur_pos += sv
                else:
                    s_lo, s_hi = cur_neg + sv, cur_neg
                    cur_neg += sv
                placed_segs.append(
                    {
                        "key": sk,
                        "label": str(s.get("label") or sk),
                        "value": sv,
                        "lo": s_lo,
                        "hi": s_hi,
                        "focal": bool(s.get("focal")),
                        "color_hex": s.get("color_hex"),
                    }
                )
                scale_vals.extend([s_lo, s_hi])
            p_lo = min(s["lo"] for s in placed_segs) if placed_segs else min(0.0, sub_v)
            p_hi = max(s["hi"] for s in placed_segs) if placed_segs else max(0.0, sub_v)
            pillars.append(
                {
                    "label": label,
                    "kind": "subtotal",
                    "value": sub_v,
                    "lo": p_lo,
                    "hi": p_hi,
                    "run_after": running,
                    "segments": placed_segs,
                }
            )
        else:
            if not raw_segs:
                dv = float(it.get("value", 0.0))
                raw_segs = [{"id": "", "label": label, "value": dv}]
            cur = running
            placed_segs = []
            delta_tot = 0.0
            for s in raw_segs:
                sv = float(s.get("value", 0.0))
                sk = str(s.get("id") or s.get("segment_id") or s.get("category") or s.get("label") or "")
                nxt = cur + sv
                s_lo, s_hi = min(cur, nxt), max(cur, nxt)
                placed_segs.append(
                    {
                        "key": sk,
                        "label": str(s.get("label") or sk),
                        "value": sv,
                        "lo": s_lo,
                        "hi": s_hi,
                        "focal": bool(s.get("focal")),
                        "color_hex": s.get("color_hex"),
                    }
                )
                scale_vals.extend([s_lo, s_hi])
                cur = nxt
                delta_tot += sv
            running = cur
            p_lo = min(s["lo"] for s in placed_segs)
            p_hi = max(s["hi"] for s in placed_segs)
            pillars.append(
                {
                    "label": label,
                    "kind": "delta",
                    "value": delta_tot,
                    "lo": p_lo,
                    "hi": p_hi,
                    "run_after": running,
                    "segments": placed_segs,
                }
            )

    raw_lo, raw_hi = min(scale_vals), max(scale_vals)
    if math.isclose(raw_lo, raw_hi):
        raw_hi = raw_lo + 1.0
    span = raw_hi - raw_lo
    lo = 0.0 if raw_lo >= 0.0 else (raw_lo - span * 0.14)
    hi = raw_hi + span * 0.15

    def y_of(v: float) -> float:
        return plot_bottom - (v - lo) / (hi - lo) * plot_h

    nodes: list[SceneNode] = []
    anchor_map: dict[str, tuple[float, float, float, float, float]] = {}
    mark_nodes: dict[str, SceneNode] = {}

    # Inline top segment legend strip when >= 2 canonical segment IDs exist
    if len(seg_order) >= 2:
        lx = body.x
        ly = body.y + 2.0
        for si, sk in enumerate(seg_order):
            s_lbl = seg_labels[sk]
            lw = _measure(s_lbl, 7.5, atlas=font_atlas) + 8.0
            if lx + 12.0 + lw > body.x + plot_w:
                break
            nodes.append(rect(f"{root}.legswatch_{si}", FramePt(lx, ly + 2.0, 8.0, 8.0), seg_color_map[sk]))
            nodes.append(
                _text_node(
                    f"{root}.legtxt_{si}",
                    FramePt(lx + 11.0, ly, lw, 12.0),
                    [(s_lbl, 7.5, th["ink"], False)],
                    th,
                    align="LEFT",
                    valign="MIDDLE",
                )
            )
            lx += 14.0 + lw

    zero_y = y_of(0.0)
    nodes.append(
        _hairline(
            f"{root}.zero",
            body.x,
            zero_y,
            body.x + plot_w,
            zero_y,
            th["ink"] if raw_lo >= 0.0 else th["muted"],
            width=0.75,
        )
    )

    n = len(pillars)
    cell_w = plot_w / n
    bar_w = max(8.0, cell_w * 0.58)
    prev_right: tuple[float, float] | None = None

    for i, pil in enumerate(pillars):
        cx = body.x + cell_w * (i + 0.5)
        bx = cx - bar_w / 2.0
        p_y_hi = y_of(pil["hi"])
        p_y_lo = y_of(pil["lo"])

        # Dotted step hairline from cumulative run level of pillar i-1
        if show_connectors and prev_right is not None:
            conn_y = prev_right[1]
            nodes.append(
                _polyline(
                    f"{root}.step_{i}",
                    [(prev_right[0], conn_y), (bx, conn_y)],
                    th["muted"],
                    width=0.5,
                    dash="dotted",
                )
            )
        prev_right = (bx + bar_w, y_of(pil["run_after"]))

        pil_key = pil["label"] or f"step_{i}"
        anchor_map[pil_key] = (cx, p_y_hi, p_y_lo, bx, bx + bar_w)
        anchor_map[str(i)] = (cx, p_y_hi, p_y_lo, bx, bx + bar_w)

        seams_y: list[float] = []
        first_seg_node: SceneNode | None = None
        for si, seg in enumerate(pil["segments"]):
            sy_hi = y_of(seg["hi"])
            sy_lo = y_of(seg["lo"])
            sh = max(0.5, sy_lo - sy_hi)
            if seg.get("color_hex"):
                fill = str(seg["color_hex"])
            elif seg["focal"]:
                fill = th["focal"]
            elif seg["key"] in seg_color_map:
                fill = seg_color_map[seg["key"]]
            elif pil["kind"] in ("total", "subtotal"):
                fill = th["ink"]
            else:
                fill = th["pos"] if seg["value"] >= 0 else th["neg"]

            dm = (
                {
                    "raw_value": abs(seg["value"]),
                    "axis": "height",
                    "group": f"{root}.segments",
                    "scale_span": hi - lo,
                }
                if abs(seg["value"]) > 1e-9 and (sy_lo - sy_hi) >= 0.5
                else None
            )
            seg_node = rect(
                f"{root}.seg_{i}_{si}",
                FramePt(bx, sy_hi, bar_w, sh),
                fill,
                data_metric=dm,
            )
            nodes.append(seg_node)
            if first_seg_node is None:
                first_seg_node = seg_node
            if si > 0:
                seams_y.append(sy_lo if seg["value"] >= 0 else sy_hi)

            # Register intra-stack anchor for level_diff_arrow
            if seg["key"]:
                anchor_map[f"{pil_key}:{seg['key']}"] = (cx, sy_hi, sy_lo, bx, bx + bar_w)
                mark_nodes[f"{pil_key}:{seg['key']}"] = seg_node
            if seg["label"] and seg["label"] != seg["key"]:
                anchor_map[f"{pil_key}:{seg['label']}"] = (cx, sy_hi, sy_lo, bx, bx + bar_w)
                mark_nodes[f"{pil_key}:{seg['label']}"] = seg_node

            # Inside segment value label when segment is tall enough
            if len(pil["segments"]) >= 2 and sh >= 14.0 and bar_w >= 26.0:
                stxt = _format_val(seg["value"], fmt, signed=(pil["kind"] == "delta"))
                nodes.append(
                    _text_node(
                        f"{root}.segval_{i}_{si}",
                        FramePt(bx + 2.0, sy_hi + 1.0, max(6.0, bar_w - 4.0), sh - 2.0),
                        [(stxt, 7.5, _on_fill(fill), False)],
                        th,
                        align="CENTER",
                        valign="MIDDLE",
                    )
                )

        if first_seg_node is not None:
            mark_nodes[pil_key] = first_seg_node
            mark_nodes[str(i)] = first_seg_node

        # 0.8pt crisp white horizontal seams between stacked segments
        for sm_idx, sm_y in enumerate(seams_y):
            nodes.append(
                rect(f"{root}.hseam_{i}_{sm_idx}", FramePt(bx, sm_y - 0.4, bar_w, 0.8), th["ground"])
            )

        # Pillar total label
        is_delta = pil["kind"] == "delta"
        vtxt = _format_val(pil["value"], fmt, signed=is_delta)
        lab_w = min(cell_w - 1.0, max(bar_w + 20.0, 32.0))
        is_neg = pil["value"] < 0
        if is_neg and (p_y_lo + 14.0 <= plot_bottom + 1.0):
            vy, valign = p_y_lo + 2.0, "TOP"
        else:
            vy, valign = max(body.y + legend_h, p_y_hi - 14.0), "BOTTOM"
        nodes.append(
            _text_node(
                f"{root}.val_{i}",
                FramePt(cx - lab_w / 2.0, vy, lab_w, 12.0),
                [(vtxt, 8.0, th["neg"] if is_neg else th["ink"], True)],
                th,
                align="CENTER",
                valign=valign,
            )
        )
        # Pillar category label
        nodes.append(
            _text_node(
                f"{root}.cat_{i}",
                FramePt(body.x + cell_w * i + 1.0, plot_bottom + 3.0, max(4.0, cell_w - 2.0), label_h - 3.0),
                [(_fit(pil["label"], cell_w - 2.0, 8.0, atlas=font_atlas), 8.0, th["ink"], pil["kind"] in ("total", "subtotal"))],
                th,
                align="CENTER",
                valign="TOP",
            )
        )

    ctx = AnnotationContext(
        plot_frame=FramePt(body.x, plot_y, plot_w, plot_h),
        profile=tokens,
        x_to_pt=lambda idx: body.x + cell_w * (float(idx) + 0.5),
        y_to_pt=y_of,
        node_prefix=f"{root}.ann",
        anchor_map=anchor_map,
        mark_nodes=mark_nodes,
    )
    return _finalize_3layer(
        canonical=canonical,
        root=root,
        outer_frame=_frame_of(spec),
        head=head,
        mark_list=nodes,
        ctx=ctx,
        annotations=eff_ann,
        anchor_out=anchor_out,
    )


# ==========================================================================
# B2 · marimekko
# ==========================================================================


@register_solver(
    "B2",
    aliases=("marimekko",),
    group="B",
    description="Variable-width 100% stacked Marimekko with canonical segment coloring and non-crossing margin callouts.",
)
def solve_marimekko(
    first: Mapping[str, Any],
    second: FramePt | Mapping[str, Any],
    third: StyleProfile,
    fourth: Any | None = None,
    *,
    annotations: Sequence[Mapping[str, Any]] | None = None,
    node_prefix: str | None = None,
    font_atlas: Any | None = None,
    anchor_out: dict[str, tuple[float, float, float, float, float]] | None = None,
    **kwargs: Any,
) -> Any:
    """Variable-width 100 % stacked Mekko (width ∝ total, height ∝ share)."""
    canonical, spec, data, tokens, font_atlas, eff_ann = _parse_solver_args(
        first,
        second,
        third,
        fourth,
        default_prefix="b2_marimekko",
        annotations=annotations,
        node_prefix=node_prefix,
        font_atlas=font_atlas,
        kwargs=kwargs,
    )
    th = _theme(tokens)
    root, body, head = _canvas(spec, th)
    columns = list(data.get("columns") or [])
    if not columns:
        raise ValueError("marimekko requires non-empty data['columns']")
    totals = [
        sum(max(0.0, float(s.get("value", 0.0))) for s in (c.get("segments") or []))
        for c in columns
    ]
    grand = sum(totals) or 1.0

    # Canonical cross-column segment coloring by segment_id / category / label
    seg_keys: list[str] = []
    for col in columns:
        for si, seg in enumerate(col.get("segments") or []):
            sk = str(
                seg.get("segment_id")
                or seg.get("id")
                or seg.get("category")
                or seg.get("label")
                or f"seg_{si}"
            )
            if sk not in seg_keys:
                seg_keys.append(sk)
    ramp = th["ramp"] if th["ramp"] else [th["surface"]]
    n_ramp = len(ramp)
    seg_color_map: dict[str, str] = {}
    for idx, sk in enumerate(seg_keys):
        if len(seg_keys) == 1:
            seg_color_map[sk] = ramp[-1]
        else:
            r_idx = int(round((1.0 - idx / max(1, len(seg_keys) - 1)) * (n_ramp - 1)))
            seg_color_map[sk] = ramp[max(0, min(n_ramp - 1, r_idx))]

    top_h = 16.0
    bottom_h = 16.0
    plot_h = max(10.0, body.h - top_h - bottom_h)

    def _too_small(col: Mapping[str, Any], total: float, col_w: float) -> list[bool]:
        flags = []
        for seg in col.get("segments") or []:
            share = float(seg.get("value", 0.0)) / (total or 1.0)
            sh = share * plot_h
            flags.append(sh < 15.0 or col_w < 52.0)
        return flags

    prelim_w = [body.w * (t / grand) for t in totals]
    any_small = any(any(_too_small(c, totals[i], prelim_w[i])) for i, c in enumerate(columns))
    has_right_ann = _has_ann(
        eff_ann,
        {"total_diff_arrow", "total_diff", "level_diff_arrow", "level_diff", "segment_diff_arrow", "avg_value_pointer"},
    )
    margin_w = 116.0 if any_small else (88.0 if has_right_ann else 0.0)
    plot_w = max(20.0, body.w - margin_w)
    plot_y = body.y + top_h
    plot_bottom = plot_y + plot_h

    nodes: list[SceneNode] = []
    hseam_nodes: list[SceneNode] = []
    vseam_nodes: list[SceneNode] = []
    label_nodes: list[SceneNode] = []
    routed: list[tuple[float, float, str]] = []
    anchor_map: dict[str, tuple[float, float, float, float, float]] = {}
    mark_nodes: dict[str, SceneNode] = {}

    x_cursor = body.x
    for ci, col in enumerate(columns):
        cw = plot_w * (totals[ci] / grand)
        total = totals[ci] or 1.0
        col_label = str(col.get("label") or f"col_{ci}")
        anchor_map[col_label] = (x_cursor + cw / 2.0, plot_y, plot_bottom, x_cursor, x_cursor + cw)
        anchor_map[str(ci)] = anchor_map[col_label]

        y_cursor = plot_bottom
        segs = list(col.get("segments") or [])
        for si, seg in enumerate(segs):
            v = max(0.0, float(seg.get("value", 0.0)))
            share = v / total
            sh = share * plot_h
            y_top = y_cursor - sh
            sk = str(
                seg.get("segment_id")
                or seg.get("id")
                or seg.get("category")
                or seg.get("label")
                or f"seg_{si}"
            )
            if seg.get("color_hex"):
                fill = str(seg["color_hex"])
            elif seg.get("focal"):
                fill = th["focal"]
            else:
                fill = seg_color_map.get(sk, ramp[0])

            dm = (
                {
                    "raw_value": v,
                    "axis": "area",
                    "group": f"{root}.cells",
                    "scale_span": grand,
                }
                if v > 1e-9 and cw >= 0.5 and sh >= 0.5
                else None
            )
            seg_node = rect(
                f"{root}.seg_{ci}_{si}",
                FramePt(x_cursor, y_top, max(0.5, cw), max(0.5, sh)),
                fill,
                data_metric=dm,
            )
            nodes.append(seg_node)
            if si == 0:
                mark_nodes[col_label] = seg_node

            seg_label = str(seg.get("label", ""))
            anchor_map[f"{col_label}:{sk}"] = (x_cursor + cw / 2.0, y_top, y_cursor, x_cursor, x_cursor + cw)
            mark_nodes[f"{col_label}:{sk}"] = seg_node
            if seg_label and seg_label != sk:
                anchor_map[f"{col_label}:{seg_label}"] = (x_cursor + cw / 2.0, y_top, y_cursor, x_cursor, x_cursor + cw)
                mark_nodes[f"{col_label}:{seg_label}"] = seg_node

            # 1.0pt #FFFFFF horizontal seam between stacked segments
            if si > 0:
                hseam_nodes.append(
                    rect(
                        f"{root}.hseam_{ci}_{si}",
                        FramePt(x_cursor, y_cursor - 0.5, max(0.5, cw), 1.0),
                        "#FFFFFF",
                    )
                )

            if sh >= 15.0 and (cw - 1.0) >= 52.0:
                txt_color = _on_fill(fill)
                label_nodes.append(
                    _text_node(
                        f"{root}.seglab_{ci}_{si}",
                        FramePt(x_cursor + 4.0, y_top + 1.0, max(8.0, cw - 9.0), min(14.0, sh - 2.0)),
                        [(_fit(seg_label, max(8.0, cw - 12.0), 8.0, atlas=font_atlas), 8.0, txt_color, False)],
                        th,
                        align="LEFT",
                        valign="MIDDLE",
                        word_wrap=False,
                    )
                )
            elif seg_label:
                routed.append((x_cursor + cw / 2.0, y_top + sh / 2.0, f"{seg_label}  {share * 100:.0f}%"))
            y_cursor = y_top

        # 1.0pt #FFFFFF vertical seam between adjacent columns
        if ci < len(columns) - 1:
            vseam_nodes.append(
                rect(f"{root}.seam_{ci}", FramePt(x_cursor + cw - 0.5, plot_y, 1.0, plot_h), "#FFFFFF")
            )
        # Column total header above the bar
        label_nodes.append(
            _text_node(
                f"{root}.coltotal_{ci}",
                FramePt(x_cursor, body.y, max(8.0, cw - 2.0), top_h - 2.0),
                [(f"{col_label}  {totals[ci]:,.0f}", 8.5, th["ink"], True)],
                th,
                align="LEFT",
                valign="BOTTOM",
            )
        )
        # X-axis width % tick under the column
        if cw >= 26.0:
            label_nodes.append(
                _text_node(
                    f"{root}.width_{ci}",
                    FramePt(x_cursor, plot_bottom + 2.0, cw, bottom_h - 2.0),
                    [(f"{totals[ci] / grand * 100:.0f}%", 7.5, th["muted"], False)],
                    th,
                    align="CENTER",
                    valign="TOP",
                )
            )
        x_cursor += cw

    # Layer seams above fills, then labels on top
    nodes.extend(hseam_nodes)
    nodes.extend(vseam_nodes)
    nodes.extend(label_nodes)

    # Sort right-margin direct callouts monotonically by source Y so leaders never cross
    if routed:
        routed.sort(key=lambda item: (item[1], -item[0]))
        mx = body.x + plot_w + 10.0
        mw = max(40.0, margin_w - 14.0)
        step = 12.0
        max_n = max(1, int((plot_h - 12.0) // step))
        shown = routed[:max_n]

        # 1D monotone packing close to each segment's source Y
        target_ys: list[float] = []
        for _, sy, _ in shown:
            desired = min(max(plot_y, sy - step / 2.0), plot_bottom - step)
            if not target_ys:
                target_ys.append(desired)
            else:
                target_ys.append(max(desired, target_ys[-1] + step))
        overflow = (target_ys[-1] + step) - (plot_bottom - (step if len(routed) > len(shown) else 0.0))
        if overflow > 0:
            target_ys = [y - overflow for y in target_ys]
            for k in range(len(target_ys) - 2, -1, -1):
                target_ys[k] = min(target_ys[k], target_ys[k + 1] - step)
            if target_ys and target_ys[0] < plot_y:
                shift = plot_y - target_ys[0]
                target_ys = [y + shift for y in target_ys]

        for i, ((sx, sy, txt), ty) in enumerate(zip(shown, target_ys)):
            nodes.append(
                _polyline(
                    f"{root}.lead_{i}",
                    [(sx, sy), (mx - 2.0, ty + step / 2.0)],
                    th["muted"],
                    width=0.5,
                    dash="dotted",
                )
            )
            nodes.append(
                _text_node(
                    f"{root}.routed_{i}",
                    FramePt(mx, ty, mw, step - 1.0),
                    [(_fit(txt, mw, 7.5, atlas=font_atlas), 7.5, th["ink"], False)],
                    th,
                    align="LEFT",
                    valign="MIDDLE",
                )
            )
        extra = len(routed) - len(shown)
        if extra > 0:
            more_y = (target_ys[-1] + step) if target_ys else plot_y
            nodes.append(
                _text_node(
                    f"{root}.routed_more",
                    FramePt(mx, min(more_y, plot_bottom - step), mw, step - 1.0),
                    [(f"+{extra} more segments", 7.5, th["muted"], False)],
                    th,
                    align="LEFT",
                    valign="MIDDLE",
                )
            )

    ctx = AnnotationContext(
        plot_frame=FramePt(body.x, plot_y, plot_w, plot_h),
        profile=tokens,
        x_to_pt=lambda frac: body.x + float(frac) * plot_w,
        y_to_pt=lambda pct: plot_bottom - (float(pct) / 100.0) * plot_h,
        node_prefix=f"{root}.ann",
        anchor_map=anchor_map,
        mark_nodes=mark_nodes,
    )
    return _finalize_3layer(
        canonical=canonical,
        root=root,
        outer_frame=_frame_of(spec),
        head=head,
        mark_list=nodes,
        ctx=ctx,
        annotations=eff_ann,
        anchor_out=anchor_out,
    )


# ==========================================================================
# B2b · unit-mekko ("Submarine" Variable-Width × Variable-Height Mekko)
# ==========================================================================


@register_solver(
    "B2b",
    aliases=("unit-mekko", "submarine-mekko"),
    group="B",
    description="Variable-width x variable-height Mekko supporting negative columns, 1.25pt stepped skyline, and Ø average pointer.",
)
def solve_unit_mekko(
    first: Mapping[str, Any],
    second: FramePt | Mapping[str, Any],
    third: StyleProfile,
    fourth: Any | None = None,
    *,
    annotations: Sequence[Mapping[str, Any]] | None = None,
    node_prefix: str | None = None,
    font_atlas: Any | None = None,
    anchor_out: dict[str, tuple[float, float, float, float, float]] | None = None,
    **kwargs: Any,
) -> Any:
    """Variable-width × variable-height Unit Mekko."""
    canonical, spec, data, tokens, font_atlas, eff_ann = _parse_solver_args(
        first,
        second,
        third,
        fourth,
        default_prefix="b2b_unit_mekko",
        annotations=annotations,
        node_prefix=node_prefix,
        font_atlas=font_atlas,
        kwargs=kwargs,
    )
    th = _theme(tokens)
    root, body, head = _canvas(spec, th)
    raw_cols = list(data.get("columns") or data.get("items") or [])
    if not raw_cols:
        raise ValueError("unit-mekko requires non-empty data['columns'] or data['items']")

    unit = str(data.get("metric_unit") or data.get("value_format") or data.get("unit") or "")
    show_skyline = bool(data.get("skyline", True))
    show_avg = bool(data.get("show_average", True))
    has_user_avg = _has_ann(eff_ann, {"avg_value_pointer", "avg_pointer", "average_line", "avg_line"})

    cols: list[dict[str, Any]] = []
    for idx, c in enumerate(raw_cols):
        vol = max(1e-6, float(c.get("volume", c.get("width", c.get("weight", 1.0)))))
        met = float(c.get("metric", c.get("value", c.get("height", c.get("margin", 0.0)))))
        cols.append(
            {
                "label": str(c.get("label") or f"Unit {idx + 1}"),
                "volume": vol,
                "metric": met,
                "focal": bool(c.get("focal")),
                "color_hex": c.get("color_hex"),
            }
        )

    total_vol = sum(c["volume"] for c in cols) or 1.0
    weighted_avg = (
        float(data["average_value"])
        if data.get("average_value") is not None
        else sum(c["volume"] * c["metric"] for c in cols) / total_vol
    )

    metrics_all = [c["metric"] for c in cols] + [0.0]
    if show_avg:
        metrics_all.append(weighted_avg)
    raw_lo, raw_hi = min(metrics_all), max(metrics_all)
    if math.isclose(raw_lo, raw_hi):
        raw_hi = raw_lo + 1.0
    span = raw_hi - raw_lo
    lo = 0.0 if raw_lo >= 0.0 else (raw_lo - span * 0.14)
    hi = raw_hi + span * 0.14

    has_cagr = _has_ann(eff_ann, {"sloped_cagr_arrow", "sloped_cagr", "cagr_arrow"})
    right_margin = 68.0 if (show_avg or has_user_avg) else 12.0
    plot_x = body.x
    plot_w = max(40.0, body.w - right_margin)

    # Compute cumulative volume edges and staggered callout lanes BEFORE plot_top/zero_y
    edges = [0.0]
    for c in cols:
        edges.append(edges[-1] + c["volume"])

    def x_of_vol(v: float) -> float:
        return plot_x + (v / total_vol) * plot_w

    lab_h = 11.0
    lane_step = 12.0
    pos_lanes: list[float] = []
    neg_lanes: list[float] = []
    lane_of: list[int] = []
    val_texts: list[str] = []
    for i, c in enumerate(cols):
        cx = (x_of_vol(edges[i]) + x_of_vol(edges[i + 1])) / 2.0
        vtxt = _format_val(c["metric"], unit, signed=False)
        val_texts.append(vtxt)
        lw = max(18.0, _measure(vtxt, 7.5, bold=True, atlas=font_atlas) + 4.0)
        left_x, right_x = cx - lw / 2.0, cx + lw / 2.0
        target_lanes = pos_lanes if c["metric"] >= 0 else neg_lanes
        lane = 0
        while lane < len(target_lanes) and target_lanes[lane] > left_x - 2.0:
            lane += 1
        if lane == len(target_lanes):
            target_lanes.append(right_x)
        else:
            target_lanes[lane] = right_x
        lane_of.append(lane)

    top_lane_h = (len(pos_lanes) * lane_step + 4.0) if pos_lanes else 14.0
    bot_lane_h = (len(neg_lanes) * lane_step + 4.0) if neg_lanes else 0.0
    cat_h = 26.0  # column name + volume share %
    top_pad = top_lane_h + (26.0 if has_cagr else 4.0)
    plot_y = body.y + top_pad
    plot_bottom = body.y + body.h - cat_h - bot_lane_h
    plot_h = max(18.0, plot_bottom - plot_y)

    def y_of(v: float) -> float:
        return plot_bottom - (v - lo) / (hi - lo) * plot_h

    zero_y = y_of(0.0)
    nodes: list[SceneNode] = []
    seam_nodes: list[SceneNode] = []
    anchor_map: dict[str, tuple[float, float, float, float, float]] = {}
    mark_nodes: dict[str, SceneNode] = {}
    skyline_pts: list[tuple[float, float]] = []
    ramp = th["ramp"] if th["ramp"] else [th["surface"]]

    for i, c in enumerate(cols):
        x0 = x_of_vol(edges[i])
        x1 = x_of_vol(edges[i + 1])
        cw = max(0.5, x1 - x0)
        cx = (x0 + x1) / 2.0
        yc = y_of(c["metric"])
        top = min(yc, zero_y)
        bot = max(yc, zero_y)
        bh = max(0.5, bot - top)

        if c["color_hex"]:
            fill = str(c["color_hex"])
        elif c["focal"]:
            fill = th["focal"]
        elif c["metric"] < 0:
            fill = th["neg"]
        else:
            r_idx = max(0, min(len(ramp) - 1, len(ramp) - 1 - (i % max(1, min(3, len(ramp))))))
            fill = ramp[r_idx]

        dm = (
            {
                "raw_value": c["volume"] * abs(c["metric"]),
                "axis": "area",
                "group": f"{root}.columns",
                "scale_span": total_vol * (hi - lo),
            }
            if abs(c["metric"]) > 1e-9 and (bot - top) >= 0.5
            else None
        )
        col_node = rect(
            f"{root}.col_{i}" if c["metric"] >= 0 else f"{root}.neg_col_{i}",
            FramePt(x0, top, cw, bh),
            fill,
            data_metric=dm,
        )
        nodes.append(col_node)
        anchor_map[c["label"]] = (cx, top, bot, x0, x1)
        anchor_map[str(i)] = (cx, top, bot, x0, x1)
        mark_nodes[c["label"]] = col_node
        mark_nodes[str(i)] = col_node

        skyline_pts.append((x0, yc))
        skyline_pts.append((x1, yc))

        if i < len(cols) - 1:
            seam_nodes.append(
                rect(f"{root}.seam_{i}", FramePt(x1 - 0.5, plot_y, 1.0, plot_h), "#FFFFFF")
            )

        # Direct value label in staggered non-overlapping lane
        vtxt = val_texts[i]
        lw = max(18.0, _measure(vtxt, 7.5, bold=True, atlas=font_atlas) + 4.0)
        lx = min(max(plot_x, cx - lw / 2.0), plot_x + plot_w - lw)
        lane = lane_of[i]
        if c["metric"] >= 0:
            ly = plot_y - 2.0 - lab_h - lane * lane_step
            nodes.append(
                _polyline(f"{root}.vtick_{i}", [(cx, yc), (cx, ly + lab_h)], th["muted"], width=0.45)
            )
            nodes.append(
                _text_node(
                    f"{root}.val_{i}",
                    FramePt(lx, ly, lw, lab_h),
                    [(vtxt, 7.5, th["focal"] if c["focal"] else th["ink"], True)],
                    th,
                    align="CENTER",
                    valign="MIDDLE",
                )
            )
        else:
            ly = plot_bottom + 2.0 + lane * lane_step
            nodes.append(
                _polyline(f"{root}.vtick_{i}", [(cx, yc), (cx, ly)], th["muted"], width=0.45)
            )
            nodes.append(
                _text_node(
                    f"{root}.neg_val_{i}",
                    FramePt(lx, ly, lw, lab_h),
                    [(vtxt, 7.5, th["neg"], True)],
                    th,
                    align="CENTER",
                    valign="MIDDLE",
                )
            )

        # Bottom column name + volume share %
        cat_top = plot_bottom + bot_lane_h + 2.0
        if cw >= 22.0:
            nodes.append(
                _text_node(
                    f"{root}.cat_{i}",
                    FramePt(x0 + 1.0, cat_top, max(8.0, cw - 2.0), 11.5),
                    [(_fit(c["label"], max(8.0, cw - 2.0), 7.5, bold=c["focal"], atlas=font_atlas), 7.5, th["ink"], c["focal"])],
                    th,
                    align="CENTER",
                    valign="TOP",
                )
            )
            nodes.append(
                _text_node(
                    f"{root}.volpct_{i}",
                    FramePt(x0 + 1.0, cat_top + 12.5, max(8.0, cw - 2.0), 10.5),
                    [(f"{c['volume'] / total_vol * 100:.0f}%", 7.5, th["muted"], False)],
                    th,
                    align="CENTER",
                    valign="TOP",
                )
            )

    nodes.extend(seam_nodes)
    # Explicit y = 0 baseline
    nodes.append(_hairline(f"{root}.zero", plot_x, zero_y, plot_x + plot_w, zero_y, th["ink"], width=0.75))

    # Continuous 1.25pt bold stepped skyline contour across all column tops
    if show_skyline and len(skyline_pts) >= 2:
        nodes.append(_polyline(f"{root}.skyline", skyline_pts, th["ink"], width=1.25))

    ctx = AnnotationContext(
        plot_frame=FramePt(plot_x, plot_y, plot_w, plot_h),
        profile=tokens,
        x_to_pt=x_of_vol,
        y_to_pt=y_of,
        node_prefix=f"{root}.ann",
        anchor_map=anchor_map,
        mark_nodes=mark_nodes,
    )

    # Automatic ◀ Ø weighted average pointer unless caller supplied one explicitly
    if show_avg and not has_user_avg:
        avg_label = str(data.get("average_label") or f"Ø {_format_val(weighted_avg, unit)}")
        nodes.append(
            build_avg_value_pointer(
                {
                    "type": "avg_value_pointer",
                    "target": {"axis": "y", "value": weighted_avg},
                    "label": avg_label,
                    "dash": "dashed",
                },
                ctx,
                idx=0,
            )
        )

    return _finalize_3layer(
        canonical=canonical,
        root=root,
        outer_frame=_frame_of(spec),
        head=head,
        mark_list=nodes,
        ctx=ctx,
        annotations=eff_ann,
        anchor_out=anchor_out,
    )


# ==========================================================================
# B3 · dumbbell-gap
# ==========================================================================


@register_solver(
    "B3",
    aliases=("dumbbell", "dumbbell-gap"),
    group="B",
    description="Connected dot / dumbbell rows sorted by absolute gap with right variance badges.",
)
def solve_dumbbell(
    first: Mapping[str, Any],
    second: FramePt | Mapping[str, Any],
    third: StyleProfile,
    fourth: Any | None = None,
    *,
    annotations: Sequence[Mapping[str, Any]] | None = None,
    node_prefix: str | None = None,
    font_atlas: Any | None = None,
    anchor_out: dict[str, tuple[float, float, float, float, float]] | None = None,
    **kwargs: Any,
) -> Any:
    """Connected dot / dumbbell rows sorted by absolute gap."""
    canonical, spec, data, tokens, font_atlas, eff_ann = _parse_solver_args(
        first,
        second,
        third,
        fourth,
        default_prefix="b3_dumbbell",
        annotations=annotations,
        node_prefix=node_prefix,
        font_atlas=font_atlas,
        kwargs=kwargs,
    )
    th = _theme(tokens)
    root, body, head = _canvas(spec, th)
    rows = list(data.get("rows") or [])
    if not rows:
        raise ValueError("dumbbell requires non-empty data['rows']")
    rows_sorted = sorted(rows, key=lambda r: -abs(float(r.get("t1", 0.0)) - float(r.get("t0", 0.0))))

    label_w = min(body.w * 0.28, 170.0)
    pill_w = min(max(64.0, body.w * 0.11), 92.0)
    axis_h = 14.0
    plot_x = body.x + label_w + 6.0
    plot_w = max(20.0, body.w - label_w - pill_w - 14.0)
    plot_y = body.y + 6.0
    plot_h = max(10.0, body.h - axis_h - 6.0)

    vals = [float(r.get("t0", 0.0)) for r in rows] + [float(r.get("t1", 0.0)) for r in rows]
    lo, hi = min(vals), max(vals)
    if math.isclose(lo, hi):
        hi = lo + 1.0
    pad = (hi - lo) * 0.08
    lo -= pad
    hi += pad

    def x_of(v: float) -> float:
        return plot_x + (v - lo) / (hi - lo) * plot_w

    n = len(rows_sorted)
    row_h = plot_h / n
    dot0_d = 5.5
    dot1_d = 6.5
    nodes: list[SceneNode] = []
    anchor_map: dict[str, tuple[float, float, float, float, float]] = {}
    mark_nodes: dict[str, SceneNode] = {}

    zero_x = x_of(0.0)
    if lo < 0 < hi:
        nodes.append(_hairline(f"{root}.zero", zero_x, plot_y, zero_x, plot_y + plot_h, th["muted"], width=0.5, dash="dashed"))

    for i, row in enumerate(rows_sorted):
        cy = plot_y + row_h * (i + 0.5)
        t0 = float(row.get("t0", 0.0))
        t1 = float(row.get("t1", 0.0))
        gap = t1 - t0
        x0, x1 = x_of(t0), x_of(t1)
        band_top = plot_y + row_h * i
        row_label = str(row.get("label", ""))
        nodes.append(
            _text_node(
                f"{root}.rowlabel_{i}",
                FramePt(body.x, band_top, label_w, row_h),
                [(_fit(row_label, label_w - 2.0, 8.5, atlas=font_atlas), 8.5, th["ink"], False)],
                th,
                align="LEFT",
                valign="MIDDLE",
            )
        )
        # 1.5pt connecting rail with Tufte data_metric on exact gap length
        rail_dm = (
            {
                "raw_value": abs(gap),
                "axis": "width",
                "group": f"{root}.gaps",
                "scale_span": hi - lo,
            }
            if abs(gap) > 1e-9 and abs(x1 - x0) >= 1.6
            else None
        )
        rail_node = _hairline(f"{root}.rail_{i}", x0, cy, x1, cy, th["muted"], width=1.5)
        if rail_dm is not None:
            rail_node.data_metric = rail_dm
        nodes.append(rail_node)

        # t0 hollow (ground fill + muted stroke), t1 solid focal / semantic dot
        nodes.append(
            oval(
                f"{root}.dot0_{i}",
                FramePt(x0 - dot0_d / 2.0, cy - dot0_d / 2.0, dot0_d, dot0_d),
                th["ground"],
                stroke_hex=th["muted"],
                stroke_width_pt=1.0,
            )
        )
        dot_fill = th["focal"] if gap >= 0 else th["neg"]
        dot1_name = f"{root}.dot1_{i}" if gap >= 0 else f"{root}.neg_dot1_{i}"
        dot1_node = oval(dot1_name, FramePt(x1 - dot1_d / 2.0, cy - dot1_d / 2.0, dot1_d, dot1_d), dot_fill)
        nodes.append(dot1_node)

        anchor_tuple = ((x0 + x1) / 2.0, cy - dot1_d / 2.0, cy + dot1_d / 2.0, min(x0, x1), max(x0, x1))
        anchor_map[row_label or f"row_{i}"] = anchor_tuple
        anchor_map[str(i)] = anchor_tuple
        mark_nodes[row_label or f"row_{i}"] = rail_node

        # Y-locked variance badge at right edge (SLOP-13 compliant micro-rounded)
        fmt = str(row.get("fmt") or data.get("fmt") or "pp")
        if fmt == "x":
            txt = f"{t1 / t0:.1f}×" if t0 else "—"
        elif fmt == "raw":
            txt = _fmt_variance(gap)
        else:
            txt = f"{_fmt_variance(gap)} pp"
        pill_fill = th["pos"] if gap >= 0 else th["neg"]
        pill_name = f"{root}.pos_pill_{i}" if gap >= 0 else f"{root}.neg_pill_{i}"
        pill_x = body.x + body.w - pill_w
        ph = min(18.0, max(12.0, row_h - 6.0))
        pill_r = min(3.5, ph * 0.32)
        pill_adj = min(19000, int(round((pill_r / max(1.0, min(pill_w, ph))) * 50000.0)))
        nodes.append(
            round_tile(
                pill_name,
                FramePt(pill_x, cy - ph / 2.0, pill_w, ph),
                pill_fill,
                corner_radius_pt=pill_r,
                ooxml_round_adj=pill_adj,
            )
        )
        nodes.append(
            _text_node(
                f"{root}.pilltxt_{i}",
                FramePt(pill_x + 4.0, cy - ph / 2.0, pill_w - 8.0, ph),
                [(txt, 7.5, "#FFFFFF", True)],
                th,
                align="CENTER",
                valign="MIDDLE",
            )
        )

    # axis ticks: lo / mid / hi
    ticks = [round(v, 6) for v in (lo + pad, (lo + hi) / 2.0, hi - pad)]
    for ti, v in enumerate(ticks):
        tx = x_of(v)
        tw = 46.0
        tx_frame = min(max(body.x + label_w, tx - tw / 2.0), body.x + body.w - tw)
        nodes.append(
            _text_node(
                f"{root}.tick_{ti}",
                FramePt(tx_frame, plot_y + plot_h + 2.0, tw, axis_h - 2.0),
                [(_fmt_number(v), 7.5, th["muted"], False)],
                th,
                align="CENTER",
                valign="TOP",
            )
        )

    ctx = AnnotationContext(
        plot_frame=FramePt(plot_x, plot_y, plot_w, plot_h),
        profile=tokens,
        x_to_pt=x_of,
        y_to_pt=lambda idx: plot_y + row_h * (float(idx) + 0.5),
        node_prefix=f"{root}.ann",
        anchor_map=anchor_map,
        mark_nodes=mark_nodes,
    )
    return _finalize_3layer(
        canonical=canonical,
        root=root,
        outer_frame=_frame_of(spec),
        head=head,
        mark_list=nodes,
        ctx=ctx,
        annotations=eff_ann,
        anchor_out=anchor_out,
    )


# ==========================================================================
# B4 · bar-table-combo
# ==========================================================================


@register_solver(
    "B4",
    aliases=("bar-table", "bar-table-combo"),
    group="B",
    description="Horizontal bars Y-synced with a borderless companion metric and true circular-wedge Harvey Ball table.",
)
def solve_bar_table(
    first: Mapping[str, Any],
    second: FramePt | Mapping[str, Any],
    third: StyleProfile,
    fourth: Any | None = None,
    *,
    annotations: Sequence[Mapping[str, Any]] | None = None,
    node_prefix: str | None = None,
    font_atlas: Any | None = None,
    anchor_out: dict[str, tuple[float, float, float, float, float]] | None = None,
    **kwargs: Any,
) -> Any:
    """Horizontal bars Y-synced with a borderless metric/Harvey-ball table."""
    canonical, spec, data, tokens, font_atlas, eff_ann = _parse_solver_args(
        first,
        second,
        third,
        fourth,
        default_prefix="b4_bar_table",
        annotations=annotations,
        node_prefix=node_prefix,
        font_atlas=font_atlas,
        kwargs=kwargs,
    )
    th = _theme(tokens)
    root, body, head = _canvas(spec, th)
    rows = list(data.get("rows") or [])
    if not rows:
        raise ValueError("bar-table requires non-empty data['rows']")
    cols = list(data.get("columns") or [])
    metrics = [list(r.get("metrics") or []) for r in rows]
    n_metrics = len(cols) if cols else max((len(m) for m in metrics), default=0)
    bench = data.get("benchmark")
    table_frac = float(spec.get("table_frac") or 0.42)

    header_h = 16.0
    bench_h = 16.0 if bench else 0.0
    table_w = body.w * table_frac
    left_w = body.w - table_w
    label_w = min(left_w * 0.36, 150.0)
    value_lab_w = 44.0
    bar_x = body.x + label_w + 4.0
    bar_w_max = max(12.0, left_w - label_w - value_lab_w - 8.0)
    table_x = body.x + left_w + 4.0
    col_w = table_w / max(1, n_metrics) if n_metrics else 0.0

    plot_y = body.y + header_h
    plot_h = max(10.0, body.h - header_h - bench_h - 4.0)
    n = len(rows)
    row_h = plot_h / n

    values = [float(r.get("value", 0.0)) for r in rows]
    if bench:
        values.append(float(bench.get("value", 0.0)))
    vmax = max(values + [0.0])
    vmin = min(values + [0.0])
    span = (vmax - vmin) or 1.0

    def x_of_val(v: float) -> float:
        return bar_x + (v - vmin) / span * bar_w_max

    def bar_mag(v: float) -> float:
        return max(0.5, abs(v) / span * bar_w_max)

    nodes: list[SceneNode] = []
    anchor_map: dict[str, tuple[float, float, float, float, float]] = {}
    mark_nodes: dict[str, SceneNode] = {}

    # table headers
    for ci, cname in enumerate(cols):
        nodes.append(
            _text_node(
                f"{root}.colhead_{ci}",
                FramePt(table_x + ci * col_w + 2.0, body.y, max(8.0, col_w - 4.0), header_h - 2.0),
                [(_fit(str(cname), col_w - 4.0, 7.5, bold=True, atlas=font_atlas, max_lines=2), 7.5, th["muted"], True)],
                th,
                align="CENTER",
                valign="BOTTOM",
            )
        )
    nodes.append(_hairline(f"{root}.headrule", body.x, plot_y - 1.0, body.x + body.w, plot_y - 1.0, th["ink"], width=0.5))

    zx = x_of_val(0.0)
    for i, row in enumerate(rows):
        cy = plot_y + row_h * (i + 0.5)
        band_top = plot_y + row_h * i
        val = float(row.get("value", 0.0))
        bl = bar_mag(val)
        bh = min(16.0, max(4.0, row_h * 0.56))
        by = cy - bh / 2.0
        bx = zx if val >= 0 else zx - bl
        cell_y = band_top + 1.5
        cell_h = max(6.0, row_h - 3.0)
        row_label = str(row.get("label", ""))
        nodes.append(
            _text_node(
                f"{root}.rowlabel_{i}",
                FramePt(body.x, cell_y, label_w, cell_h),
                [(_fit(row_label, label_w - 2.0, 8.5, atlas=font_atlas), 8.5, th["ink"], False)],
                th,
                align="LEFT",
                valign="MIDDLE",
            )
        )
        bar_dm = (
            {
                "raw_value": abs(val),
                "axis": "width",
                "group": f"{root}.bars",
                "scale_span": span,
            }
            if abs(val) > 1e-9 and (abs(val) / span * bar_w_max) >= 0.5
            else None
        )
        bar_fill = th["focal"] if row.get("focal") else (th["ink"] if i == 0 else th["ramp"][max(0, len(th["ramp"]) - 3)])
        bar_node = rect(f"{root}.bar_{i}", FramePt(bx, by, bl, bh), bar_fill, data_metric=bar_dm)
        nodes.append(bar_node)
        anchor_map[row_label or f"row_{i}"] = (bx + bl / 2.0, by, by + bh, bx, bx + bl)
        anchor_map[str(i)] = anchor_map[row_label or f"row_{i}"]
        mark_nodes[row_label or f"row_{i}"] = bar_node

        vtxt = str(row.get("value_label") or _fmt_number(val))
        nodes.append(
            _text_node(
                f"{root}.barval_{i}",
                FramePt(bx + bl + 3.0 if val >= 0 else max(body.x + label_w, bx - value_lab_w - 3.0), cy - 6.0, value_lab_w - 3.0, 12.0),
                [(vtxt, 8.0, th["ink"], True)],
                th,
                align="LEFT" if val >= 0 else "RIGHT",
                valign="MIDDLE",
            )
        )
        for ci in range(n_metrics):
            cell = metrics[i][ci] if ci < len(metrics[i]) else None
            cw = col_w - 4.0
            frame = FramePt(table_x + ci * col_w + 2.0, cell_y, cw, cell_h)
            if isinstance(cell, Mapping):
                kind = str(cell.get("kind") or "value")
                if kind == "harvey":
                    score = int(round(float(cell.get("value", 0))))
                    out_of = max(1, int(cell.get("out_of", 4)))
                    quarter = int(round((score / out_of) * 4.0))
                    r = min(5.0, max(3.5, min(cw, cell_h) * 0.34))
                    nodes.append(
                        harvey_ball_node(
                            f"{root}.h_{i}_{ci}",
                            frame.cx,
                            cy,
                            r,
                            quarter,
                            th["ink"],
                            th["focal"] if row.get("focal") else th["ink"],
                            ground_hex=th["ground"],
                        )
                    )
                elif kind == "delta":
                    v = float(cell.get("value", 0.0))
                    txt = str(cell.get("text") or _fmt_variance(v))
                    color = th["pos"] if v >= 0 else th["neg"]
                    nodes.append(_text_node(f"{root}.delta_cell_{i}_{ci}", frame, [(txt, 8.0, color, True)], th, align="CENTER", valign="MIDDLE"))
                else:
                    nodes.append(_text_node(f"{root}.cell_{i}_{ci}", frame, [(str(cell.get("text", "")), 8.5, th["ink"], False)], th, align="CENTER", valign="MIDDLE"))
            elif cell is not None:
                nodes.append(
                    _text_node(f"{root}.cell_{i}_{ci}", frame, [(_fit(str(cell), cw - 2.0, 8.5, atlas=font_atlas), 8.5, th["ink"], False)], th, align="CENTER", valign="MIDDLE")
                )
        nodes.append(_hairline(f"{root}.rowrule_{i}", body.x, band_top + row_h, body.x + body.w, band_top + row_h, th["muted"], width=0.35))

    if bench:
        by_top = body.y + body.h - bench_h + 2.0
        bcy = by_top + bench_h / 2.0
        bval = float(bench.get("value", 0.0))
        bl = bar_mag(bval)
        bx = zx if bval >= 0 else zx - bl
        nodes.append(rect(f"{root}.benchmark", FramePt(bx, bcy - 6.0, bl, 12.0), None, stroke_hex=th["muted"], stroke_width_pt=0.75))
        nodes.append(
            _text_node(
                f"{root}.benchlbl",
                FramePt(body.x, by_top, label_w, bench_h - 2.0),
                [(_fit(str(bench.get("label", "Benchmark")), label_w - 2.0, 8.0, atlas=font_atlas), 8.0, th["muted"], False)],
                th,
                align="LEFT",
                valign="MIDDLE",
            )
        )

    ctx = AnnotationContext(
        plot_frame=FramePt(bar_x, plot_y, bar_w_max, plot_h),
        profile=tokens,
        x_to_pt=x_of_val,
        y_to_pt=lambda idx: plot_y + row_h * (float(idx) + 0.5),
        node_prefix=f"{root}.ann",
        anchor_map=anchor_map,
        mark_nodes=mark_nodes,
    )
    return _finalize_3layer(
        canonical=canonical,
        root=root,
        outer_frame=_frame_of(spec),
        head=head,
        mark_list=nodes,
        ctx=ctx,
        annotations=eff_ann,
        anchor_out=anchor_out,
    )


# ==========================================================================
# B5 · economist-line-band
# ==========================================================================


def _nice_ticks(lo: float, hi: float, count: int = 4) -> list[float]:
    if math.isclose(lo, hi):
        hi = lo + 1.0
    raw = (hi - lo) / max(1, count)
    mag = 10 ** math.floor(math.log10(abs(raw))) if raw else 1.0
    for m in (1, 2, 2.5, 5, 10):
        step = m * mag
        if raw <= step:
            break
    start = math.floor(lo / step) * step
    ticks = []
    v = start
    while v <= hi + step * 0.51:
        ticks.append(round(v, 6))
        v += step
    return ticks


@register_solver(
    "B5",
    aliases=("economist-line", "economist-line-band"),
    group="B",
    description="Multi-series editorial line chart with shaded regime bands, direct end-of-line labels, and native chart slot option.",
)
def solve_economist_line(
    first: Mapping[str, Any],
    second: FramePt | Mapping[str, Any],
    third: StyleProfile,
    fourth: Any | None = None,
    *,
    annotations: Sequence[Mapping[str, Any]] | None = None,
    node_prefix: str | None = None,
    font_atlas: Any | None = None,
    anchor_out: dict[str, tuple[float, float, float, float, float]] | None = None,
    **kwargs: Any,
) -> Any:
    """Multi-series editorial line chart with direct end-of-line labels."""
    canonical, spec, data, tokens, font_atlas, eff_ann = _parse_solver_args(
        first,
        second,
        third,
        fourth,
        default_prefix="b5_economist_line",
        annotations=annotations,
        node_prefix=node_prefix,
        font_atlas=font_atlas,
        kwargs=kwargs,
    )
    th = _theme(tokens)
    root, body, head = _canvas(spec, th)
    series = list(data.get("series") or [])
    if not series:
        raise ValueError("economist-line requires non-empty data['series']")
    xs = [float(v) for v in (data.get("x") or list(range(len(series[0].get("values") or []))))]
    x_labels = list(data.get("x_labels") or [str(x) for x in xs])

    # native <c:chart> passthrough mode
    if spec.get("native_chart") or data.get("native_chart"):
        cats = [str(c) for c in x_labels]
        slot_series = []
        for idx, s in enumerate(series):
            vals = [None if v is None else float(v) for v in s.get("values") or []]
            color = th["focal"] if str(s.get("role") or "context") == "focal" else th["ramp"][max(0, len(th["ramp"]) - 2)]
            slot_series.append(ChartSeries(name=str(s.get("name", f"Series {idx + 1}")), values=vals, color_hex=color))
        slot = native_chart_slot(f"{root}.chart", body, "line", cats, slot_series)
        if canonical:
            return ([head] if head is not None else []) + [slot]
        return _wrap_nodes(root, _frame_of(spec), th, [slot], head)

    n_pts = max(len(s.get("values") or []) for s in series)
    if n_pts == 0:
        raise ValueError("economist-line series have no values")
    all_vals = [float(v) for s in series for v in (s.get("values") or []) if v is not None]
    y_lo, y_hi = min(all_vals), max(all_vals)
    span = (y_hi - y_lo) or 1.0
    y_lo -= span * 0.10
    y_hi += span * 0.12
    ticks = _nice_ticks(y_lo, y_hi, int(data.get("y_ticks") or 4))
    y_lo = min(y_lo, ticks[0])
    y_hi = max(y_hi, ticks[-1])

    left_axis_w = 46.0
    x_label_h = 15.0
    top_pad = 10.0
    series_names = [str(s.get("name", "")) for s in series]
    label_w_max = max([_measure(nm, 8.5, bold=True, atlas=font_atlas) for nm in series_names] + [40.0])
    right_margin = min(max(label_w_max + 18.0, 60.0), body.w * 0.30)

    plot_x = body.x + left_axis_w
    plot_w = max(20.0, body.w - left_axis_w - right_margin)
    plot_y = body.y + top_pad
    plot_h = max(12.0, body.h - top_pad - x_label_h)

    def x_of(i: float) -> float:
        return plot_x + (float(i) / max(1, n_pts - 1)) * plot_w

    def y_of(v: float) -> float:
        return plot_y + plot_h - (float(v) - y_lo) / (y_hi - y_lo) * plot_h

    nodes: list[SceneNode] = []
    anchor_map: dict[str, tuple[float, float, float, float, float]] = {}
    mark_nodes: dict[str, SceneNode] = {}

    # optional forecast / recession bands
    for bi, band in enumerate(data.get("bands") or []):
        bx0 = x_of(float(band.get("x0", 0)))
        bx1 = x_of(float(band.get("x1", n_pts - 1)))
        nodes.append(
            rect(f"{root}.band_{bi}", FramePt(bx0, plot_y, max(1.0, bx1 - bx0), plot_h), th["muted"], fill_opacity=0.14)
        )
        if band.get("label"):
            nodes.append(
                _text_node(
                    f"{root}.bandlab_{bi}",
                    FramePt(bx0 + 2.0, plot_y + 1.0, max(10.0, bx1 - bx0 - 4.0), 11.0),
                    [(_fit(str(band["label"]), max(10.0, bx1 - bx0 - 4.0), 7.0, atlas=font_atlas), 7.0, th["muted"], False)],
                    th,
                    align="LEFT",
                    valign="TOP",
                )
            )

    # horizontal gridlines + right-aligned numerals resting above each line
    for ti, tv in enumerate(ticks):
        gy = y_of(tv)
        nodes.append(rect(f"{root}.grid_{ti}", FramePt(plot_x, gy - 0.25, plot_w, 0.5), th["muted"], fill_opacity=0.45))
        nodes.append(
            _text_node(
                f"{root}.ytick_{ti}",
                FramePt(body.x, gy - 11.5, left_axis_w - 6.0, 10.0),
                [(_fmt_number(tv), 7.5, th["muted"], False)],
                th,
                align="RIGHT",
                valign="BOTTOM",
            )
        )

    # vertical event annotations (vector polyline to stay SLOP-15 safe)
    ev_labels = list(data.get("events") or [])
    ev_band_y = plot_y + plot_h - 13.0
    for ei, ev in enumerate(ev_labels):
        ex = x_of(float(ev.get("x", 0)))
        nodes.append(_polyline(f"{root}.eventline_{ei}", [(ex, plot_y), (ex, plot_y + plot_h)], th["muted"], width=0.5, dash="dashed"))
        ew = min(96.0, plot_w / max(1, len(ev_labels)))
        lx = min(max(plot_x + 1.0, ex - ew / 2.0), plot_x + plot_w - ew)
        nodes.append(
            _text_node(
                f"{root}.eventlab_{ei}",
                FramePt(lx, ev_band_y, ew, 12.0),
                [(_fit(str(ev.get("label", "")), ew - 3.0, 7.0, atlas=font_atlas), 7.0, th["ink"], False)],
                th,
                align="CENTER",
                valign="MIDDLE",
            )
        )

    # series polylines + right-edge direct label stack (1D packed, guaranteed disjoint)
    end_points: list[tuple[float, str, str]] = []
    for si, s in enumerate(series):
        role = str(s.get("role") or "context")
        vals = [None if v is None else float(v) for v in (s.get("values") or [])]
        pts: list[tuple[float, float]] = []
        valid_vals: list[float] = []
        for i, v in enumerate(vals):
            if v is None:
                continue
            px, py = x_of(i), y_of(v)
            pts.append((px, py))
            valid_vals.append(v)
            xlbl = x_labels[i] if i < len(x_labels) else str(i)
            anchor_map[f"{series_names[si]}:{xlbl}"] = (px, py, py, px - 2.0, px + 2.0)
            if role == "focal" or si == 0:
                anchor_map.setdefault(xlbl, (px, py, py, px - 2.0, px + 2.0))
        if len(pts) >= 2:
            color = th["focal"] if role == "focal" else (th["ramp"][-1] if role == "context" else th["muted"])
            width = 1.75 if role == "focal" else 1.1
            v_min, v_max = min(valid_vals), max(valid_vals)
            y_span_pt = abs(y_of(v_min) - y_of(v_max))
            line_dm = (
                {
                    "raw_value": v_max,
                    "baseline_value": v_min,
                    "axis": "height",
                    "group": f"{root}.series_span",
                    "scale_span": y_hi - y_lo,
                }
                if (v_max - v_min) > 1e-9 and y_span_pt >= 0.6
                else None
            )
            line_node = _polyline(f"{root}.line_{si}", pts, color, width=width, data_metric=line_dm)
            nodes.append(line_node)
            mark_nodes[series_names[si] or f"series_{si}"] = line_node
        # end point marker
        last = next(((i, v) for i, v in reversed(list(enumerate(vals))) if v is not None), None)
        if last is not None:
            li, lv = last
            ex, ey = x_of(li), y_of(lv)
            color = th["focal"] if role == "focal" else th["ink"]
            nodes.append(oval(f"{root}.enddot_{si}", FramePt(ex - 2.4, ey - 2.4, 4.8, 4.8), color))
            end_points.append((ey, series_names[si], "focal" if role == "focal" else "context"))
            anchor_map[series_names[si] or f"series_{si}"] = (ex, ey, ey, ex - 2.4, ex + 2.4)

    # 1D non-overlap packing: desired y = series end y, min gap 12pt
    gap = 12.0
    end_points.sort(key=lambda t: t[0])
    ys: list[float] = []
    for desired, _, _ in end_points:
        if not ys:
            ys.append(desired)
        else:
            ys.append(max(desired, ys[-1] + gap))
    overflow = (ys[-1] if ys else 0.0) - (plot_y + plot_h - 4.0)
    if overflow > 0:
        ys = [y - overflow for y in ys]
        for k in range(len(ys) - 2, -1, -1):
            ys[k] = min(ys[k], ys[k + 1] - gap)
    for k, (_, nm, role) in enumerate(end_points):
        lx = plot_x + plot_w + 8.0
        lw = max(24.0, body.x + body.w - lx)
        color = th["focal"] if role == "focal" else th["ink"]
        nodes.append(
            _text_node(
                f"{root}.serieslab_{k}",
                FramePt(lx, ys[k] - 5.0, lw, 11.0),
                [(_fit(nm, lw, 8.5, bold=(role == "focal"), atlas=font_atlas), 8.5, color, role == "focal")],
                th,
                align="LEFT",
                valign="MIDDLE",
            )
        )

    # x-axis labels in reserved strip
    band_w = plot_w / n_pts
    for xi in range(n_pts):
        lab = x_labels[xi] if xi < len(x_labels) else str(xs[xi] if xi < len(xs) else xi)
        frame_x = x_of(xi) - band_w / 2.0
        nodes.append(
            _text_node(
                f"{root}.xtick_{xi}",
                FramePt(frame_x, plot_y + plot_h + 3.0, band_w, x_label_h - 2.0),
                [(_fit(lab, band_w - 2.0, 8.0, atlas=font_atlas), 8.0, th["muted"], False)],
                th,
                align="CENTER",
                valign="TOP",
            )
        )

    ctx = AnnotationContext(
        plot_frame=FramePt(plot_x, plot_y, plot_w, plot_h),
        profile=tokens,
        x_to_pt=x_of,
        y_to_pt=y_of,
        node_prefix=f"{root}.ann",
        anchor_map=anchor_map,
        mark_nodes=mark_nodes,
    )
    return _finalize_3layer(
        canonical=canonical,
        root=root,
        outer_frame=_frame_of(spec),
        head=head,
        mark_list=nodes,
        ctx=ctx,
        annotations=eff_ann,
        anchor_out=anchor_out,
    )


# ==========================================================================
# B6 · cost-curve
# ==========================================================================


@register_solver(
    "B6",
    aliases=("cost-curve", "abatement-curve"),
    group="B",
    description="Volume-weighted ascending marginal cost / abatement curve with Lie-Factor-exact zero baseline and staggered lever callouts.",
)
def solve_cost_curve(
    first: Mapping[str, Any],
    second: FramePt | Mapping[str, Any],
    third: StyleProfile,
    fourth: Any | None = None,
    *,
    annotations: Sequence[Mapping[str, Any]] | None = None,
    node_prefix: str | None = None,
    font_atlas: Any | None = None,
    anchor_out: dict[str, tuple[float, float, float, float, float]] | None = None,
    **kwargs: Any,
) -> Any:
    """Marginal cost / abatement curve sorted ascending with volume-weighted bars."""
    canonical, spec, data, tokens, font_atlas, eff_ann = _parse_solver_args(
        first,
        second,
        third,
        fourth,
        default_prefix="b6_cost_curve",
        annotations=annotations,
        node_prefix=node_prefix,
        font_atlas=font_atlas,
        kwargs=kwargs,
    )
    th = _theme(tokens)
    root, body, head = _canvas(spec, th)
    items = list(data.get("items") or [])
    if not items:
        raise ValueError("cost-curve requires non-empty data['items']")
    ordered = sorted(items, key=lambda it: float(it.get("cost", 0.0)))
    vols = [max(1e-6, float(it.get("volume", 1.0))) for it in ordered]
    total_vol = sum(vols) or 1.0
    costs = [float(it.get("cost", 0.0)) for it in ordered]
    price = data.get("price_line")
    price_f = float(price) if price is not None else None
    unit = str(data.get("cost_unit") or data.get("unit") or "")

    scale_vals = costs + ([price_f] if price_f is not None else []) + [0.0]
    raw_lo, raw_hi = min(scale_vals), max(scale_vals)
    span = (raw_hi - raw_lo) or 1.0
    lo = (raw_lo - span * 0.08) if raw_lo < 0 else 0.0
    hi = raw_hi + span * 0.14

    has_right_ann = _has_ann(eff_ann, {"avg_value_pointer", "avg_pointer", "total_diff_arrow", "total_diff"})
    right_pad = 64.0 if has_right_ann else 0.0
    plot_x = body.x
    plot_w = max(24.0, body.w - right_pad)

    # Cumulative volume boundaries
    edges = [0.0]
    for v in vols:
        edges.append(edges[-1] + v)

    def x_of_vol(vol: float) -> float:
        return plot_x + (vol / total_vol) * plot_w

    # Reserve staggered lever-name + cost label lanes FIRST,
    # BEFORE computing plot_top, plot_h, and zero_y so Lie Factor == 1.000.
    badge_h = 14.0
    xband_h = 14.0
    lab_h = 11.0
    lane_step = 12.0
    max_lab_w = min(140.0, max(52.0, plot_w * 0.28))

    pos_lanes: list[float] = []
    neg_lanes: list[float] = []
    lane_of: list[int] = []
    callout_texts: list[str] = []
    callout_widths: list[float] = []
    for i, it in enumerate(ordered):
        c = costs[i]
        cx = (x_of_vol(edges[i]) + x_of_vol(edges[i + 1])) / 2.0
        lever_name = str(it.get("label") or f"Lever {i + 1}")
        cost_str = _format_val(c, unit)
        full_txt = f"{lever_name} ({cost_str})"
        txt = _fit(full_txt, max_lab_w - 6.0, 7.2, atlas=font_atlas)
        lw = max(22.0, min(max_lab_w, _measure(txt, 7.2, atlas=font_atlas) + 10.0))
        left_x = min(max(plot_x, cx - lw / 2.0), plot_x + plot_w - lw)
        right_x = left_x + lw
        target_lanes = pos_lanes if c >= 0 else neg_lanes
        lane = 0
        while lane < len(target_lanes) and target_lanes[lane] > left_x - 3.0:
            lane += 1
        if lane == len(target_lanes):
            target_lanes.append(right_x)
        else:
            target_lanes[lane] = right_x
        lane_of.append(lane)
        callout_texts.append(txt)
        callout_widths.append(lw)

    top_stack_h = (len(pos_lanes) * lane_step + 4.0) if pos_lanes else 4.0
    bot_stack_h = (len(neg_lanes) * lane_step + 4.0) if neg_lanes else 0.0

    # NOW compute final plot_top, plot_bottom, plot_h, and zero_y consistently!
    brace_y = body.y + badge_h + 1.0
    plot_top = brace_y + 7.0 + top_stack_h
    plot_bottom = body.y + body.h - xband_h - 4.0 - bot_stack_h
    plot_h = max(16.0, plot_bottom - plot_top)

    def y_of(v: float) -> float:
        return plot_top + (hi - v) / (hi - lo) * plot_h

    nodes: list[SceneNode] = []
    seam_nodes: list[SceneNode] = []
    anchor_map: dict[str, tuple[float, float, float, float, float]] = {}
    mark_nodes: dict[str, SceneNode] = {}

    zero_y = y_of(0.0)
    nodes.append(_hairline(f"{root}.zero", plot_x, zero_y, plot_x + plot_w, zero_y, th["ink"], width=0.75))

    for i, it in enumerate(ordered):
        x0 = x_of_vol(edges[i])
        x1 = x_of_vol(edges[i + 1])
        bw = max(0.5, x1 - x0)
        cx = (x0 + x1) / 2.0
        c = costs[i]
        yc = y_of(c)
        top = min(yc, zero_y)
        bot = max(yc, zero_y)
        bh = max(0.5, bot - top)
        fill = th["pos"] if c < 0 else (th["focal"] if it.get("focal") else th["ramp"][max(0, len(th["ramp"]) - 3)])
        bar_name = f"{root}.pos_bar_{i}" if c < 0 else f"{root}.bar_{i}"

        dm = (
            {
                "raw_value": abs(c),
                "axis": "height",
                "group": f"{root}.bars",
                "scale_span": hi - lo,
            }
            if abs(c) > 1e-9 and (bot - top) >= 0.5
            else None
        )
        bar_node = rect(bar_name, FramePt(x0, top, bw, bh), fill, data_metric=dm)
        nodes.append(bar_node)
        if i < len(ordered) - 1:
            seam_nodes.append(rect(f"{root}.seam_{i}", FramePt(x1 - 0.4, top, 0.8, bh), "#FFFFFF"))

        lever_key = str(it.get("label") or f"lever_{i}")
        anchor_map[lever_key] = (cx, top, bot, x0, x1)
        anchor_map[str(i)] = (cx, top, bot, x0, x1)
        mark_nodes[lever_key] = bar_node
        mark_nodes[str(i)] = bar_node

        # Staggered lever-name + cost callout in its reserved lane + 0.5pt vertical tick
        lw = callout_widths[i]
        lx = min(max(plot_x, cx - lw / 2.0), plot_x + plot_w - lw)
        lane = lane_of[i]
        if c >= 0:
            ly = plot_top - 2.0 - lab_h - lane * lane_step
            nodes.append(
                _polyline(f"{root}.lead_{i}", [(cx, yc), (cx, ly + lab_h)], th["muted"], width=0.5)
            )
        else:
            ly = plot_bottom + 2.0 + lane * lane_step
            nodes.append(
                _polyline(f"{root}.lead_{i}", [(cx, yc), (cx, ly)], th["muted"], width=0.5)
            )
        nodes.append(
            _text_node(
                f"{root}.costlab_{i}",
                FramePt(lx, ly, lw, lab_h),
                [(callout_texts[i], 7.2, th["ink"], False)],
                th,
                align="CENTER",
                valign="MIDDLE",
                word_wrap=False,
            )
        )

    nodes.extend(seam_nodes)

    # Hurdle / price line
    if price_f is not None:
        py = y_of(price_f)
        nodes.append(_polyline(f"{root}.price", [(plot_x, py), (plot_x + plot_w, py)], th["focal"], width=0.85, dash="dashed"))
        plab_y = max(plot_top + 1.0, py - 11.5)
        nodes.append(
            _text_node(
                f"{root}.pricelab",
                FramePt(plot_x + plot_w - 112.0, plab_y, 112.0, 10.5),
                [(f"Price / hurdle {_format_val(price_f, unit)}", 7.5, th["focal"], True)],
                th,
                align="RIGHT",
                valign="BOTTOM",
            )
        )

    # Top span brace + cumulative capacity / savings badge
    nodes.append(_hairline(f"{root}.brace", plot_x, brace_y, plot_x + plot_w, brace_y, th["ink"], width=0.6))
    nodes.append(_hairline(f"{root}.brace_l", plot_x, brace_y, plot_x, brace_y + 4.0, th["ink"], width=0.6))
    nodes.append(_hairline(f"{root}.brace_r", plot_x + plot_w, brace_y, plot_x + plot_w, brace_y + 4.0, th["ink"], width=0.6))
    total_vol_nice = f"{total_vol:,.0f}"
    badge = f"Σ Volume {total_vol_nice}"
    if price_f is not None:
        savings = sum(max(0.0, price_f - c) * v for c, v in zip(costs, vols))
        badge += f"  ·  Δ vs hurdle {savings:,.0f}"
    nodes.append(
        _text_node(
            f"{root}.badge",
            FramePt(body.x, body.y, plot_w, badge_h),
            [(badge, 8.0, th["ink"], True)],
            th,
            align="CENTER",
            valign="MIDDLE",
        )
    )

    # Cumulative volume ticks at bar edges in bottom xband strip
    step = 1
    while (plot_w / max(1.0, len(ordered) / step)) < 36.0 and step < len(ordered) + 1:
        step += 1
    tick_idx = list(range(0, len(ordered) + 1, step))
    if tick_idx[-1] != len(ordered):
        tick_idx.append(len(ordered))
    xtick_y = body.y + body.h - xband_h + 2.0
    for ti, idx in enumerate(tick_idx):
        tx = x_of_vol(edges[idx])
        tw = 44.0
        fx = min(max(plot_x, tx - tw / 2.0), plot_x + plot_w - tw)
        nodes.append(
            _text_node(
                f"{root}.xtick_{ti}",
                FramePt(fx, xtick_y, tw, xband_h - 2.0),
                [(_fmt_number(edges[idx]), 7.0, th["muted"], False)],
                th,
                align="CENTER",
                valign="TOP",
            )
        )
        nodes.append(_hairline(f"{root}.xmark_{ti}", tx, xtick_y - 3.0, tx, xtick_y - 0.5, th["muted"], width=0.5))

    ctx = AnnotationContext(
        plot_frame=FramePt(plot_x, plot_top, plot_w, plot_h),
        profile=tokens,
        x_to_pt=x_of_vol,
        y_to_pt=y_of,
        node_prefix=f"{root}.ann",
        anchor_map=anchor_map,
        mark_nodes=mark_nodes,
    )
    return _finalize_3layer(
        canonical=canonical,
        root=root,
        outer_frame=_frame_of(spec),
        head=head,
        mark_list=nodes,
        ctx=ctx,
        annotations=eff_ann,
        anchor_out=anchor_out,
    )


# ==========================================================================
# B7 · diverging-bar
# ==========================================================================


@register_solver(
    "B7",
    aliases=("diverging", "diverging-bar"),
    group="B",
    description="Diverging bi-directional bars around a vertical zero spine with Y-locked net score column.",
)
def solve_diverging(
    first: Mapping[str, Any],
    second: FramePt | Mapping[str, Any],
    third: StyleProfile,
    fourth: Any | None = None,
    *,
    annotations: Sequence[Mapping[str, Any]] | None = None,
    node_prefix: str | None = None,
    font_atlas: Any | None = None,
    anchor_out: dict[str, tuple[float, float, float, float, float]] | None = None,
    **kwargs: Any,
) -> Any:
    """Diverging stacked bars around a vertical zero spine with net column."""
    canonical, spec, data, tokens, font_atlas, eff_ann = _parse_solver_args(
        first,
        second,
        third,
        fourth,
        default_prefix="b7_diverging",
        annotations=annotations,
        node_prefix=node_prefix,
        font_atlas=font_atlas,
        kwargs=kwargs,
    )
    th = _theme(tokens)
    root, body, head = _canvas(spec, th)
    rows = list(data.get("rows") or [])
    if not rows:
        raise ValueError("diverging requires non-empty data['rows']")
    unit = str(data.get("unit") or "")

    label_w = min(body.w * 0.26, 160.0)
    net_w = min(max(64.0, body.w * 0.11), 88.0)
    left = body.x + label_w + 6.0
    right = body.x + body.w - net_w - 8.0
    mid = (left + right) / 2.0
    half = max(10.0, (right - left) / 2.0)

    mags = [max(abs(float(r.get("positive", 0.0))), abs(float(r.get("negative", 0.0)))) for r in rows]
    vmax = max(mags + [1e-9])

    plot_y = body.y + 4.0
    plot_h = max(10.0, body.h - 8.0)
    n = len(rows)
    row_h = plot_h / n

    def x_pos(v: float) -> float:
        return mid + (v / vmax) * (half - 4.0)

    nodes: list[SceneNode] = [_hairline(f"{root}.spine", mid, plot_y, mid, plot_y + plot_h, th["ink"], width=0.75)]
    anchor_map: dict[str, tuple[float, float, float, float, float]] = {}
    mark_nodes: dict[str, SceneNode] = {}

    for i, row in enumerate(rows):
        cy = plot_y + row_h * (i + 0.5)
        pos = max(0.0, float(row.get("positive", 0.0)))
        neg = float(row.get("negative", 0.0))
        net = pos + neg
        bh = min(16.0, max(4.0, row_h * 0.56))
        by = cy - bh / 2.0
        band_top = plot_y + row_h * i
        row_label = str(row.get("label", ""))
        nodes.append(
            _text_node(
                f"{root}.rowlabel_{i}",
                FramePt(body.x, band_top, label_w, row_h),
                [(_fit(row_label, label_w - 2.0, 8.5, atlas=font_atlas), 8.5, th["ink"], False)],
                th,
                align="LEFT",
                valign="MIDDLE",
            )
        )
        x_l, x_r = mid, mid
        if pos > 0:
            w = max(0.5, x_pos(pos) - mid)
            x_r = mid + w
            p_dm = (
                {
                    "raw_value": pos,
                    "axis": "width",
                    "group": f"{root}.bars",
                    "scale_span": vmax,
                }
                if (x_pos(pos) - mid) >= 0.5
                else None
            )
            p_node = rect(f"{root}.pos_{i}", FramePt(mid, by, w, bh), th["pos"], data_metric=p_dm)
            nodes.append(p_node)
            mark_nodes[f"{row_label}:pos"] = p_node
            mark_nodes.setdefault(row_label or f"row_{i}", p_node)
        if neg != 0:
            w = max(0.5, mid - x_pos(neg))
            x_l = mid - w
            n_dm = (
                {
                    "raw_value": abs(neg),
                    "axis": "width",
                    "group": f"{root}.bars",
                    "scale_span": vmax,
                }
                if (mid - x_pos(neg)) >= 0.5
                else None
            )
            n_node = rect(f"{root}.neg_{i}", FramePt(x_pos(neg), by, w, bh), th["neg"], data_metric=n_dm)
            nodes.append(n_node)
            mark_nodes[f"{row_label}:neg"] = n_node
            mark_nodes.setdefault(row_label or f"row_{i}", n_node)

        anchor_map[row_label or f"row_{i}"] = (mid, by, by + bh, x_l, x_r)
        anchor_map[str(i)] = anchor_map[row_label or f"row_{i}"]

        # net-score column, Y-locked to the row band
        net_x = body.x + body.w - net_w
        nodes.append(
            _text_node(
                f"{root}.net_{i}",
                FramePt(net_x, band_top, net_w, row_h),
                [(f"{_fmt_variance(net)}{unit}", 8.5, th["ink"] if i else th["focal"], True)],
                th,
                align="RIGHT",
                valign="MIDDLE",
            )
        )

    ctx = AnnotationContext(
        plot_frame=FramePt(left, plot_y, right - left, plot_h),
        profile=tokens,
        x_to_pt=x_pos,
        y_to_pt=lambda idx: plot_y + row_h * (float(idx) + 0.5),
        node_prefix=f"{root}.ann",
        anchor_map=anchor_map,
        mark_nodes=mark_nodes,
    )
    return _finalize_3layer(
        canonical=canonical,
        root=root,
        outer_frame=_frame_of(spec),
        head=head,
        mark_list=nodes,
        ctx=ctx,
        annotations=eff_ann,
        anchor_out=anchor_out,
    )


# ==========================================================================
# B7b · butterfly-tornado (advanced Center-Spine Paired Comparison)
# ==========================================================================


@register_solver(
    "B7b",
    aliases=("butterfly-tornado", "butterfly", "tornado"),
    group="B",
    description="Center-spine paired horizontal butterfly / tornado comparison with direct outer tabular values.",
)
def solve_butterfly_tornado(
    first: Mapping[str, Any],
    second: FramePt | Mapping[str, Any],
    third: StyleProfile,
    fourth: Any | None = None,
    *,
    annotations: Sequence[Mapping[str, Any]] | None = None,
    node_prefix: str | None = None,
    font_atlas: Any | None = None,
    anchor_out: dict[str, tuple[float, float, float, float, float]] | None = None,
    **kwargs: Any,
) -> Any:
    """Center-spine paired horizontal comparison."""
    canonical, spec, data, tokens, font_atlas, eff_ann = _parse_solver_args(
        first,
        second,
        third,
        fourth,
        default_prefix="b7b_butterfly_tornado",
        annotations=annotations,
        node_prefix=node_prefix,
        font_atlas=font_atlas,
        kwargs=kwargs,
    )
    th = _theme(tokens)
    root, body, head = _canvas(spec, th)
    rows = list(data.get("rows") or [])
    if not rows:
        raise ValueError("butterfly-tornado requires non-empty data['rows']")

    def _lval(r: Mapping[str, Any]) -> float:
        return abs(float(r.get("left", r.get("metric_a", r.get("left_value", 0.0)))))

    def _rval(r: Mapping[str, Any]) -> float:
        return abs(float(r.get("right", r.get("metric_b", r.get("right_value", 0.0)))))

    sort_by = str(data.get("sort_by") or "none").strip().lower()
    if sort_by == "left":
        rows = sorted(rows, key=lambda r: -_lval(r))
    elif sort_by == "right":
        rows = sorted(rows, key=lambda r: -_rval(r))
    elif sort_by == "total":
        rows = sorted(rows, key=lambda r: -(_lval(r) + _rval(r)))
    elif sort_by == "diff":
        rows = sorted(rows, key=lambda r: -abs(_rval(r) - _lval(r)))

    left_title = str(data.get("left_label") or "Metric A")
    right_title = str(data.get("right_label") or "Metric B")
    center_title = str(data.get("center_label") or "")
    shared_unit = str(data.get("unit") or "")
    left_unit = str(data.get("left_unit") if data.get("left_unit") is not None else shared_unit)
    right_unit = str(data.get("right_unit") if data.get("right_unit") is not None else shared_unit)
    shared_scale = bool(data.get("shared_scale", False))

    # Shared center entity spine (110..150pt on full frames, scaled gracefully on compact)
    spine_w = max(90.0, min(150.0, max(110.0, body.w * 0.20)))
    if spine_w > body.w * 0.34:
        spine_w = body.w * 0.30
    center_left = body.cx - spine_w / 2.0
    center_right = body.cx + spine_w / 2.0

    val_w = 44.0
    spine_gap = 4.0
    left_axis_x = center_left - spine_gap
    right_axis_x = center_right + spine_gap
    w_left_max = max(24.0, (left_axis_x - body.x) - val_w - 4.0)
    w_right_max = max(24.0, (body.x2 - right_axis_x) - val_w - 4.0)

    max_l = max([_lval(r) for r in rows] + [1e-9])
    max_r = max([_rval(r) for r in rows] + [1e-9])
    if shared_scale:
        mx = max(max_l, max_r)
        max_l = max_r = mx

    header_h = 20.0
    plot_y = body.y + header_h + 4.0
    plot_h = max(14.0, body.h - header_h - 6.0)
    n = len(rows)
    row_h = plot_h / n

    nodes: list[SceneNode] = []
    anchor_map: dict[str, tuple[float, float, float, float, float]] = {}
    mark_nodes: dict[str, SceneNode] = {}

    # Top co-aligned left / center / right headers + header rule
    nodes.append(
        _text_node(
            f"{root}.left_head",
            FramePt(body.x, body.y, max(20.0, left_axis_x - body.x), header_h - 2.0),
            [(_fit(left_title, max(20.0, left_axis_x - body.x), 8.5, bold=True, atlas=font_atlas), 8.5, th["ink"], True)],
            th,
            align="RIGHT",
            valign="BOTTOM",
        )
    )
    if center_title:
        nodes.append(
            _text_node(
                f"{root}.center_head",
                FramePt(center_left, body.y, spine_w, header_h - 2.0),
                [(_fit(center_title, spine_w - 4.0, 8.0, bold=True, atlas=font_atlas), 8.0, th["muted"], True)],
                th,
                align="CENTER",
                valign="BOTTOM",
            )
        )
    nodes.append(
        _text_node(
            f"{root}.right_head",
            FramePt(right_axis_x, body.y, max(20.0, body.x2 - right_axis_x), header_h - 2.0),
            [(_fit(right_title, max(20.0, body.x2 - right_axis_x), 8.5, bold=True, atlas=font_atlas), 8.5, th["focal"], True)],
            th,
            align="LEFT",
            valign="BOTTOM",
        )
    )
    nodes.append(_hairline(f"{root}.headrule", body.x, plot_y - 2.0, body.x2, plot_y - 2.0, th["ink"], width=0.6))

    # Left and right vertical spine baselines (vector polylines, SLOP-15 safe)
    nodes.append(_polyline(f"{root}.left_axis", [(left_axis_x, plot_y), (left_axis_x, plot_y + plot_h)], th["muted"], width=0.6))
    nodes.append(_polyline(f"{root}.right_axis", [(right_axis_x, plot_y), (right_axis_x, plot_y + plot_h)], th["muted"], width=0.6))

    ramp = th["ramp"] if th["ramp"] else [th["surface"]]
    left_default_fill = ramp[max(0, len(ramp) - 2)]
    right_default_fill = th["ink"]

    for i, row in enumerate(rows):
        band_top = plot_y + row_h * i
        cy = plot_y + row_h * (i + 0.5)
        bh = min(18.0, max(5.0, row_h * 0.58))
        by = cy - bh / 2.0
        lbl = str(row.get("label") or f"Row {i + 1}")
        lv = _lval(row)
        rv = _rval(row)
        is_focal = bool(row.get("focal"))

        # Center entity spine text (align="CENTER")
        nodes.append(
            _text_node(
                f"{root}.entity_{i}",
                FramePt(center_left + 2.0, band_top + 1.0, max(8.0, spine_w - 4.0), max(8.0, row_h - 2.0)),
                [(_fit(lbl, max(8.0, spine_w - 4.0), 8.5, bold=is_focal, atlas=font_atlas), 8.5, th["ink"], is_focal)],
                th,
                align="CENTER",
                valign="MIDDLE",
            )
        )

        # Left bar growing leftward from left_axis_x
        wl = (lv / max_l) * w_left_max if lv > 0 else 0.0
        lx0 = left_axis_x - max(0.5, wl) if lv > 0 else left_axis_x
        if lv > 0:
            l_dm = (
                {
                    "raw_value": lv,
                    "axis": "width",
                    "group": f"{root}.left_bars",
                    "scale_span": max_l,
                }
                if wl >= 0.5
                else None
            )
            l_node = rect(
                f"{root}.left_bar_{i}",
                FramePt(lx0, by, max(0.5, wl), bh),
                th["focal"] if is_focal else left_default_fill,
                data_metric=l_dm,
            )
            nodes.append(l_node)
            mark_nodes[f"{lbl}:left"] = l_node
        l_txt = _format_val(lv, left_unit)
        nodes.append(
            _text_node(
                f"{root}.left_val_{i}",
                FramePt(max(body.x, lx0 - val_w - 3.0), cy - 6.0, val_w, 12.0),
                [(l_txt, 8.0, th["ink"], is_focal)],
                th,
                align="RIGHT",
                valign="MIDDLE",
            )
        )

        # Right bar growing rightward from right_axis_x
        wr = (rv / max_r) * w_right_max if rv > 0 else 0.0
        rx1 = right_axis_x + max(0.5, wr) if rv > 0 else right_axis_x
        if rv > 0:
            r_dm = (
                {
                    "raw_value": rv,
                    "axis": "width",
                    "group": f"{root}.right_bars",
                    "scale_span": max_r,
                }
                if wr >= 0.5
                else None
            )
            r_node = rect(
                f"{root}.right_bar_{i}",
                FramePt(right_axis_x, by, max(0.5, wr), bh),
                th["focal"] if is_focal else right_default_fill,
                data_metric=r_dm,
            )
            nodes.append(r_node)
            mark_nodes[f"{lbl}:right"] = r_node
            mark_nodes.setdefault(lbl, r_node)
        r_txt = _format_val(rv, right_unit)
        nodes.append(
            _text_node(
                f"{root}.right_val_{i}",
                FramePt(min(body.x2 - val_w, rx1 + 3.0), cy - 6.0, val_w, 12.0),
                [(r_txt, 8.0, th["focal"] if is_focal else th["ink"], True)],
                th,
                align="LEFT",
                valign="MIDDLE",
            )
        )

        anchor_map[lbl] = (body.cx, by, by + bh, lx0, rx1)
        anchor_map[f"{lbl}:left"] = ((lx0 + left_axis_x) / 2.0, by, by + bh, lx0, left_axis_x)
        anchor_map[f"{lbl}:right"] = ((right_axis_x + rx1) / 2.0, by, by + bh, right_axis_x, rx1)
        anchor_map[str(i)] = anchor_map[lbl]

        if i < n - 1:
            nodes.append(_hairline(f"{root}.rowrule_{i}", body.x, band_top + row_h, body.x2, band_top + row_h, th["muted"], width=0.3))

    ctx = AnnotationContext(
        plot_frame=FramePt(body.x, plot_y, body.w, plot_h),
        profile=tokens,
        x_to_pt=lambda v: right_axis_x + (float(v) / max_r) * w_right_max,
        y_to_pt=lambda idx: plot_y + row_h * (float(idx) + 0.5),
        node_prefix=f"{root}.ann",
        anchor_map=anchor_map,
        mark_nodes=mark_nodes,
    )
    return _finalize_3layer(
        canonical=canonical,
        root=root,
        outer_frame=_frame_of(spec),
        head=head,
        mark_list=nodes,
        ctx=ctx,
        annotations=eff_ann,
        anchor_out=anchor_out,
    )


# ==========================================================================
# B8 · quant-driver-tree
# ==========================================================================


def _quant_tree_depth(node: Mapping[str, Any]) -> int:
    kids = node.get("children") or []
    if not kids:
        return 1
    return 1 + max(_quant_tree_depth(k) for k in kids)


def _quant_tree_leaves(node: Mapping[str, Any]) -> int:
    kids = node.get("children") or []
    if not kids:
        return 1
    return sum(_quant_tree_leaves(k) for k in kids)


@register_solver(
    "B8",
    aliases=("quant-tree", "quant-driver-tree"),
    group="B",
    description="Quantitative KPI driver tree with arithmetic operator badges and orthogonal elbows.",
)
def solve_quant_tree(
    first: Mapping[str, Any],
    second: FramePt | Mapping[str, Any],
    third: StyleProfile,
    fourth: Any | None = None,
    *,
    annotations: Sequence[Mapping[str, Any]] | None = None,
    node_prefix: str | None = None,
    font_atlas: Any | None = None,
    anchor_out: dict[str, tuple[float, float, float, float, float]] | None = None,
    **kwargs: Any,
) -> Any:
    """Quantitative KPI driver tree with arithmetic operator badges."""
    canonical, spec, data, tokens, font_atlas, eff_ann = _parse_solver_args(
        first,
        second,
        third,
        fourth,
        default_prefix="b8_quant_tree",
        annotations=annotations,
        node_prefix=node_prefix,
        font_atlas=font_atlas,
        kwargs=kwargs,
    )
    th = _theme(tokens)
    root, body, head = _canvas(spec, th)
    tree = data.get("root")
    if not isinstance(tree, Mapping):
        raise ValueError("quant-tree requires data['root']")
    depth = min(_quant_tree_depth(tree), 4)
    n_leaves = min(_quant_tree_leaves(tree), 24)

    base_gap = 30.0
    card_w = max(84.0, min(176.0, (body.w - base_gap * (depth - 1)) / max(1, depth)))
    gap = (
        max(base_gap, min(72.0, (body.w - card_w * depth) / (depth - 1)))
        if depth >= 2
        else base_gap
    )
    row_h = max(1.0, body.h / max(1, n_leaves))
    card_h = max(11.0, min(44.0, row_h * 0.82))

    nodes: list[SceneNode] = []
    anchor_map: dict[str, tuple[float, float, float, float, float]] = {}
    mark_nodes: dict[str, SceneNode] = {}
    leaf_cursor = [0.0]
    _cy_of: dict[int, float] = {}

    def place(node: Mapping[str, Any], level: int) -> float:
        kids = [k for k in (node.get("children") or [])][: max(1, 24)]
        x = body.x + level * (card_w + gap)
        if kids:
            cys = [place(k, level + 1) for k in kids]
            cy = sum(cys) / len(cys)
        else:
            cy = body.y + row_h * (leaf_cursor[0] + 0.5)
            leaf_cursor[0] += 1.0
        y = cy - card_h / 2.0
        fill = th["focal"] if level == 0 else th["surface"]
        text_color = _on_fill(fill) if level == 0 else th["ink"]
        cr = min(3.5, card_h * 0.30)
        cadj = min(18000, int(round((cr / max(1.0, min(card_w, card_h))) * 50000.0)))
        card = round_tile(
            f"{root}.card_{level}_{len(nodes)}",
            FramePt(x, y, card_w, card_h),
            fill,
            corner_radius_pt=cr,
            ooxml_round_adj=cadj,
            stroke_hex=th["muted"] if level else None,
            stroke_width_pt=0.5 if level else 0.0,
        )
        nodes.append(card)

        lab = str(node.get("label", ""))
        if lab:
            anchor_map[lab] = (x + card_w / 2.0, y, y + card_h, x, x + card_w)
            mark_nodes[lab] = card
        val = str(node.get("value", ""))
        delta_raw = node.get("delta")
        lines: list[tuple[str, float, str, bool]] = []
        if card_h >= 30.0:
            lines.append((_fit(lab, card_w - 8.0, 8.5, bold=True, atlas=font_atlas), 8.5, text_color, True))
            if val:
                lines.append((_fit(val, card_w - 8.0, 9.0, bold=True, atlas=font_atlas), 9.0, text_color, True))
            if delta_raw not in (None, ""):
                try:
                    dv = float(delta_raw)
                    dcolor = th["pos"] if dv >= 0 else th["neg"]
                    dtxt = _fmt_variance(dv)
                except (TypeError, ValueError):
                    dcolor = text_color
                    dtxt = str(delta_raw)
                if level != 0:
                    lines.append((_fit(dtxt, card_w - 8.0, 7.0, atlas=font_atlas), 7.0, dcolor, False))
        else:
            lines.append((_fit(f"{lab} {val}".strip(), card_w - 8.0, 7.0, bold=True, atlas=font_atlas), 7.0, text_color, level == 0))
        nodes.append(
            _text_node(
                f"{root}.cardtxt_{level}_{len(nodes)}",
                FramePt(x + 4.0, y + 1.0, card_w - 8.0, max(4.0, card_h - 2.0)),
                lines,
                th,
                align="CENTER" if level == 0 else "LEFT",
                valign="MIDDLE",
                leading=1.05,
            )
        )

        # connectors + arithmetic operator badge for each child
        op_default = str(data.get("operator") or "×")
        for k in kids:
            kx = body.x + (level + 1) * (card_w + gap)
            kid_cy = _cy_of.get(id(k), cy)
            x_start = x + card_w
            x_mid = x_start + gap / 2.0
            x_end = kx
            nodes.append(
                _polyline(
                    f"{root}.elbow_{level}_{len(nodes)}",
                    [(x_start, cy), (x_mid, cy), (x_mid, kid_cy), (x_end, kid_cy)],
                    th["muted"],
                    width=0.75,
                )
            )
            op = str(k.get("operator") or op_default)
            d = 15.0
            bx = x_mid - d / 2.0
            by = (cy + kid_cy) / 2.0 - d / 2.0
            nodes.append(oval(f"{root}.op_{level}_{len(nodes)}", FramePt(bx, by, d, d), th["ground"], stroke_hex=th["ink"], stroke_width_pt=0.75))
            nodes.append(
                _text_node(
                    f"{root}.optxt_{level}_{len(nodes)}",
                    FramePt(bx, by, d, d),
                    [(op, 8.0, th["ink"], True)],
                    th,
                    align="CENTER",
                    valign="MIDDLE",
                )
            )
        _cy_of[id(node)] = cy
        return cy

    place(tree, 0)
    ctx = AnnotationContext(
        plot_frame=body,
        profile=tokens,
        x_to_pt=lambda lvl: body.x + float(lvl) * (card_w + gap) + card_w / 2.0,
        y_to_pt=lambda frac: body.y + float(frac) * body.h,
        node_prefix=f"{root}.ann",
        anchor_map=anchor_map,
        mark_nodes=mark_nodes,
    )
    return _finalize_3layer(
        canonical=canonical,
        root=root,
        outer_frame=_frame_of(spec),
        head=head,
        mark_list=nodes,
        ctx=ctx,
        annotations=eff_ann,
        anchor_out=anchor_out,
    )


# ==========================================================================
# B9 · consulting-gantt (advanced Executive Swimlane & Decision-Gate Gantt)
# ==========================================================================


def _parse_gantt_pos(
    val: Any,
    origin_date: _dt.date | None,
    total_days: float,
    n_months: int,
) -> float:
    """Convert an ISO date string or numeric month offset into ``[0, n_months]``."""
    if isinstance(val, (int, float)):
        return max(0.0, min(float(n_months), float(val)))
    if isinstance(val, str):
        s = val.strip()
        try:
            return max(0.0, min(float(n_months), float(s)))
        except ValueError:
            pass
        if origin_date is not None and total_days > 0:
            try:
                parsed = _dt.date.fromisoformat(s[:10])
                days = (parsed - origin_date).days
                return max(0.0, min(float(n_months), (days / total_days) * n_months))
            except ValueError:
                pass
    return 0.0


def _fmt_short_date(val: Any) -> str:
    if isinstance(val, str):
        try:
            d = _dt.date.fromisoformat(val.strip()[:10])
            return f"{d.day} {d.strftime('%b')}"
        except ValueError:
            return val.strip()
    return ""


def _chevron_bar(
    name: str,
    x: float,
    y: float,
    w: float,
    h: float,
    fill_hex: str,
    *,
    data_metric: dict[str, Any] | None = None,
) -> SceneNode:
    """Pentagon / chevron phase bar pointing right."""
    tip = min(max(4.5, h * 0.42), w * 0.35)
    cmds = [
        {"cmd": "M", "pts": [0.0, 0.0]},
        {"cmd": "L", "pts": [_round(max(0.5, w - tip), 3), 0.0]},
        {"cmd": "L", "pts": [_round(w, 3), _round(h / 2.0, 3)]},
        {"cmd": "L", "pts": [_round(max(0.5, w - tip), 3), _round(h, 3)]},
        {"cmd": "L", "pts": [0.0, _round(h, 3)]},
        {"cmd": "Z", "pts": []},
    ]
    return bezier_path(
        name,
        FramePt(x, y, max(0.5, w), max(0.5, h)),
        cmds,
        fill_hex=fill_hex,
        stroke_hex=None,
        stroke_width_pt=0.0,
        data_metric=data_metric,
    )


def _triangle_up(name: str, cx: float, cy: float, w: float, h: float, fill_hex: str) -> SceneNode:
    """Upward-pointing solid decision-gate triangle ▲."""
    cmds = [
        {"cmd": "M", "pts": [_round(w / 2.0, 3), 0.0]},
        {"cmd": "L", "pts": [_round(w, 3), _round(h, 3)]},
        {"cmd": "L", "pts": [0.0, _round(h, 3)]},
        {"cmd": "Z", "pts": []},
    ]
    return bezier_path(
        name,
        FramePt(cx - w / 2.0, cy - h / 2.0, w, h),
        cmds,
        fill_hex=fill_hex,
        stroke_hex=None,
        stroke_width_pt=0.0,
    )


@register_solver(
    "B9",
    aliases=("consulting-gantt", "gantt", "timeline-gantt"),
    group="B",
    description="Executive swimlane Gantt with 2-tier Quarter/Month header, phase chevrons, Today line, Decision gates, and true circular-wedge Harvey Ball status column.",
)
def solve_consulting_gantt(
    first: Mapping[str, Any],
    second: FramePt | Mapping[str, Any],
    third: StyleProfile,
    fourth: Any | None = None,
    *,
    annotations: Sequence[Mapping[str, Any]] | None = None,
    node_prefix: str | None = None,
    font_atlas: Any | None = None,
    anchor_out: dict[str, tuple[float, float, float, float, float]] | None = None,
    **kwargs: Any,
) -> Any:
    """Executive Swimlane & Decision-Gate Gantt."""
    canonical, spec, data, tokens, font_atlas, eff_ann = _parse_solver_args(
        first,
        second,
        third,
        fourth,
        default_prefix="b9_consulting_gantt",
        annotations=annotations,
        node_prefix=node_prefix,
        font_atlas=font_atlas,
        kwargs=kwargs,
    )
    th = _theme(tokens)
    root, body, head = _canvas(spec, th)
    raw_lanes = list(data.get("swimlanes") or data.get("lanes") or data.get("workstreams") or [])
    if not raw_lanes:
        raise ValueError("consulting-gantt requires non-empty data['swimlanes']")

    # Calendar timeline setup (supports explicit months/quarters AND/OR ISO start_date..end_date)
    origin_date: _dt.date | None = None
    total_days = 0.0
    if data.get("start_date") and data.get("end_date"):
        origin_date = _dt.date.fromisoformat(str(data["start_date"])[:10])
        end_dt = _dt.date.fromisoformat(str(data["end_date"])[:10])
        total_days = max(1.0, float((end_dt - origin_date).days))

    months: list[str] = [str(m) for m in (data.get("months") or [])]
    if not months:
        if origin_date is not None:
            cur_y, cur_m = origin_date.year, origin_date.month
            end_dt = _dt.date.fromisoformat(str(data["end_date"])[:10])
            while (cur_y, cur_m) <= (end_dt.year, end_dt.month):
                months.append(_dt.date(cur_y, cur_m, 1).strftime("%b"))
                cur_m += 1
                if cur_m > 12:
                    cur_m = 1
                    cur_y += 1
        else:
            months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun"]
    n_months = max(1, len(months))

    raw_quarters = list(data.get("quarters") or [])
    quarters: list[tuple[str, int]] = []
    if raw_quarters:
        for q in raw_quarters:
            if isinstance(q, Mapping):
                quarters.append((str(q.get("label", "")), max(1, int(q.get("span", 3)))))
            else:
                quarters.append((str(q), 3))
    else:
        q_idx = 1
        rem = n_months
        while rem > 0:
            sp = min(3, rem)
            quarters.append((f"Q{q_idx}", sp))
            q_idx += 1
            rem -= sp

    # Flatten swimlanes into rows (each task is a row; a lane without tasks becomes 1 row)
    flat_rows: list[dict[str, Any]] = []
    for li, lane in enumerate(raw_lanes):
        lane_label = str(lane.get("label") or f"Workstream {li + 1}")
        lane_lead = lane.get("lead")
        lane_status = lane.get("status")
        tasks = list(lane.get("tasks") or [])
        if not tasks:
            flat_rows.append(
                {
                    "lane_idx": li,
                    "lane_label": lane_label,
                    "label": lane_label,
                    "kind": str(lane.get("kind") or "phase"),
                    "start": lane.get("start", 0.0),
                    "end": lane.get("end", n_months),
                    "date_label": lane.get("date_label"),
                    "lead": lane_lead,
                    "status": lane_status,
                    "focal": bool(lane.get("focal")),
                    "is_first_in_lane": True,
                }
            )
        else:
            for ti, task in enumerate(tasks):
                flat_rows.append(
                    {
                        "lane_idx": li,
                        "lane_label": lane_label,
                        "label": str(task.get("label") or lane_label),
                        "kind": str(task.get("kind") or ("phase" if ti == 0 else "task")).strip().lower(),
                        "start": task.get("start", 0.0),
                        "end": task.get("end", n_months),
                        "date_label": task.get("date_label"),
                        "lead": task.get("lead") if task.get("lead") is not None else (lane_lead if ti == 0 else None),
                        "status": task.get("status") if task.get("status") is not None else (lane_status if ti == 0 else None),
                        "focal": bool(task.get("focal") or (ti == 0 and lane.get("focal"))),
                        "is_first_in_lane": ti == 0,
                    }
                )

    has_lead = any(r["lead"] not in (None, "") for r in flat_rows) or bool(data.get("show_lead_col", False))
    has_status = any(r["status"] is not None for r in flat_rows) or bool(data.get("show_status_col", False))
    gates = list(data.get("decision_gates") or data.get("gates") or data.get("milestones") or [])
    event_windows = list(data.get("event_windows") or data.get("windows") or [])
    today_raw = data.get("today")

    left_w = min(176.0, max(110.0, body.w * 0.23))
    lead_w = 56.0 if has_lead else 0.0
    status_w = 42.0 if has_status else 0.0
    cal_x = body.x + left_w
    cal_w = max(120.0, body.w - left_w - lead_w - status_w)
    lead_x = cal_x + cal_w
    status_x = lead_x + lead_w

    q_hdr_h = 16.0
    m_hdr_h = 15.0
    hdr_h = q_hdr_h + m_hdr_h
    today_top_pad = 13.0 if today_raw is not None else 0.0
    gate_h = 28.0 if gates else 0.0

    cal_top = body.y + hdr_h + today_top_pad
    cal_bottom = body.y + body.h - gate_h
    cal_h = max(24.0, cal_bottom - cal_top)
    n_rows = len(flat_rows)
    row_h = cal_h / max(1, n_rows)
    month_w = cal_w / n_months

    def x_of_pos(pos: float) -> float:
        return cal_x + (max(0.0, min(float(n_months), pos)) / n_months) * cal_w

    def x_of_val(val: Any) -> float:
        return x_of_pos(_parse_gantt_pos(val, origin_date, total_days, n_months))

    nodes: list[SceneNode] = []
    anchor_map: dict[str, tuple[float, float, float, float, float]] = {}
    mark_nodes: dict[str, SceneNode] = {}

    # 1. Alternating recessed swimlane row backgrounds (#F8FAFC / #FFFFFF)
    alt_bg = th["surface"] if th["surface"].upper() != "#FFFFFF" else "#F8FAFC"
    for ri, row in enumerate(flat_rows):
        ry = cal_top + ri * row_h
        row_bg = alt_bg if (row["lane_idx"] % 2 == 1) else th["ground"]
        nodes.append(rect(f"{root}.lane_bg_{ri}", FramePt(body.x, ry, body.w, row_h), row_bg))

    # 2. Translucent vertical rangeX event windows (behind bars)
    for wi, win in enumerate(event_windows):
        wx0 = x_of_val(win.get("start", 0.0))
        wx1 = x_of_val(win.get("end", n_months))
        if wx1 < wx0:
            wx0, wx1 = wx1, wx0
        ww = max(2.0, wx1 - wx0)
        nodes.append(
            rect(
                f"{root}.window_{wi}",
                FramePt(wx0, cal_top, ww, cal_h),
                th["focal"] if win.get("focal") else th["muted"],
                fill_opacity=0.12,
            )
        )
        if win.get("label"):
            nodes.append(
                _text_node(
                    f"{root}.winlab_{wi}",
                    FramePt(wx0 + 2.0, cal_top + 1.0, max(18.0, ww - 4.0), 11.0),
                    [(_fit(str(win["label"]), max(18.0, ww - 4.0), 7.0, bold=True, atlas=font_atlas), 7.0, th["muted"], True)],
                    th,
                    align="CENTER",
                    valign="TOP",
                )
            )

    # 3. 2-tier Quarter / Month calendar header + vertical 0.5pt month lines (bezier_path, SLOP-15 safe)
    nodes.append(rect(f"{root}.q_hdr_bg", FramePt(body.x, body.y, body.w, q_hdr_h), th["ink"]))
    nodes.append(rect(f"{root}.m_hdr_bg", FramePt(body.x, body.y + q_hdr_h, body.w, m_hdr_h), th["surface"]))

    # Left header title + Lead / Status column headers
    nodes.append(
        _text_node(
            f"{root}.workstream_hdr",
            FramePt(body.x + 4.0, body.y, max(20.0, left_w - 8.0), q_hdr_h),
            [(str(data.get("workstream_header") or "Workstream / Activity"), 8.0, _on_fill(th["ink"]), True)],
            th,
            align="LEFT",
            valign="MIDDLE",
        )
    )
    if has_lead:
        nodes.append(
            _text_node(
                f"{root}.lead_hdr",
                FramePt(lead_x + 2.0, body.y, lead_w - 4.0, q_hdr_h),
                [(str(data.get("lead_header") or "Lead"), 8.0, _on_fill(th["ink"]), True)],
                th,
                align="CENTER",
                valign="MIDDLE",
            )
        )
    if has_status:
        nodes.append(
            _text_node(
                f"{root}.status_hdr",
                FramePt(status_x + 2.0, body.y, status_w - 4.0, q_hdr_h),
                [(str(data.get("status_header") or "Status"), 8.0, _on_fill(th["ink"]), True)],
                th,
                align="CENTER",
                valign="MIDDLE",
            )
        )

    # Quarter labels
    m_cursor = 0
    for qi, (qlab, qspan) in enumerate(quarters):
        qx = cal_x + m_cursor * month_w
        qw = min(qspan, max(0, n_months - m_cursor)) * month_w
        if qw <= 0:
            break
        nodes.append(
            _text_node(
                f"{root}.q_hdr_{qi}",
                FramePt(qx + 2.0, body.y + 1.0, max(8.0, qw - 4.0), max(8.0, q_hdr_h - 2.0)),
                [(_fit(qlab, max(12.0, qw - 4.0), 8.0, bold=True, atlas=font_atlas), 8.0, _on_fill(th["ink"]), True)],
                th,
                align="CENTER",
                valign="MIDDLE",
            )
        )
        if qi > 0:
            nodes.append(_polyline(f"{root}.q_sep_{qi}", [(qx, body.y), (qx, body.y + q_hdr_h)], "#FFFFFF", width=0.6))
        m_cursor += qspan

    # Month labels + 0.5pt vertical calendar gridlines spanning rows & decision-gate band
    grid_bottom = cal_bottom + gate_h
    grid_top = body.y + hdr_h + 0.5
    for mi, mlab in enumerate(months):
        mx = cal_x + mi * month_w
        nodes.append(
            _text_node(
                f"{root}.m_hdr_{mi}",
                FramePt(mx + 2.0, body.y + q_hdr_h + 1.0, max(8.0, month_w - 4.0), max(8.0, m_hdr_h - 2.0)),
                [(_fit(mlab, max(10.0, month_w - 4.0), 7.5, atlas=font_atlas), 7.5, th["ink"], False)],
                th,
                align="CENTER",
                valign="MIDDLE",
            )
        )
        nodes.append(
            _polyline(
                f"{root}.backdrop.m_grid_{mi}",
                [(mx, grid_top), (mx, grid_bottom)],
                th["muted"],
                width=0.5,
            )
        )
    nodes.append(
        _polyline(
            f"{root}.backdrop.m_grid_end",
            [(cal_x + cal_w, grid_top), (cal_x + cal_w, grid_bottom)],
            th["muted"],
            width=0.5,
        )
    )
    nodes.append(_hairline(f"{root}.hdr_rule", body.x, body.y + hdr_h, body.x2, body.y + hdr_h, th["ink"], width=0.6))

    # Vertical dashed Today guide line (emitted as calendar backdrop behind bars) + header badge
    if today_raw is not None:
        tx = x_of_val(today_raw)
        today_lbl = str(data.get("today_label") or "Today")
        nodes.append(
            _polyline(
                f"{root}.backdrop.today_line",
                [(tx, cal_top), (tx, grid_bottom)],
                th["focal"],
                width=0.95,
                dash="dashed",
            )
        )
        tw = max(32.0, _measure(today_lbl, 7.2, bold=True, atlas=font_atlas) + 8.0)
        tlx = min(max(cal_x, tx - tw / 2.0), cal_x + cal_w - tw)
        nodes.append(
            _text_node(
                f"{root}.today_lbl",
                FramePt(tlx, body.y + hdr_h + 1.0, tw, max(10.0, today_top_pad - 2.0)),
                [(today_lbl, 7.2, th["focal"], True)],
                th,
                align="CENTER",
                valign="MIDDLE",
            )
        )

    # 4. Swimlane task / phase bars + Y-synced Lead & true Harvey Ball Status columns
    ramp = th["ramp"] if th["ramp"] else [th["surface"]]
    task_fill_default = ramp[max(0, len(ramp) - 2)]

    for ri, row in enumerate(flat_rows):
        ry = cal_top + ri * row_h
        cy = ry + row_h / 2.0
        row_bg = alt_bg if (row["lane_idx"] % 2 == 1) else th["ground"]
        is_phase = row["kind"] in ("phase", "chevron", "workstream")
        is_focal = row["focal"]

        # Left workstream / activity label
        indent = 4.0 if (row["is_first_in_lane"] or is_phase) else 12.0
        nodes.append(
            _text_node(
                f"{root}.rowlbl_{ri}",
                FramePt(body.x + indent, ry + 1.0, max(16.0, left_w - indent - 4.0), max(8.0, row_h - 2.0)),
                [
                    (
                        _fit(row["label"], max(16.0, left_w - indent - 4.0), 8.0, bold=(is_phase or is_focal), atlas=font_atlas),
                        8.0,
                        th["ink"],
                        is_phase or is_focal,
                    )
                ],
                th,
                align="LEFT",
                valign="MIDDLE",
            )
        )

        # Bar geometry with Tufte duration data_metric
        p0 = _parse_gantt_pos(row["start"], origin_date, total_days, n_months)
        p1 = _parse_gantt_pos(row["end"], origin_date, total_days, n_months)
        if p1 < p0:
            p0, p1 = p1, p0
        dur = max(0.0, p1 - p0)
        bx0 = x_of_pos(p0)
        bx1 = x_of_pos(p1)
        bw = max(2.0, bx1 - bx0)
        bh = min(18.0 if is_phase else 15.0, max(8.0, row_h * (0.62 if is_phase else 0.52)))
        by = cy - bh / 2.0

        bar_fill = th["focal"] if is_focal else (th["ink"] if is_phase else task_fill_default)
        dm = (
            {
                "raw_value": dur,
                "axis": "width",
                "group": f"{root}.timeline",
                "scale_span": float(n_months),
            }
            if dur > 1e-6 and (bx1 - bx0) >= 2.0
            else None
        )
        if is_phase:
            bar_node = _chevron_bar(f"{root}.phase_{ri}", bx0, by, bw, bh, bar_fill, data_metric=dm)
        else:
            cr = min(3.0, bh * 0.28)
            cadj = min(16000, int(round((cr / max(1.0, min(bw, bh))) * 50000.0)))
            bar_node = round_tile(
                f"{root}.task_{ri}",
                FramePt(bx0, by, bw, bh),
                bar_fill,
                corner_radius_pt=cr,
                ooxml_round_adj=cadj,
            )
            if dm is not None:
                bar_node.data_metric = dm
        nodes.append(bar_node)

        anchor_tuple = ((bx0 + bx1) / 2.0, by, by + bh, bx0, bx1)
        anchor_map[row["label"]] = anchor_tuple
        anchor_map[str(ri)] = anchor_tuple
        mark_nodes[row["label"]] = bar_node

        # Inline date pill text (inside bar if wide enough, else cleanly to the right)
        date_txt = str(row["date_label"]) if row.get("date_label") else ""
        if not date_txt and isinstance(row["start"], str) and isinstance(row["end"], str) and "-" in row["start"]:
            s_d, e_d = _fmt_short_date(row["start"]), _fmt_short_date(row["end"])
            if s_d and e_d:
                date_txt = f"{s_d} – {e_d}"
        if date_txt:
            need_w = _measure(date_txt, 7.0, atlas=font_atlas) + 8.0
            if bw >= need_w + (6.0 if is_phase else 2.0):
                nodes.append(
                    _text_node(
                        f"{root}.date_{ri}",
                        FramePt(bx0 + 4.0, by, max(12.0, bw - (10.0 if is_phase else 8.0)), bh),
                        [(date_txt, 7.0, _on_fill(bar_fill), False)],
                        th,
                        align="CENTER",
                        valign="MIDDLE",
                    )
                )
            elif bx1 + 4.0 + min(need_w, 72.0) <= cal_x + cal_w - 2.0:
                dw = min(need_w, (cal_x + cal_w) - (bx1 + 6.0))
                nodes.append(
                    _text_node(
                        f"{root}.date_{ri}",
                        FramePt(bx1 + 4.0, by, dw, bh),
                        [(_fit(date_txt, dw, 7.0, atlas=font_atlas), 7.0, th["muted"], False)],
                        th,
                        align="LEFT",
                        valign="MIDDLE",
                    )
                )

        # Y-synced Lead column
        if has_lead and row["lead"] not in (None, ""):
            nodes.append(
                _text_node(
                    f"{root}.lead_{ri}",
                    FramePt(lead_x + 2.0, ry + 1.0, lead_w - 4.0, max(8.0, row_h - 2.0)),
                    [(_fit(str(row["lead"]), lead_w - 4.0, 7.5, atlas=font_atlas), 7.5, th["ink"], False)],
                    th,
                    align="CENTER",
                    valign="MIDDLE",
                )
            )

        # Y-synced Status column using TRUE circular-wedge Harvey Ball
        if has_status and row["status"] is not None:
            raw_st = float(row["status"])
            q_score = int(round(raw_st * 4.0)) if (0.0 < raw_st <= 1.0 and not isinstance(row["status"], int)) else int(round(raw_st))
            r_hb = min(4.8, max(3.5, row_h * 0.28))
            nodes.append(
                harvey_ball_node(
                    f"{root}.status_{ri}",
                    status_x + status_w / 2.0,
                    cy,
                    r_hb,
                    q_score,
                    th["ink"],
                    th["focal"] if is_focal else th["ink"],
                    ground_hex=row_bg,
                )
            )

        if not (gates and ri == n_rows - 1):
            nodes.append(_hairline(f"{root}.rowrule_{ri}", body.x, ry + row_h, body.x2, ry + row_h, th["muted"], width=0.3))

    # 5. Dedicated bottom Decision gates row (▲ SC1, ▲ SC2, focal ■ Project end)
    if gates:
        nodes.append(rect(f"{root}.gates_bg", FramePt(body.x, cal_bottom, body.w, gate_h), th["surface"]))
        nodes.append(_hairline(f"{root}.gates_top", body.x, cal_bottom, body.x2, cal_bottom, th["ink"], width=0.6))
        nodes.append(
            _text_node(
                f"{root}.gates_hdr",
                FramePt(body.x + 4.0, cal_bottom + 2.0, max(20.0, left_w - 8.0), max(8.0, gate_h - 4.0)),
                [(str(data.get("gates_header") or "Decision gates"), 8.0, th["ink"], True)],
                th,
                align="LEFT",
                valign="MIDDLE",
            )
        )
        # Sort gates horizontally and pack labels cleanly so zero overlap occurs
        parsed_gates = sorted(
            [
                (
                    x_of_val(g.get("at", g.get("date", g.get("position", 0.0)))),
                    str(g.get("label") or f"G{gi + 1}"),
                    str(g.get("kind") or "gate").strip().lower(),
                    bool(g.get("focal")),
                )
                for gi, g in enumerate(gates)
            ],
            key=lambda item: item[0],
        )
        marker_cy = cal_bottom + 8.5
        lbl_y = cal_bottom + 14.5
        prev_right_x = cal_x - 10.0
        for gi, (gx, glab, gkind, gfocal) in enumerate(parsed_gates):
            is_end = gkind in ("end", "project_end", "finish", "square") or gfocal
            if is_end:
                sq = 6.5
                nodes.append(
                    rect(
                        f"{root}.gate_mark_{gi}",
                        FramePt(gx - sq / 2.0, marker_cy - sq / 2.0, sq, sq),
                        th["focal"],
                    )
                )
            else:
                nodes.append(_triangle_up(f"{root}.gate_mark_{gi}", gx, marker_cy, 7.5, 6.5, th["ink"]))
            gw = max(28.0, min(92.0, _measure(glab, 7.2, bold=is_end, atlas=font_atlas) + 12.0))
            glx = min(max(cal_x, gx - gw / 2.0), cal_x + cal_w - gw)
            if glx < prev_right_x + 2.0:
                glx = min(cal_x + cal_w - gw, prev_right_x + 2.0)
            prev_right_x = glx + gw
            nodes.append(
                _text_node(
                    f"{root}.gate_lbl_{gi}",
                    FramePt(glx, lbl_y, gw, 12.0),
                    [(_fit(glab, gw - 6.0, 7.2, bold=is_end, atlas=font_atlas), 7.2, th["focal"] if is_end else th["ink"], is_end)],
                    th,
                    align="CENTER",
                    valign="MIDDLE",
                    word_wrap=False,
                )
            )
            anchor_map[glab] = (gx, cal_bottom + 2.0, cal_bottom + gate_h, gx - 4.0, gx + 4.0)

    ctx = AnnotationContext(
        plot_frame=FramePt(cal_x, cal_top, cal_w, cal_h),
        profile=tokens,
        x_to_pt=lambda v: x_of_val(v),
        y_to_pt=lambda idx: cal_top + row_h * (float(idx) + 0.5),
        node_prefix=f"{root}.ann",
        anchor_map=anchor_map,
        mark_nodes=mark_nodes,
    )
    return _finalize_3layer(
        canonical=canonical,
        root=root,
        outer_frame=_frame_of(spec),
        head=head,
        mark_list=nodes,
        ctx=ctx,
        annotations=eff_ann,
        anchor_out=anchor_out,
    )


# --------------------------------------------------------------------------
# Registry bridge (backward-compatible v1.0 SOLVERS + v2.0 SOLVER_IDS_V2)
# --------------------------------------------------------------------------

SOLVERS: dict[str, Callable[..., Any]] = {
    "waterfall": solve_waterfall,
    "marimekko": solve_marimekko,
    "dumbbell": solve_dumbbell,
    "bar-table": solve_bar_table,
    "economist-line": solve_economist_line,
    "cost-curve": solve_cost_curve,
    "diverging": solve_diverging,
    "quant-tree": solve_quant_tree,
}

SOLVER_IDS: dict[str, str] = {
    "B1": "waterfall",
    "B2": "marimekko",
    "B3": "dumbbell",
    "B4": "bar-table",
    "B5": "economist-line",
    "B6": "cost-curve",
    "B7": "diverging",
    "B8": "quant-tree",
}

SOLVER_IDS_V2: dict[str, str] = {
    "B1": "waterfall",
    "B1b": "segmented-waterfall",
    "B2": "marimekko",
    "B2b": "unit-mekko",
    "B3": "dumbbell",
    "B4": "bar-table",
    "B5": "economist-line",
    "B6": "cost-curve",
    "B7": "diverging",
    "B7b": "butterfly-tornado",
    "B8": "quant-tree",
    "B9": "consulting-gantt",
}


def register_all(register_fn: Callable[..., Any]) -> list[str]:
    """Late-bind the eight classic Group B solvers (legacy helper)."""
    registered: list[str] = []
    for name, fn in SOLVERS.items():
        try:
            register_fn(name, fn)
        except TypeError:
            register_fn(name)(fn)
        registered.append(name)
    return registered
