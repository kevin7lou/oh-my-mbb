"""Group A · The 6 Signature Quantitative Chart Solvers.

Implements:
  - A1 ``rank-bump-cards``     Rank cards + protruding circular badges + orthogonal arrows
  - A2 ``bubble-4d``           4D bubble matrix (exact sqrt(V) radii, 5-stop ramp, 8-octant labels, dual legend)
  - A3 ``rounded-heatmap``     Borderless constant-curvature 3.5pt rounded tiles + WCAG >=4.5:1 ink
  - A4 ``hairline-lollipop``   0.75-1.0pt hairline stems + focal dots + group mean dashes + native chart slot
  - A5 ``stacked-alluvial``    Stacked columns + 0.32-opacity cubic-Bezier ribbons + Y/X synced strips
  - A6 ``nested-area``         Exact sqrt(V) area-proportional nested squares/circles + 45° multiplier arrow
"""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from ..ir.collision import (
    Bubble,
    LabelBox,
    PeerFontHarmonizer,
    PlacedLabel2D,
    count_overlaps_2d,
    route_labels_2d,
)
from ..ir.nodes import (
    ChartSeries,
    FramePt,
    Paragraph,
    PathCommand,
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
from ..tokens.font_atlas import FontAtlas, wrap_kinsoku
from ..tokens.oklch import Oklch, OklchBrandEngine, best_foreground, hex_to_oklch, normalize_hex, oklch_to_hex
from ..tokens.profiles import StyleProfile
from .annotations import AnnotationContext, render_annotations
from .registry import register_solver

__all__ = [
    "solve_rank_bump_cards",
    "solve_bubble_4d",
    "solve_rounded_heatmap",
    "solve_hairline_lollipop",
    "solve_stacked_alluvial",
    "solve_nested_area",
]


# --------------------------------------------------------------------------
# Shared geometry & typography helpers
# --------------------------------------------------------------------------


def _atlas_for(profile: StyleProfile) -> FontAtlas:
    return FontAtlas(
        profile.fonts.body_latin_primary,
        profile.fonts.body_ea_primary,
    )


def _ooxml_round_adj(corner_radius_pt: float, w: float, h: float) -> int:
    dim = min(w, h)
    if dim <= 1e-6:
        return 0
    return max(0, min(50000, int(round(corner_radius_pt / dim * 50000.0))))


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def _nice_max(max_val: float) -> float:
    if max_val <= 0:
        return 100.0
    exp = math.floor(math.log10(max_val))
    base = 10.0**exp
    frac = max_val / base
    for mult in (1.0, 1.2, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0):
        if frac <= mult:
            return mult * base
    return 10.0 * base


def _dashed_line(
    name: str,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    *,
    stroke_hex: str,
    stroke_width_pt: float = 0.65,
    dash: str = "dashed",
    arrow_end: str = "none",
) -> SceneNode:
    min_x, min_y = min(x1, x2), min(y1, y2)
    node = bezier_path(
        name,
        FramePt(min_x, min_y, max(0.5, abs(x2 - x1)), max(0.5, abs(y2 - y1))),
        [
            PathCommand("M", [x1 - min_x, y1 - min_y]),
            PathCommand("L", [x2 - min_x, y2 - min_y]),
        ],
        stroke_hex=stroke_hex,
        stroke_width_pt=stroke_width_pt,
        arrow_end=arrow_end,
    )
    node.stroke_dash = dash
    return node


def _series_palette(profile: StyleProfile, count: int) -> list[str]:
    ramp = list(profile.sequential_ramp)
    if count <= 1:
        return [profile.focal_accent_hex]
    if count <= len(ramp):
        indices = [round(i * (len(ramp) - 1) / (count - 1)) for i in range(count)]
        colors = [ramp[len(ramp) - 1 - idx] for idx in indices]
        colors[0] = profile.focal_accent_hex
        return colors
    engine = OklchBrandEngine(profile.focal_accent_hex)
    full = list(reversed(engine.ramp))
    return [full[i % len(full)] for i in range(count)]


def _tint_color(hex_color: str, target_l: float = 0.84) -> str:
    c = hex_to_oklch(hex_color)
    return oklch_to_hex(Oklch(L=target_l, C=min(c.C * 0.55, 0.08), H=c.H))


def _resolve_1d_vertical_slots(
    centers: Sequence[float],
    heights: Sequence[float],
    y_min: float,
    y_max: float,
    min_gap: float = 2.5,
) -> list[float]:
    """Deterministically pack vertical center positions with zero overlap."""
    n = len(centers)
    if n == 0:
        return []
    order = sorted(range(n), key=lambda i: centers[i])
    ys = [float(centers[i]) for i in order]
    hs = [float(heights[i]) for i in order]

    ys[0] = max(y_min + hs[0] / 2.0, ys[0])
    for k in range(1, n):
        min_y = ys[k - 1] + (hs[k - 1] + hs[k]) / 2.0 + min_gap
        if ys[k] < min_y:
            ys[k] = min_y

    if ys[-1] > y_max - hs[-1] / 2.0:
        ys[-1] = y_max - hs[-1] / 2.0
        for k in range(n - 2, -1, -1):
            max_y = ys[k + 1] - (hs[k + 1] + hs[k]) / 2.0 - min_gap
            if ys[k] > max_y:
                ys[k] = max_y

    out = [0.0] * n
    for pos, idx in enumerate(order):
        out[idx] = ys[pos]
    return out


def _box_overlaps(a: PlacedLabel2D, b: PlacedLabel2D, pad: float = 0.5) -> bool:
    return (
        abs(a.cx - b.cx) < (a.w + b.w) / 2.0 + pad
        and abs(a.cy - b.cy) < (a.h + b.h) / 2.0 + pad
    )


def _guarantee_zero_overlaps_2d(
    placed: list[PlacedLabel2D],
    bubbles: Sequence[Bubble],
    bounds: tuple[float, float, float, float],
    *,
    gap: float = 3.0,
) -> list[PlacedLabel2D]:
    """Deterministic post-pass ensuring ``count_overlaps_2d(placed) == 0``."""
    if count_overlaps_2d(placed) == 0:
        return placed

    x0, y0, x1, y1 = bounds
    for _ in range(300):
        moved = False
        for i in range(len(placed)):
            for j in range(i + 1, len(placed)):
                p, q = placed[i], placed[j]
                dx = q.cx - p.cx
                dy = q.cy - p.cy
                ox = (p.w + q.w) / 2.0 + gap - abs(dx)
                oy = (p.h + q.h) / 2.0 + gap - abs(dy)
                if ox > 0 and oy > 0:
                    if oy <= ox:
                        shift = oy / 2.0 + 0.5
                        sign = 1.0 if dy >= 0 else -1.0
                        p.cy = _clamp(p.cy - sign * shift, y0 + p.h / 2.0, y1 - p.h / 2.0)
                        q.cy = _clamp(q.cy + sign * shift, y0 + q.h / 2.0, y1 - q.h / 2.0)
                    else:
                        shift = ox / 2.0 + 0.5
                        sign = 1.0 if dx >= 0 else -1.0
                        p.cx = _clamp(p.cx - sign * shift, x0 + p.w / 2.0, x1 - p.w / 2.0)
                        q.cx = _clamp(q.cx + sign * shift, x0 + q.w / 2.0, x1 - q.w / 2.0)
                    moved = True
        if not moved or count_overlaps_2d(placed) == 0:
            break

    if count_overlaps_2d(placed) == 0:
        return placed

    accepted: list[PlacedLabel2D] = []
    for item in sorted(placed, key=lambda p: (p.cy, p.cx)):
        if not any(_box_overlaps(item, other, pad=1.0) for other in accepted):
            accepted.append(item)
            continue
        b = bubbles[item.bubble_index] if item.bubble_index < len(bubbles) else Bubble(item.cx, item.cy, 6.0)
        found = False
        for ring in range(1, 36):
            step = ring * 8.0
            for angle_idx in range(16):
                ang = (2.0 * math.pi * angle_idx) / 16.0
                cx = _clamp(b.cx + math.cos(ang) * (b.r + step), x0 + item.w / 2.0, x1 - item.w / 2.0)
                cy = _clamp(b.cy + math.sin(ang) * (b.r + step), y0 + item.h / 2.0, y1 - item.h / 2.0)
                cand = PlacedLabel2D(cx, cy, item.w, item.h, item.octant, item.bubble_index, item.text)
                if not any(_box_overlaps(cand, other, pad=1.0) for other in accepted):
                    item.cx, item.cy = cx, cy
                    accepted.append(item)
                    found = True
                    break
            if found:
                break
        if not found:
            y_cursor = y0 + item.h / 2.0
            while y_cursor <= y1 - item.h / 2.0:
                x_cursor = x0 + item.w / 2.0
                while x_cursor <= x1 - item.w / 2.0:
                    cand = PlacedLabel2D(x_cursor, y_cursor, item.w, item.h, item.octant, item.bubble_index, item.text)
                    if not any(_box_overlaps(cand, other, pad=1.0) for other in accepted):
                        item.cx, item.cy = x_cursor, y_cursor
                        accepted.append(item)
                        found = True
                        break
                    x_cursor += 12.0
                if found:
                    break
                y_cursor += 10.0
            if not found:
                accepted.append(item)

    return placed


def _format_number(val: float, prefix: str = "", suffix: str = "") -> str:
    if abs(val - round(val)) < 1e-6:
        body = f"{int(round(val)):,}"
    elif abs(val) >= 100:
        body = f"{val:,.1f}"
    else:
        body = f"{val:,.2f}".rstrip("0").rstrip(".")
    return f"{prefix}{body}{suffix}"


# ==========================================================================
# A1 · rank-bump-cards
# ==========================================================================


@register_solver(
    "rank-bump-cards",
    aliases=("A1", "a1", "rank_bump_cards"),
    group="A",
    description="Multi-period rank trajectory cards with protruding circular badges and orthogonal arrows",
)
def solve_rank_bump_cards(
    data: Mapping[str, Any],
    frame: FramePt,
    profile: StyleProfile,
    *,
    annotations: Sequence[Mapping[str, Any]] | None = None,
    node_prefix: str = "exhibit.a1",
    **kwargs: Any,
) -> list[SceneNode]:
    """Compile A1 rank-bump-cards into canonical SceneNodes."""
    atlas = _atlas_for(profile)

    raw_columns = data.get("columns") or data.get("rankings")
    periods: list[str] = []
    col_items: list[list[Mapping[str, Any]]] = []
    if isinstance(raw_columns, Mapping):
        periods = [str(p) for p in (data.get("periods") or list(raw_columns.keys()))]
        col_items = [list(raw_columns.get(p, [])) for p in periods]
    elif isinstance(raw_columns, Sequence):
        for col in raw_columns:
            periods.append(str(col.get("period", "")))
            col_items.append(list(col.get("items", [])))
    else:
        raise ValueError("A1 rank-bump-cards requires 'columns' or 'rankings'")

    num_cols = len(periods)
    max_rows = max((len(items) for items in col_items), default=0)
    if num_cols == 0 or max_rows == 0:
        raise ValueError("A1 rank-bump-cards requires at least one period and one ranked item")

    value_suffix = str(data.get("value_suffix", "%"))
    show_ranks = bool(data.get("show_rank_numbers", True))
    focal_set = {str(x) for x in (data.get("focal_entities") or [])}
    tier_palette = list(data.get("tier_palette") or [])
    if not tier_palette:
        ramp = list(profile.sequential_ramp)
        tier_palette = [ramp[4], ramp[3], ramp[2], ramp[1], "#D6D9DE"]

    rank_strip_w = 24.0 if show_ranks else 0.0
    header_h = 24.0
    top_pad = 6.0
    bot_pad = 8.0
    avail_h = max(60.0, frame.h - header_h - top_pad - bot_pad)

    row_gap = _clamp(avail_h * 0.055, 11.5, 17.3)
    card_h = (avail_h - row_gap * max(0, max_rows - 1)) / max_rows
    if card_h > 40.5:
        card_h = 40.5
        row_gap = min(22.0, (avail_h - card_h * max_rows) / max(1, max_rows - 1)) if max_rows > 1 else 0.0
    elif card_h < 22.0:
        row_gap = max(6.0, (avail_h - 22.0 * max_rows) / max(1, max_rows - 1)) if max_rows > 1 else 0.0
        card_h = max(18.0, (avail_h - row_gap * max(0, max_rows - 1)) / max_rows)

    badge_d = 0.76 * card_h
    gutter_x = max(52.0, frame.w * 0.095) if num_cols > 1 else 0.0
    usable_w = frame.w - rank_strip_w - badge_d / 2.0 - 4.0
    if num_cols > 1 and (usable_w - gutter_x * (num_cols - 1)) / num_cols < 80.0:
        gutter_x = max(36.0, (usable_w - 80.0 * num_cols) / (num_cols - 1))
    card_w = (usable_w - gutter_x * max(0, num_cols - 1)) / num_cols

    grid_top = frame.y + header_h + top_pad
    col_x = [frame.x + rank_strip_w + j * (card_w + gutter_x) for j in range(num_cols)]
    row_y = [grid_top + r * (card_h + row_gap) for r in range(max_rows)]

    header_nodes: list[SceneNode] = []
    rank_nodes: list[SceneNode] = []
    card_nodes: list[SceneNode] = []
    badge_nodes: list[SceneNode] = []
    connector_nodes: list[SceneNode] = []
    card_label_boxes: list[SceneNode] = []
    badge_label_boxes: list[SceneNode] = []

    for j, period in enumerate(periods):
        header_nodes.append(
            textbox(
                f"{node_prefix}.header_{j}",
                FramePt(col_x[j], frame.y, card_w, 18.0),
                text=period,
                size_pt=11.0,
                color_hex=profile.primary_ink_hex,
                latin_font=profile.fonts.headline_latin_primary,
                ea_font=profile.fonts.headline_ea_primary,
                bold=True,
                align="CENTER",
                valign="MIDDLE",
                word_wrap=False,
            )
        )
        header_nodes.append(
            hairline_rule(
                f"{node_prefix}.header_rule_{j}",
                col_x[j],
                frame.y + 20.0,
                col_x[j] + card_w,
                frame.y + 20.0,
                profile.primary_ink_hex,
                width_pt=0.75,
            )
        )

    if show_ranks:
        rank_labels = list(data.get("rank_labels") or [f"#{r + 1}" for r in range(max_rows)])
        for r in range(max_rows):
            rank_nodes.append(
                textbox(
                    f"{node_prefix}.rank_{r}",
                    FramePt(frame.x, row_y[r], rank_strip_w - 4.0, card_h),
                    text=str(rank_labels[r] if r < len(rank_labels) else f"#{r + 1}"),
                    size_pt=9.5,
                    color_hex=profile.muted_fill_hex if profile.muted_fill_hex != "#FFFFFF" else profile.primary_ink_hex,
                    latin_font=profile.fonts.body_latin_primary,
                    ea_font=profile.fonts.body_ea_primary,
                    bold=True,
                    align="RIGHT",
                    valign="MIDDLE",
                    word_wrap=False,
                )
            )

    pos_map: list[dict[str, tuple[int, bool, str]]] = [{} for _ in range(num_cols)]

    for j, items in enumerate(col_items):
        for r, item in enumerate(items):
            entity = str(item.get("entity") or item.get("label") or f"Item {r + 1}")
            is_focal = bool(item.get("focal")) or (entity in focal_set)
            if item.get("fill_hex"):
                fill_hex = normalize_hex(str(item["fill_hex"]))
            elif is_focal:
                fill_hex = profile.focal_accent_hex
            elif "tier" in item and isinstance(item["tier"], int):
                t_idx = _clamp(item["tier"] - 1, 0, len(tier_palette) - 1)
                fill_hex = normalize_hex(tier_palette[int(t_idx)])
            else:
                fill_hex = normalize_hex(tier_palette[min(r, len(tier_palette) - 1)])

            ink_hex, _ = best_foreground(fill_hex, min_contrast=4.5)
            card_frame = FramePt(col_x[j], row_y[r], card_w, card_h)
            card_nodes.append(
                rect(
                    f"{node_prefix}.card_c{j}_r{r}",
                    card_frame,
                    fill_hex=fill_hex,
                )
            )

            label_x = col_x[j] + 7.0
            label_w = max(24.0, card_w - badge_d / 2.0 - 11.0)
            label_size = 9.0
            if atlas.measure(entity, label_size, bold=is_focal) > label_w * 1.9:
                label_size = 8.0
            lbl_node = textbox(
                f"{node_prefix}.card_label_c{j}_r{r}",
                FramePt(label_x, row_y[r] + 2.0, label_w, max(12.0, card_h - 4.0)),
                text=entity,
                size_pt=label_size,
                color_hex=ink_hex,
                latin_font=profile.fonts.body_latin_primary,
                ea_font=profile.fonts.body_ea_primary,
                bold=is_focal,
                align="LEFT",
                leading_mult=1.18,
                valign="MIDDLE",
                word_wrap=True,
            )
            card_label_boxes.append(lbl_node)

            badge_cx = col_x[j] + card_w
            badge_cy = row_y[r] + card_h / 2.0
            badge_fill = normalize_hex(str(item.get("badge_fill_hex") or fill_hex))
            badge_ink, _ = best_foreground(badge_fill, min_contrast=4.5)
            badge_frame = FramePt(badge_cx - badge_d / 2.0, badge_cy - badge_d / 2.0, badge_d, badge_d)
            badge_nodes.append(
                oval(
                    f"{node_prefix}.badge_c{j}_r{r}",
                    badge_frame,
                    fill_hex=badge_fill,
                    stroke_hex="#FFFFFF",
                    stroke_width_pt=1.2,
                )
            )

            val_text = item.get("value_text")
            if val_text is None:
                val = item.get("value", "")
                val_text = _format_number(float(val), suffix=value_suffix) if isinstance(val, (int, float)) else str(val)
            badge_text_w = badge_d * 0.88
            badge_text_h = badge_d * 0.64
            badge_lbl = textbox(
                f"{node_prefix}.badge_val_c{j}_r{r}",
                FramePt(
                    badge_cx - badge_text_w / 2.0,
                    badge_cy - badge_text_h / 2.0,
                    badge_text_w,
                    badge_text_h,
                ),
                text=str(val_text),
                size_pt=8.5,
                color_hex=badge_ink,
                latin_font=profile.fonts.body_latin_primary,
                ea_font=profile.fonts.body_ea_primary,
                bold=True,
                align="CENTER",
                valign="MIDDLE",
                word_wrap=False,
            )
            badge_label_boxes.append(badge_lbl)
            pos_map[j][entity] = (r, is_focal, fill_hex)

    PeerFontHarmonizer.harmonize_nodes(card_label_boxes)
    PeerFontHarmonizer.harmonize_nodes(badge_label_boxes)

    for j in range(num_cols - 1):
        pairs: list[tuple[str, int, int, bool]] = []
        for entity, (r0, focal0, _) in pos_map[j].items():
            if entity in pos_map[j + 1]:
                r1, focal1, _ = pos_map[j + 1][entity]
                pairs.append((entity, r0, r1, focal0 or focal1))
        pairs.sort(key=lambda t: (t[1] + t[2], t[1], t[2]))
        m = len(pairs)
        origin_x = col_x[j] + card_w + badge_d / 2.0 + 2.0
        target_x = col_x[j + 1] - 3.0
        span_x = max(8.0, target_x - origin_x)

        for k, (entity, r0, r1, is_focal) in enumerate(pairs):
            y0 = row_y[r0] + card_h / 2.0
            y1 = row_y[r1] + card_h / 2.0
            stroke_hex = profile.focal_accent_hex if is_focal else "#111111"
            stroke_w = 1.0 if is_focal else 0.65
            min_y, max_y = min(y0, y1), max(y0, y1)
            conn_frame = FramePt(origin_x, min_y - 1.0, span_x, max(2.0, max_y - min_y + 2.0))
            if abs(y0 - y1) < 1e-6:
                cmds = [
                    PathCommand("M", [0.0, 1.0]),
                    PathCommand("L", [span_x, 1.0]),
                ]
            else:
                x_mid_local = ((k + 1) / (m + 1)) * span_x
                cmds = [
                    PathCommand("M", [0.0, y0 - (min_y - 1.0)]),
                    PathCommand("L", [x_mid_local, y0 - (min_y - 1.0)]),
                    PathCommand("L", [x_mid_local, y1 - (min_y - 1.0)]),
                    PathCommand("L", [span_x, y1 - (min_y - 1.0)]),
                ]
            connector_nodes.append(
                bezier_path(
                    f"{node_prefix}.connector_g{j}_{k}",
                    conn_frame,
                    cmds,
                    stroke_hex=stroke_hex,
                    stroke_width_pt=stroke_w,
                    arrow_end="triangle",
                )
            )

    ann_ctx: AnnotationContext | None = None
    if annotations:
        period_idx = {p: i for i, p in enumerate(periods)}
        anchor_map: dict[str, tuple[float, float, float, float, float]] = {}
        for j, period in enumerate(periods):
            anchor_map[period] = (
                col_x[j] + card_w / 2.0,
                grid_top,
                row_y[-1] + card_h,
                col_x[j],
                col_x[j] + card_w,
            )
            for entity, (r, _f, _col) in pos_map[j].items():
                anchor_map[f"{period}:{entity}"] = (
                    col_x[j] + card_w / 2.0,
                    row_y[r],
                    row_y[r] + card_h,
                    col_x[j],
                    col_x[j] + card_w,
                )
        ann_ctx = AnnotationContext(
            plot_frame=FramePt(col_x[0], grid_top, col_x[-1] + card_w - col_x[0], avail_h),
            profile=profile,
            node_prefix=f"{node_prefix}.ann",
            x_to_pt=lambda v: (
                col_x[period_idx[str(v)]] + card_w / 2.0
                if str(v) in period_idx
                else col_x[int(_clamp(float(v), 0, num_cols - 1))] + card_w / 2.0
            ),
            y_to_pt=lambda v: row_y[int(_clamp(float(v), 0, max_rows - 1))] + card_h / 2.0,
            atlas=atlas,
            anchor_map=anchor_map,
        )

    nodes: list[SceneNode] = []
    if ann_ctx is not None:
        nodes.extend(render_annotations(annotations, ann_ctx, layer="underlay"))
    nodes.append(group(f"{node_prefix}.headers", frame, header_nodes))
    if rank_nodes:
        nodes.append(group(f"{node_prefix}.ranks", frame, rank_nodes))
    nodes.extend(
        [
            group(f"{node_prefix}.connectors", frame, connector_nodes),
            group(f"{node_prefix}.cards", frame, card_nodes + card_label_boxes),
            group(f"{node_prefix}.badges", frame, badge_nodes + badge_label_boxes),
        ]
    )
    if ann_ctx is not None:
        nodes.extend(render_annotations(annotations, ann_ctx, layer="overlay"))

    return nodes


# ==========================================================================
# A2 · bubble-4d (bubble-4d-matrix)
# ==========================================================================


@register_solver(
    "bubble-4d",
    aliases=("A2", "a2", "bubble-4d-matrix", "bubble_4d", "bubble_4d_matrix"),
    group="A",
    description="4D bubble matrix with exact sqrt(V) area scaling, 5-stop lightness ramp, 8-octant labels, and dual legend",
)
def solve_bubble_4d(
    data: Mapping[str, Any],
    frame: FramePt,
    profile: StyleProfile,
    *,
    annotations: Sequence[Mapping[str, Any]] | None = None,
    node_prefix: str = "exhibit.a2",
    **kwargs: Any,
) -> list[SceneNode]:
    """Compile A2 bubble-4d matrix into canonical SceneNodes."""
    points = list(data.get("points") or [])
    if not points:
        raise ValueError("A2 bubble-4d requires a non-empty 'points' list")

    atlas = _atlas_for(profile)
    x_min, x_max = [float(v) for v in (data.get("x_domain") or [0.0, 1.0])]
    y_min, y_max = [float(v) for v in (data.get("y_domain") or [0.0, 1.0])]
    if x_max <= x_min or y_max <= y_min:
        raise ValueError("A2 bubble-4d domains must have max > min")

    x_ticks = [float(t) for t in (data.get("x_ticks") or [x_min + i * (x_max - x_min) / 5.0 for i in range(6)])]
    y_ticks = [float(t) for t in (data.get("y_ticks") or [y_min + i * (y_max - y_min) / 5.0 for i in range(6)])]
    x_label = str(data.get("x_label", "Innovation (0 = lower; 1 = higher)"))
    y_label = str(data.get("y_label", "Interest (0 = lower; 1 = higher)"))
    show_grid = bool(data.get("show_grid", False))
    ramp = list(data.get("tier_colors") or profile.sequential_ramp)

    legend_w = _clamp(frame.w * 0.25, 148.0, 210.0)
    legend_gap = 20.0
    left_margin = 52.0
    bottom_margin = 40.0
    top_margin = 22.0

    avail_plot_w = max(120.0, frame.w - left_margin - legend_w - legend_gap)
    avail_plot_h = max(120.0, frame.h - top_margin - bottom_margin)
    side = min(avail_plot_w, avail_plot_h)

    plot_x = frame.x + left_margin + (avail_plot_w - side) * 0.35
    plot_y = frame.y + top_margin + (avail_plot_h - side) * 0.5
    plot_frame = FramePt(plot_x, plot_y, side, side)

    legend_x = plot_frame.x2 + legend_gap
    legend_w_actual = max(120.0, frame.x2 - legend_x)

    def x_to_pt(v: Any) -> float:
        return plot_frame.x + ((float(v) - x_min) / (x_max - x_min)) * plot_frame.w

    def y_to_pt(v: Any) -> float:
        return plot_frame.y2 - ((float(v) - y_min) / (y_max - y_min)) * plot_frame.h

    legend_sizes = [float(v) for v in (data.get("size_legend_values") or [25.0, 50.0, 100.0, 200.0])]
    positive_sizes = [float(p["size"]) for p in points if float(p.get("size", 0)) > 0]
    v_max = max(positive_sizes + legend_sizes) if (positive_sizes or legend_sizes) else 1.0
    r_max = float(data.get("max_radius_pt", min(26.0, side * 0.082)))
    scale_k = r_max / math.sqrt(v_max)

    axis_nodes: list[SceneNode] = []
    axis_nodes.append(
        rect(
            f"{node_prefix}.plot_perimeter",
            plot_frame,
            fill_hex=None,
            stroke_hex="#8C939D",
            stroke_width_pt=0.6,
        )
    )

    quad = data.get("quadrant_rules")
    if isinstance(quad, Mapping):
        qx = x_to_pt(quad.get("x", (x_min + x_max) / 2.0))
        qy = y_to_pt(quad.get("y", (y_min + y_max) / 2.0))
        axis_nodes.append(
            _dashed_line(
                f"{node_prefix}.quadrant_v",
                qx,
                plot_frame.y,
                qx,
                plot_frame.y2,
                stroke_hex="#CBD5E1",
                stroke_width_pt=0.5,
                dash="dashed",
            )
        )
        axis_nodes.append(
            _dashed_line(
                f"{node_prefix}.quadrant_h",
                plot_frame.x,
                qy,
                plot_frame.x2,
                qy,
                stroke_hex="#CBD5E1",
                stroke_width_pt=0.5,
                dash="dashed",
            )
        )

    tick_label_w = 26.0
    for idx, tx in enumerate(x_ticks):
        px = x_to_pt(tx)
        axis_nodes.append(
            hairline_rule(f"{node_prefix}.xtick_{idx}", px, plot_frame.y2, px, plot_frame.y2 + 3.5, "#8C939D", width_pt=0.6)
        )
        axis_nodes.append(
            textbox(
                f"{node_prefix}.xtick_lbl_{idx}",
                FramePt(px - tick_label_w / 2.0, plot_frame.y2 + 7.0, tick_label_w, 12.0),
                text=f"{tx:g}",
                size_pt=8.0,
                color_hex="#475569",
                latin_font=profile.fonts.body_latin_primary,
                ea_font=profile.fonts.body_ea_primary,
                align="CENTER",
                valign="TOP",
                word_wrap=False,
            )
        )

    for idx, ty in enumerate(y_ticks):
        py = y_to_pt(ty)
        if show_grid and y_min < ty < y_max:
            axis_nodes.append(
                hairline_rule(f"{node_prefix}.ygrid_{idx}", plot_frame.x, py, plot_frame.x2, py, "#EFEFEF", width_pt=0.4)
            )
        axis_nodes.append(
            hairline_rule(f"{node_prefix}.ytick_{idx}", plot_frame.x - 3.5, py, plot_frame.x, py, "#8C939D", width_pt=0.6)
        )
        axis_nodes.append(
            textbox(
                f"{node_prefix}.ytick_lbl_{idx}",
                FramePt(plot_frame.x - 32.0, py - 6.0, 26.0, 12.0),
                text=f"{ty:g}",
                size_pt=8.0,
                color_hex="#475569",
                latin_font=profile.fonts.body_latin_primary,
                ea_font=profile.fonts.body_ea_primary,
                align="RIGHT",
                valign="MIDDLE",
                word_wrap=False,
            )
        )

    axis_nodes.append(
        textbox(
            f"{node_prefix}.x_axis_title",
            FramePt(plot_frame.x, plot_frame.y2 + 21.5, plot_frame.w, 14.0),
            text=x_label,
            size_pt=8.5,
            color_hex=profile.primary_ink_hex,
            latin_font=profile.fonts.body_latin_primary,
            ea_font=profile.fonts.body_ea_primary,
            bold=True,
            align="CENTER",
            valign="MIDDLE",
            word_wrap=False,
        )
    )
    y_title_w = min(plot_frame.h, max(96.0, atlas.measure(y_label, 8.5, bold=True) + 12.0))
    y_title_h = 14.0
    y_title_cx = max(frame.x + y_title_h / 2.0, plot_frame.x - 42.0)
    y_title_cy = plot_frame.cy
    axis_nodes.append(
        textbox(
            f"{node_prefix}.y_axis_title",
            FramePt(y_title_cx - y_title_w / 2.0, y_title_cy - y_title_h / 2.0, y_title_w, y_title_h),
            text=y_label,
            size_pt=8.5,
            color_hex=profile.primary_ink_hex,
            latin_font=profile.fonts.body_latin_primary,
            ea_font=profile.fonts.body_ea_primary,
            bold=True,
            align="CENTER",
            valign="MIDDLE",
            word_wrap=False,
            rotation_deg=-90.0,
        )
    )

    bubbles: list[Bubble] = []
    bubble_meta: list[tuple[Mapping[str, Any], float, float, float, str]] = []
    for p in points:
        cx = x_to_pt(p["x"])
        cy = y_to_pt(p["y"])
        val = max(0.0, float(p["size"]))
        radius = scale_k * math.sqrt(val) if val > 0 else 3.5
        tier = int(p.get("tier", 3))
        t_idx = int(_clamp(tier - 1, 0, len(ramp) - 1))
        fill_hex = normalize_hex(str(p.get("fill_hex") or ramp[t_idx]))
        bubbles.append(Bubble(cx=cx, cy=cy, r=radius, name=str(p.get("label", ""))))
        bubble_meta.append((p, cx, cy, radius, fill_hex))

    bubble_nodes: list[SceneNode] = []
    mark_nodes: dict[str, SceneNode] = {}
    draw_order = sorted(range(len(bubbles)), key=lambda i: -bubbles[i].r)
    for idx in draw_order:
        p, cx, cy, r, fill_hex = bubble_meta[idx]
        overlaps_neighbor = any(
            j != idx and math.hypot(cx - bubbles[j].cx, cy - bubbles[j].cy) < (r + bubbles[j].r) * 0.92
            for j in range(len(bubbles))
        )
        opacity = 0.88 if overlaps_neighbor else 0.95
        raw_sz = float(p.get("size", 0.0))
        dm = (
            {
                "raw_value": raw_sz,
                "baseline_value": 0.0,
                "axis": "area",
                "group": f"{node_prefix}.bubbles",
                "label": str(p.get("label", f"bubble_{idx}")),
            }
            if raw_sz > 0.0
            else None
        )
        b_node = oval(
            f"{node_prefix}.bubble_{idx}",
            FramePt(cx - r, cy - r, 2.0 * r, 2.0 * r),
            fill_hex=fill_hex,
            stroke_hex="#FFFFFF",
            stroke_width_pt=0.75,
            fill_opacity=opacity,
            data_metric=dm,
        )
        bubble_nodes.append(b_node)
        lbl_key = str(p.get("label", ""))
        if lbl_key:
            mark_nodes[lbl_key] = b_node

    lbl_size_pt = 8.0
    label_boxes: list[LabelBox] = []
    for p in points:
        txt = str(p.get("label", ""))
        w = min(98.0, max(28.0, atlas.measure(txt, lbl_size_pt, bold=bool(p.get("focal"))) + 6.0))
        h = 12.5
        label_boxes.append(LabelBox(w=w, h=h, text=txt, preferred_octant=p.get("preferred_octant")))

    label_bounds = (
        plot_frame.x + 2.0,
        plot_frame.y + 2.0,
        plot_frame.x2 - 2.0,
        plot_frame.y2 - 2.0,
    )
    placed = route_labels_2d(
        bubbles,
        label_boxes,
        canvas=label_bounds,
        gap=4.5,
        iterations=250,
    )
    placed = _guarantee_zero_overlaps_2d(placed, bubbles, label_bounds, gap=2.5)

    # Obstacle-aware refinement: keep every bubble label clear of neighbor bubbles,
    # horizontal gridlines, quadrant crosshairs, and previously placed leaders/labels.
    static_obstacles: list[tuple[float, float, float, float]] = [
        (b.cx - b.r - 1.5, b.cy - b.r - 1.5, b.cx + b.r + 1.5, b.cy + b.r + 1.5)
        for b in bubbles
    ]
    if show_grid:
        for ty in y_ticks:
            if y_min < ty < y_max:
                py = y_to_pt(ty)
                static_obstacles.append((plot_frame.x, py - 1.2, plot_frame.x2, py + 1.2))
    if isinstance(quad, Mapping):
        qx = x_to_pt(quad.get("x", (x_min + x_max) / 2.0))
        qy = y_to_pt(quad.get("y", (y_min + y_max) / 2.0))
        static_obstacles.append((plot_frame.x, qy - 1.2, plot_frame.x2, qy + 1.2))
        static_obstacles.append((qx - 1.2, plot_frame.y, qx + 1.2, plot_frame.y2))

    def _aabb_overlaps(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
        return (min(a[2], b[2]) - max(a[0], b[0]) > 0.0) and (min(a[3], b[3]) - max(a[1], b[1]) > 0.0)

    def _leader_aabb(b: Bubble, cx: float, cy: float, w: float, h: float) -> tuple[float, float, float, float] | None:
        nx = _clamp(b.cx, cx - w / 2.0, cx + w / 2.0)
        ny = _clamp(b.cy, cy - h / 2.0, cy + h / 2.0)
        dc = math.hypot(nx - b.cx, ny - b.cy)
        if dc - b.r <= 6.0 or dc <= 1e-6:
            return None
        ux = (nx - b.cx) / dc
        uy = (ny - b.cy) / dc
        sx, sy = b.cx + ux * (b.r + 1.5), b.cy + uy * (b.r + 1.5)
        ex, ey = nx - ux * 1.5, ny - uy * 1.5
        return (min(sx, ex) - 0.8, min(sy, ey) - 0.8, max(sx, ex) + 0.8, max(sy, ey) + 0.8)

    bx0, by0, bx1, by1 = label_bounds
    accepted_labels: list[tuple[float, float, float, float]] = []
    accepted_leaders: list[tuple[float, float, float, float]] = []
    order = sorted(
        range(len(placed)),
        key=lambda k: (0 if points[placed[k].bubble_index].get("focal") else 1, -bubbles[placed[k].bubble_index].r),
    )
    for k in order:
        pl = placed[k]
        b = bubbles[pl.bubble_index]
        hw, hh = pl.w / 2.0, pl.h / 2.0

        def _is_clear(cx: float, cy: float, *, check_static: bool = True) -> bool:
            cand = (cx - hw - 1.2, cy - hh - 1.2, cx + hw + 1.2, cy + hh + 1.2)
            if any(_aabb_overlaps(cand, prev) for prev in accepted_labels):
                return False
            if check_static:
                if any(_aabb_overlaps(cand, obs) for obs in static_obstacles):
                    return False
                if any(_aabb_overlaps(cand, ldr) for ldr in accepted_leaders):
                    return False
                lbox = _leader_aabb(b, cx, cy, pl.w, pl.h)
                if lbox is not None and any(_aabb_overlaps(lbox, prev) for prev in accepted_labels):
                    return False
            return True

        if not _is_clear(pl.cx, pl.cy, check_static=True):
            best_pos: tuple[float, float] | None = None
            best_dist = float("inf")
            for dist in range(4, 156, 4):
                for ang_idx in range(24):
                    ang = (2.0 * math.pi * ang_idx) / 24.0
                    cx = _clamp(b.cx + math.cos(ang) * (b.r + dist), bx0 + hw, bx1 - hw)
                    cy = _clamp(b.cy + math.sin(ang) * (b.r + dist), by0 + hh, by1 - hh)
                    if _is_clear(cx, cy, check_static=True):
                        d = math.hypot(cx - b.cx, cy - b.cy)
                        if d < best_dist:
                            best_dist = d
                            best_pos = (cx, cy)
                if best_pos is not None:
                    break
            if best_pos is None:
                gy = by0 + hh
                while gy <= by1 - hh:
                    gx = bx0 + hw
                    while gx <= bx1 - hw:
                        if _is_clear(gx, gy, check_static=True):
                            d = math.hypot(gx - b.cx, gy - b.cy)
                            if d < best_dist:
                                best_dist = d
                                best_pos = (gx, gy)
                        gx += 10.0
                    gy += 7.0
            if best_pos is None and not _is_clear(pl.cx, pl.cy, check_static=False):
                # Extreme dense-cluster fallback: guarantee zero label-label overlaps
                gy = by0 + hh
                while gy <= by1 - hh:
                    gx = bx0 + hw
                    while gx <= bx1 - hw:
                        if _is_clear(gx, gy, check_static=False):
                            d = math.hypot(gx - b.cx, gy - b.cy)
                            if d < best_dist:
                                best_dist = d
                                best_pos = (gx, gy)
                        gx += 10.0
                    gy += 7.0
            if best_pos is not None:
                pl.cx, pl.cy = best_pos

        accepted_labels.append((pl.cx - hw, pl.cy - hh, pl.cx + hw, pl.cy + hh))
        lbox = _leader_aabb(b, pl.cx, pl.cy, pl.w, pl.h)
        if lbox is not None:
            accepted_leaders.append(lbox)

    if count_overlaps_2d(placed) > 0:
        placed = _guarantee_zero_overlaps_2d(placed, bubbles, label_bounds, gap=2.5)

    leader_nodes: list[SceneNode] = []
    label_nodes: list[SceneNode] = []
    for pl in placed:
        b = bubbles[pl.bubble_index]
        p = points[pl.bubble_index]
        is_focal = bool(p.get("focal"))
        near_x = _clamp(b.cx, pl.cx - pl.w / 2.0, pl.cx + pl.w / 2.0)
        near_y = _clamp(b.cy, pl.cy - pl.h / 2.0, pl.cy + pl.h / 2.0)
        dist_center = math.hypot(near_x - b.cx, near_y - b.cy)
        displacement = dist_center - b.r
        if displacement > 6.0 and dist_center > 1e-6:
            ux = (near_x - b.cx) / dist_center
            uy = (near_y - b.cy) / dist_center
            sx = b.cx + ux * (b.r + 1.5)
            sy = b.cy + uy * (b.r + 1.5)
            ex = near_x - ux * 1.5
            ey = near_y - uy * 1.5
            leader_nodes.append(
                hairline_rule(
                    f"{node_prefix}.leader_{pl.bubble_index}",
                    sx,
                    sy,
                    ex,
                    ey,
                    "#6B7280",
                    width_pt=0.5,
                )
            )
        label_nodes.append(
            textbox(
                f"{node_prefix}.label_{pl.bubble_index}",
                FramePt(pl.cx - pl.w / 2.0, pl.cy - pl.h / 2.0, pl.w, pl.h),
                text=pl.text,
                size_pt=lbl_size_pt,
                color_hex=profile.focal_accent_hex if is_focal else profile.primary_ink_hex,
                latin_font=profile.fonts.body_latin_primary,
                ea_font=profile.fonts.body_ea_primary,
                bold=is_focal,
                align="CENTER",
                valign="MIDDLE",
                word_wrap=False,
            )
        )

    legend_nodes: list[SceneNode] = []
    tier_title = str(data.get("tier_legend_title", "Adoption score (1 = low; 5 = high)"))
    tier_labels = [str(x) for x in (data.get("tier_labels") or ["1", "2", "3", "4", "5"])]

    leg_y = plot_frame.y
    legend_nodes.append(
        textbox(
            f"{node_prefix}.legend_tier_title",
            FramePt(legend_x, leg_y, legend_w_actual, 24.0),
            text=tier_title,
            size_pt=8.5,
            color_hex=profile.primary_ink_hex,
            latin_font=profile.fonts.body_latin_primary,
            ea_font=profile.fonts.body_ea_primary,
            bold=True,
            align="LEFT",
            leading_mult=1.2,
            valign="TOP",
            word_wrap=True,
        )
    )

    n_tiers = len(ramp)
    dot_d = 14.0
    slot_w = min(28.0, legend_w_actual / max(1, n_tiers))
    dot_y = leg_y + 28.0
    for idx, hex_col in enumerate(ramp):
        cx = legend_x + idx * slot_w + slot_w / 2.0
        legend_nodes.append(
            oval(
                f"{node_prefix}.legend_tier_dot_{idx}",
                FramePt(cx - dot_d / 2.0, dot_y, dot_d, dot_d),
                fill_hex=hex_col,
                stroke_hex="#CBD5E1",
                stroke_width_pt=0.4,
            )
        )
        t_lbl = tier_labels[idx] if idx < len(tier_labels) else str(idx + 1)
        legend_nodes.append(
            textbox(
                f"{node_prefix}.legend_tier_lbl_{idx}",
                FramePt(cx - slot_w / 2.0 + 1.0, dot_y + dot_d + 3.0, slot_w - 2.0, 12.0),
                text=t_lbl,
                size_pt=8.0,
                color_hex="#475569",
                latin_font=profile.fonts.body_latin_primary,
                ea_font=profile.fonts.body_ea_primary,
                align="CENTER",
                valign="TOP",
                word_wrap=False,
            )
        )

    size_title = str(data.get("size_legend_title", "Equity investment (bubble area ∝ value)"))
    size_prefix = str(data.get("size_unit_prefix", "$"))
    size_suffix = str(data.get("size_unit_suffix", "B"))
    size_y = dot_y + dot_d + 30.0
    legend_nodes.append(
        textbox(
            f"{node_prefix}.legend_size_title",
            FramePt(legend_x, size_y, legend_w_actual, 24.0),
            text=size_title,
            size_pt=8.5,
            color_hex=profile.primary_ink_hex,
            latin_font=profile.fonts.body_latin_primary,
            ea_font=profile.fonts.body_ea_primary,
            bold=True,
            align="LEFT",
            leading_mult=1.2,
            valign="TOP",
            word_wrap=True,
        )
    )

    sorted_leg = sorted(legend_sizes, reverse=True)
    max_leg_r = scale_k * math.sqrt(max(sorted_leg)) if sorted_leg else r_max
    leg_scale = min(1.0, (legend_w_actual * 0.44) / max(1.0, max_leg_r))
    leg_radii = [scale_k * math.sqrt(v) * leg_scale for v in sorted_leg]
    max_drawn_r = max(leg_radii) if leg_radii else 20.0
    leg_cx = legend_x + max_drawn_r + 6.0
    leg_bottom_y = min(plot_frame.y2 - 4.0, size_y + 28.0 + 2.0 * max_drawn_r)

    raw_label_ys = [leg_bottom_y - 2.0 * r for r in leg_radii]
    packed_label_ys = _resolve_1d_vertical_slots(
        raw_label_ys,
        [11.5] * len(raw_label_ys),
        size_y + 26.0,
        leg_bottom_y + 6.0,
        min_gap=2.0,
    )
    tick_end_x = leg_cx + max_drawn_r + 14.0
    lbl_w = max(36.0, frame.x2 - tick_end_x - 2.0)

    for idx, (val, r, top_y, lbl_y) in enumerate(zip(sorted_leg, leg_radii, raw_label_ys, packed_label_ys)):
        legend_nodes.append(
            oval(
                f"{node_prefix}.legend_size_circle_{idx}",
                FramePt(leg_cx - r, leg_bottom_y - 2.0 * r, 2.0 * r, 2.0 * r),
                fill_hex=None,
                stroke_hex="#475569",
                stroke_width_pt=0.6,
            )
        )
        legend_nodes.append(
            _dashed_line(
                f"{node_prefix}.legend_size_tick_{idx}",
                leg_cx,
                top_y,
                tick_end_x,
                lbl_y,
                stroke_hex="#94A3B8",
                stroke_width_pt=0.5,
                dash="dashed",
            )
        )
        legend_nodes.append(
            textbox(
                f"{node_prefix}.legend_size_lbl_{idx}",
                FramePt(tick_end_x + 3.0, lbl_y - 5.5, lbl_w, 11.5),
                text=_format_number(val, prefix=size_prefix, suffix=size_suffix),
                size_pt=8.0,
                color_hex="#334155",
                latin_font=profile.fonts.body_latin_primary,
                ea_font=profile.fonts.body_ea_primary,
                align="LEFT",
                valign="MIDDLE",
                word_wrap=False,
            )
        )

    ann_ctx: AnnotationContext | None = None
    if annotations:
        pt_lookup = {str(p.get("label", "")): (bubbles[i].cx, bubbles[i].cy) for i, p in enumerate(points)}
        anchor_map = {
            str(p.get("label", f"bubble_{i}")): (
                bubbles[i].cx,
                bubbles[i].cy - bubbles[i].r,
                bubbles[i].cy + bubbles[i].r,
                bubbles[i].cx - bubbles[i].r,
                bubbles[i].cx + bubbles[i].r,
            )
            for i, p in enumerate(points)
        }
        ann_ctx = AnnotationContext(
            plot_frame=plot_frame,
            profile=profile,
            node_prefix=f"{node_prefix}.ann",
            x_to_pt=x_to_pt,
            y_to_pt=y_to_pt,
            point_lookup=lambda _s, cat: pt_lookup.get(str(cat)),
            atlas=atlas,
            anchor_map=anchor_map,
            mark_nodes=mark_nodes,
        )

    nodes: list[SceneNode] = []
    if ann_ctx is not None:
        nodes.extend(render_annotations(annotations, ann_ctx, layer="underlay"))
    nodes.extend(
        [
            group(f"{node_prefix}.axes", frame, axis_nodes),
            group(f"{node_prefix}.bubbles", plot_frame, bubble_nodes),
            group(f"{node_prefix}.leaders", plot_frame, leader_nodes),
            group(f"{node_prefix}.labels", plot_frame, label_nodes),
            group(f"{node_prefix}.legend", FramePt(legend_x, plot_frame.y, legend_w_actual, plot_frame.h), legend_nodes),
        ]
    )
    if ann_ctx is not None:
        nodes.extend(render_annotations(annotations, ann_ctx, layer="overlay"))

    return nodes


# ==========================================================================
# A3 · rounded-heatmap (rounded-tile-heatmap)
# ==========================================================================


@register_solver(
    "rounded-heatmap",
    aliases=("A3", "a3", "rounded-tile-heatmap", "rounded_heatmap", "rounded_tile_heatmap"),
    group="A",
    description="Borderless constant-curvature 3.5pt rounded-tile cross-tab matrix with WCAG >=4.5:1 ink",
)
def solve_rounded_heatmap(
    data: Mapping[str, Any],
    frame: FramePt,
    profile: StyleProfile,
    *,
    annotations: Sequence[Mapping[str, Any]] | None = None,
    node_prefix: str = "exhibit.a3",
    **kwargs: Any,
) -> list[SceneNode]:
    """Compile A3 rounded-tile heatmap into canonical SceneNodes."""
    row_labels = [str(x) for x in (data.get("row_labels") or [])]
    col_labels = [str(x) for x in (data.get("col_labels") or [])]
    cells = list(data.get("cells") or [])
    if not row_labels or not col_labels or len(cells) != len(row_labels):
        raise ValueError("A3 rounded-heatmap requires matching 'row_labels', 'col_labels', and 'cells'")

    atlas = _atlas_for(profile)
    n_rows = len(row_labels)
    n_cols = len(col_labels)
    corner_r = float(data.get("corner_radius_pt", 3.5))
    gutter = float(data.get("gutter_pt", 3.5))

    focal_hex = normalize_hex(str(data.get("focal_color_hex") or profile.focal_accent_hex))
    secondary_hex = normalize_hex(str(data.get("secondary_color_hex") or _tint_color(focal_hex, target_l=0.82)))
    recessed_hex = normalize_hex(str(data.get("recessed_color_hex") or profile.recessed_surface_hex))
    baseline_hex = normalize_hex(str(data.get("baseline_color_hex") or "#ECEAE4"))
    ramp = list(profile.sequential_ramp)

    row_axis_title = str(data.get("row_axis_title", ""))
    col_axis_title = str(data.get("col_axis_title", ""))

    col_title_h = 18.0 if col_axis_title else 0.0
    row_title_w = 24.0 if row_axis_title else 0.0

    header_row_h = min(38.0, max(24.0, frame.h * 0.12))
    row_header_w = min(145.0, max(86.0, frame.w * 0.22))

    grid_x = frame.x + row_title_w
    grid_y = frame.y + col_title_h
    avail_w = frame.w - row_title_w - row_header_w - gutter * n_cols
    avail_h = frame.h - col_title_h - header_row_h - gutter * n_rows
    cell_w = max(40.0, avail_w / n_cols)
    cell_h = max(30.0, avail_h / n_rows)

    title_nodes: list[SceneNode] = []
    header_nodes: list[SceneNode] = []
    cell_nodes: list[SceneNode] = []
    cell_textboxes: list[SceneNode] = []

    if col_axis_title:
        title_nodes.append(
            textbox(
                f"{node_prefix}.col_axis_title",
                FramePt(grid_x + row_header_w + gutter, frame.y, n_cols * cell_w + (n_cols - 1) * gutter, col_title_h - 2.0),
                text=col_axis_title,
                size_pt=9.5,
                color_hex=profile.primary_ink_hex,
                latin_font=profile.fonts.headline_latin_primary,
                ea_font=profile.fonts.headline_ea_primary,
                bold=True,
                align="CENTER",
                valign="MIDDLE",
                word_wrap=False,
            )
        )
    if row_axis_title:
        data_grid_h = n_rows * cell_h + (n_rows - 1) * gutter
        rt_w = min(data_grid_h, max(64.0, atlas.measure(row_axis_title, 9.0, bold=True) + 12.0))
        rt_h = 14.0
        rt_cx = frame.x + (row_title_w - 2.0) / 2.0
        rt_cy = grid_y + header_row_h + gutter + data_grid_h / 2.0
        title_nodes.append(
            textbox(
                f"{node_prefix}.row_axis_title",
                FramePt(rt_cx - rt_w / 2.0, rt_cy - rt_h / 2.0, rt_w, rt_h),
                text=row_axis_title,
                size_pt=9.0,
                color_hex=profile.primary_ink_hex,
                latin_font=profile.fonts.headline_latin_primary,
                ea_font=profile.fonts.headline_ea_primary,
                bold=True,
                align="CENTER",
                valign="MIDDLE",
                word_wrap=False,
                rotation_deg=-90.0,
            )
        )

    corner_label = str(data.get("corner_label", ""))
    if corner_label:
        c_frame = FramePt(grid_x, grid_y, row_header_w, header_row_h)
        c_ink, _ = best_foreground(recessed_hex, min_contrast=4.5)
        header_nodes.append(
            round_tile(
                f"{node_prefix}.corner_tile",
                c_frame,
                fill_hex=recessed_hex,
                corner_radius_pt=corner_r,
                ooxml_round_adj=_ooxml_round_adj(corner_r, c_frame.w, c_frame.h),
            )
        )
        header_nodes.append(
            textbox(
                f"{node_prefix}.corner_lbl",
                FramePt(c_frame.x + 4.0, c_frame.y + 2.0, c_frame.w - 8.0, c_frame.h - 4.0),
                text=corner_label,
                size_pt=8.5,
                color_hex=c_ink,
                latin_font=profile.fonts.body_latin_primary,
                ea_font=profile.fonts.body_ea_primary,
                bold=True,
                align="CENTER",
                valign="MIDDLE",
                word_wrap=True,
            )
        )

    hdr_ink, _ = best_foreground(recessed_hex, min_contrast=4.5)
    for c, col_lbl in enumerate(col_labels):
        cx = grid_x + row_header_w + gutter + c * (cell_w + gutter)
        tile_f = FramePt(cx, grid_y, cell_w, header_row_h)
        header_nodes.append(
            round_tile(
                f"{node_prefix}.col_hdr_tile_{c}",
                tile_f,
                fill_hex=recessed_hex,
                corner_radius_pt=corner_r,
                ooxml_round_adj=_ooxml_round_adj(corner_r, tile_f.w, tile_f.h),
            )
        )
        header_nodes.append(
            textbox(
                f"{node_prefix}.col_hdr_lbl_{c}",
                FramePt(tile_f.x + 4.0, tile_f.y + 2.0, tile_f.w - 8.0, tile_f.h - 4.0),
                text=col_lbl,
                size_pt=9.5,
                color_hex=hdr_ink,
                latin_font=profile.fonts.body_latin_primary,
                ea_font=profile.fonts.body_ea_primary,
                bold=True,
                align="CENTER",
                valign="MIDDLE",
                word_wrap=True,
            )
        )

    for r, row_lbl in enumerate(row_labels):
        ry = grid_y + header_row_h + gutter + r * (cell_h + gutter)
        rh_frame = FramePt(grid_x, ry, row_header_w, cell_h)
        header_nodes.append(
            round_tile(
                f"{node_prefix}.row_hdr_tile_{r}",
                rh_frame,
                fill_hex=recessed_hex,
                corner_radius_pt=corner_r,
                ooxml_round_adj=_ooxml_round_adj(corner_r, rh_frame.w, rh_frame.h),
            )
        )
        header_nodes.append(
            textbox(
                f"{node_prefix}.row_hdr_lbl_{r}",
                FramePt(rh_frame.x + 6.0, rh_frame.y + 2.0, rh_frame.w - 12.0, rh_frame.h - 4.0),
                text=row_lbl,
                size_pt=9.5,
                color_hex=hdr_ink,
                latin_font=profile.fonts.body_latin_primary,
                ea_font=profile.fonts.body_ea_primary,
                bold=True,
                align="LEFT",
                valign="MIDDLE",
                word_wrap=True,
            )
        )

        row_cells = list(cells[r])
        if len(row_cells) != n_cols:
            raise ValueError(f"A3 rounded-heatmap row {r} has {len(row_cells)} cells, expected {n_cols}")

        for c, cell in enumerate(row_cells):
            cx = grid_x + row_header_w + gutter + c * (cell_w + gutter)
            tile_f = FramePt(cx, ry, cell_w, cell_h)
            tier = cell.get("tier", "baseline")
            if cell.get("fill_hex"):
                fill_hex = normalize_hex(str(cell["fill_hex"]))
            elif tier == "focal":
                fill_hex = focal_hex
            elif tier == "secondary":
                fill_hex = secondary_hex
            elif tier == "total":
                fill_hex = recessed_hex
            elif isinstance(tier, int):
                fill_hex = normalize_hex(ramp[int(_clamp(tier - 1, 0, len(ramp) - 1))])
            else:
                fill_hex = baseline_hex

            ink_hex, _ = best_foreground(fill_hex, min_contrast=4.5)

            cell_nodes.append(
                round_tile(
                    f"{node_prefix}.tile_r{r}_c{c}",
                    tile_f,
                    fill_hex=fill_hex,
                    corner_radius_pt=corner_r,
                    ooxml_round_adj=_ooxml_round_adj(corner_r, tile_f.w, tile_f.h),
                )
            )

            val_text = cell.get("value_text")
            if val_text is None:
                val = cell.get("value", "")
                val_text = _format_number(float(val)) if isinstance(val, (int, float)) else str(val)
            share_text = cell.get("share_text")
            if share_text is None and cell.get("share_pct") is not None:
                sp = float(cell["share_pct"])
                share_text = f"({sp:.0f}%)" if abs(sp - round(sp)) < 0.05 else f"({sp:.1f}%)"

            paras: list[Paragraph] = [
                Paragraph(
                    runs=atlas.tokenize(
                        str(val_text),
                        size_pt=10.5,
                        color_hex=ink_hex,
                        bold=True,
                    ),
                    align="CENTER",
                    leading_mult=1.18,
                )
            ]
            if share_text:
                paras.append(
                    Paragraph(
                        runs=atlas.tokenize(
                            str(share_text),
                            size_pt=9.0,
                            color_hex=ink_hex,
                            bold=False,
                        ),
                        align="CENTER",
                        leading_mult=1.15,
                        space_before_pt=1.5,
                    )
                )

            tb = textbox(
                f"{node_prefix}.tile_lbl_r{r}_c{c}",
                FramePt(tile_f.x + 4.0, tile_f.y + 3.0, tile_f.w - 8.0, tile_f.h - 6.0),
                paragraphs=paras,
                valign="MIDDLE",
                word_wrap=False,
            )
            cell_textboxes.append(tb)

    ann_ctx: AnnotationContext | None = None
    if annotations:
        col_centers = [grid_x + row_header_w + gutter + c * (cell_w + gutter) + cell_w / 2.0 for c in range(n_cols)]
        row_centers = [grid_y + header_row_h + gutter + r * (cell_h + gutter) + cell_h / 2.0 for r in range(n_rows)]
        col_map = {lbl: col_centers[i] for i, lbl in enumerate(col_labels)}
        row_map = {lbl: row_centers[i] for i, lbl in enumerate(row_labels)}
        anchor_map: dict[str, tuple[float, float, float, float, float]] = {}
        for r_i, r_lbl in enumerate(row_labels):
            ry_top = grid_y + header_row_h + gutter + r_i * (cell_h + gutter)
            for c_i, c_lbl in enumerate(col_labels):
                cx_left = grid_x + row_header_w + gutter + c_i * (cell_w + gutter)
                anchor_map[f"{r_lbl}:{c_lbl}"] = (
                    cx_left + cell_w / 2.0,
                    ry_top,
                    ry_top + cell_h,
                    cx_left,
                    cx_left + cell_w,
                )
        ann_ctx = AnnotationContext(
            plot_frame=FramePt(
                grid_x + row_header_w + gutter,
                grid_y + header_row_h + gutter,
                n_cols * cell_w + (n_cols - 1) * gutter,
                n_rows * cell_h + (n_rows - 1) * gutter,
            ),
            profile=profile,
            node_prefix=f"{node_prefix}.ann",
            x_to_pt=lambda v: col_map.get(str(v), col_centers[int(_clamp(float(v), 0, n_cols - 1))]),
            y_to_pt=lambda v: row_map.get(str(v), row_centers[int(_clamp(float(v), 0, n_rows - 1))]),
            atlas=atlas,
            anchor_map=anchor_map,
        )

    nodes: list[SceneNode] = []
    if ann_ctx is not None:
        nodes.extend(render_annotations(annotations, ann_ctx, layer="underlay"))
    if title_nodes:
        nodes.append(group(f"{node_prefix}.axis_titles", frame, title_nodes))
    nodes.append(group(f"{node_prefix}.headers", frame, header_nodes))
    nodes.append(group(f"{node_prefix}.tiles", frame, cell_nodes + cell_textboxes))
    if ann_ctx is not None:
        nodes.extend(render_annotations(annotations, ann_ctx, layer="overlay"))

    return nodes


# ==========================================================================
# A4 · hairline-lollipop (grouped-hairline-lollipop)
# ==========================================================================


@register_solver(
    "hairline-lollipop",
    aliases=("A4", "a4", "grouped-hairline-lollipop", "hairline_lollipop", "grouped_hairline_lollipop"),
    group="A",
    description="High-density hairline lollipop (0.75-1pt stems + focal dots + per-group mean dashes)",
)
def solve_hairline_lollipop(
    data: Mapping[str, Any],
    frame: FramePt,
    profile: StyleProfile,
    *,
    annotations: Sequence[Mapping[str, Any]] | None = None,
    node_prefix: str = "exhibit.a4",
    **kwargs: Any,
) -> list[SceneNode]:
    """Compile A4 hairline-lollipop into canonical SceneNodes."""
    categories = [str(c) for c in (data.get("categories") or [])]
    series_list = list(data.get("series") or [])
    if not categories or not series_list:
        raise ValueError("A4 hairline-lollipop requires non-empty 'categories' and 'series'")

    atlas = _atlas_for(profile)
    n_cat = len(categories)
    n_ser = len(series_list)
    y_unit = str(data.get("y_unit", "%"))
    show_group_mean = bool(data.get("show_group_mean", True))
    emit_native = bool(data.get("emit_native_chart_slot", True))
    show_direct_labels = data.get("show_direct_labels", "means")

    default_colors = _series_palette(profile, n_ser)
    ser_colors = [
        normalize_hex(str(s["color_hex"])) if s.get("color_hex") else default_colors[idx]
        for idx, s in enumerate(series_list)
    ]

    all_vals: list[float] = []
    for s in series_list:
        for v in s.get("values") or []:
            if v is not None:
                all_vals.append(float(v))
    if not all_vals:
        raise ValueError("A4 hairline-lollipop requires numeric series values")

    y_domain = data.get("y_domain")
    if y_domain and len(y_domain) >= 2:
        y_min, y_max = float(y_domain[0]), float(y_domain[1])
    else:
        y_min = min(0.0, min(all_vals))
        y_max = _nice_max(max(all_vals) * 1.08)

    legend_h = 22.0
    left_margin = 42.0
    right_margin = 14.0
    bottom_margin = 46.0
    top_pad = 12.0

    plot_frame = FramePt(
        frame.x + left_margin,
        frame.y + legend_h + top_pad,
        max(120.0, frame.w - left_margin - right_margin),
        max(90.0, frame.h - legend_h - top_pad - bottom_margin),
    )

    def y_to_pt(v: Any) -> float:
        return plot_frame.y2 - ((float(v) - y_min) / (y_max - y_min)) * plot_frame.h

    y_zero = y_to_pt(0.0 if y_min <= 0.0 <= y_max else y_min)

    legend_nodes: list[SceneNode] = []
    leg_cursor = plot_frame.x
    leg_y = frame.y + 3.0
    for idx, s in enumerate(series_list):
        name = str(s.get("name", f"Series {idx + 1}"))
        tw = atlas.measure(name, 8.5, bold=bool(s.get("focal"))) + 8.0
        legend_nodes.append(
            oval(
                f"{node_prefix}.legend_dot_{idx}",
                FramePt(leg_cursor, leg_y + 3.5, 6.0, 6.0),
                fill_hex=ser_colors[idx],
                stroke_hex="#FFFFFF",
                stroke_width_pt=0.4,
            )
        )
        legend_nodes.append(
            textbox(
                f"{node_prefix}.legend_lbl_{idx}",
                FramePt(leg_cursor + 9.0, leg_y, tw, 13.0),
                text=name,
                size_pt=8.5,
                color_hex=profile.primary_ink_hex,
                latin_font=profile.fonts.body_latin_primary,
                ea_font=profile.fonts.body_ea_primary,
                bold=bool(s.get("focal")),
                align="LEFT",
                valign="MIDDLE",
                word_wrap=False,
            )
        )
        leg_cursor += 9.0 + tw + 10.0

    if show_group_mean and leg_cursor + 78.0 <= frame.x2:
        mean_lbl = str(data.get("mean_legend_label", "Group mean"))
        legend_nodes.append(
            _dashed_line(
                f"{node_prefix}.legend_mean_line",
                leg_cursor,
                leg_y + 6.5,
                leg_cursor + 14.0,
                leg_y + 6.5,
                stroke_hex="#1E293B",
                stroke_width_pt=0.9,
                dash="dashed",
            )
        )
        legend_nodes.append(
            textbox(
                f"{node_prefix}.legend_mean_lbl",
                FramePt(leg_cursor + 17.0, leg_y, atlas.measure(mean_lbl, 8.5) + 8.0, 13.0),
                text=mean_lbl,
                size_pt=8.5,
                color_hex="#1E293B",
                latin_font=profile.fonts.body_latin_primary,
                ea_font=profile.fonts.body_ea_primary,
                align="LEFT",
                valign="MIDDLE",
                word_wrap=False,
            )
        )

    axis_nodes: list[SceneNode] = []
    n_ticks = 5
    ygrid_ys: list[float] = []
    for k in range(n_ticks + 1):
        tv = y_min + k * (y_max - y_min) / n_ticks
        py = y_to_pt(tv)
        ygrid_ys.append(py)
        is_zero = abs(tv) < 1e-9
        axis_nodes.append(
            hairline_rule(
                f"{node_prefix}.ygrid_{k}",
                plot_frame.x,
                py,
                plot_frame.x2,
                py,
                "#374151" if is_zero else "#E2E5E9",
                width_pt=0.75 if is_zero else 0.4,
            )
        )
        tick_str = _format_number(tv, suffix=y_unit)
        axis_nodes.append(
            textbox(
                f"{node_prefix}.ytick_{k}",
                FramePt(frame.x, py - 6.0, left_margin - 6.0, 12.0),
                text=tick_str,
                size_pt=8.0,
                color_hex="#475569",
                latin_font=profile.fonts.body_latin_primary,
                ea_font=profile.fonts.body_ea_primary,
                align="RIGHT",
                valign="MIDDLE",
                word_wrap=False,
            )
        )

    group_slot_w = plot_frame.w / n_cat
    stem_pitch = min(11.0, group_slot_w / max(3.4, (n_ser - 1) + 2.4))
    group_centers = [plot_frame.x + (c + 0.5) * group_slot_w for c in range(n_cat)]

    native_nodes: list[SceneNode] = []
    if emit_native:
        native_nodes.append(
            native_chart_slot(
                f"{node_prefix}.native_backing",
                plot_frame,
                "column_clustered",
                categories,
                [
                    ChartSeries(
                        name=str(s.get("name", f"S{idx + 1}")),
                        values=list(s.get("values") or []),
                        color_hex=ser_colors[idx],
                    )
                    for idx, s in enumerate(series_list)
                ],
            )
        )

    stem_nodes: list[SceneNode] = []
    dot_nodes: list[SceneNode] = []
    mean_nodes: list[SceneNode] = []
    direct_label_nodes: list[SceneNode] = []
    cat_label_nodes: list[SceneNode] = []

    explicit_means = data.get("group_means")
    point_coords: dict[tuple[str, str], tuple[float, float]] = {}
    anchor_map: dict[str, tuple[float, float, float, float, float]] = {}
    mark_nodes: dict[str, SceneNode] = {}
    baseline_val = 0.0 if y_min <= 0.0 <= y_max else y_min

    for c, cat_name in enumerate(categories):
        gcx = group_centers[c]
        half_span = ((n_ser - 1) * stem_pitch) / 2.0
        cat_vals: list[float] = []
        cat_xs: list[float] = []
        cat_top_y = y_zero

        for s_idx, s in enumerate(series_list):
            vals = s.get("values") or []
            if c >= len(vals) or vals[c] is None:
                continue
            v = float(vals[c])
            cat_vals.append(v)
            sx = gcx - half_span + s_idx * stem_pitch
            sy = y_to_pt(v)
            cat_xs.append(sx)
            cat_top_y = min(cat_top_y, sy)
            s_name = str(s.get("name", ""))
            point_coords[(s_name, cat_name)] = (sx, sy)

            is_focal = bool(s.get("focal"))
            stem_w = 0.95 if is_focal else 0.80
            dot_d = 6.0 if is_focal else 5.0

            stem_node = hairline_rule(
                f"{node_prefix}.stem_c{c}_s{s_idx}",
                sx,
                y_zero,
                sx,
                sy,
                ser_colors[s_idx],
                width_pt=stem_w,
            )
            if abs(sy - y_zero) >= 1.0 and abs(v - baseline_val) > 1e-6:
                stem_node.data_metric = {
                    "raw_value": v,
                    "baseline_value": baseline_val,
                    "axis": "height",
                    "group": f"{node_prefix}.stems",
                    "label": f"{cat_name}:{s_name}",
                }
            stem_nodes.append(stem_node)
            comp_key = f"{cat_name}:{s_name}"
            anchor_map[comp_key] = (sx, min(sy, y_zero), max(sy, y_zero), sx - dot_d / 2.0, sx + dot_d / 2.0)
            mark_nodes[comp_key] = stem_node
            dot_nodes.append(
                oval(
                    f"{node_prefix}.dot_c{c}_s{s_idx}",
                    FramePt(sx - dot_d / 2.0, sy - dot_d / 2.0, dot_d, dot_d),
                    fill_hex=ser_colors[s_idx],
                    stroke_hex="#FFFFFF",
                    stroke_width_pt=0.6,
                )
            )
        if cat_xs:
            anchor_map[cat_name] = (gcx, cat_top_y, y_zero, min(cat_xs) - 3.0, max(cat_xs) + 3.0)

        if show_group_mean and cat_vals:
            m_val = (
                float(explicit_means[c])
                if isinstance(explicit_means, Sequence) and c < len(explicit_means) and explicit_means[c] is not None
                else sum(cat_vals) / len(cat_vals)
            )
            my = y_to_pt(m_val)
            x_left = (min(cat_xs) if cat_xs else gcx - 10.0) - 4.0
            x_right = (max(cat_xs) if cat_xs else gcx + 10.0) + 4.0
            mean_nodes.append(
                _dashed_line(
                    f"{node_prefix}.mean_dash_{c}",
                    x_left,
                    my,
                    x_right,
                    my,
                    stroke_hex="#1E293B",
                    stroke_width_pt=0.85,
                    dash="dashed",
                )
            )
            if show_direct_labels in ("means", True):
                top_dot_y = min(y_to_pt(v) for v in cat_vals)
                lbl_w = min(group_slot_w - 4.0, 38.0)
                lbl_h = 11.5
                lbl_y = max(plot_frame.y - lbl_h - 1.5, top_dot_y - 16.0)
                # Keep mean callout clear of horizontal ygrid hairlines
                for _ in range(4):
                    hit = next((gy for gy in ygrid_ys if (lbl_y - 1.2) <= gy <= (lbl_y + lbl_h + 1.2)), None)
                    if hit is None:
                        break
                    lbl_y = hit - lbl_h - 1.8
                direct_label_nodes.append(
                    textbox(
                        f"{node_prefix}.mean_lbl_{c}",
                        FramePt(gcx - lbl_w / 2.0, lbl_y, lbl_w, lbl_h),
                        text=_format_number(m_val, suffix=y_unit),
                        size_pt=7.5,
                        color_hex="#1E293B",
                        latin_font=profile.fonts.body_latin_primary,
                        ea_font=profile.fonts.body_ea_primary,
                        bold=True,
                        align="CENTER",
                        valign="BOTTOM",
                        word_wrap=False,
                    )
                )

        cat_box_w = max(24.0, group_slot_w - 4.0)
        wrapped = "\n".join(wrap_kinsoku(cat_name, atlas=atlas, max_width_pt=cat_box_w - 2.0, size_pt=8.0)[:3])
        cat_label_nodes.append(
            textbox(
                f"{node_prefix}.cat_lbl_{c}",
                FramePt(gcx - cat_box_w / 2.0, plot_frame.y2 + 6.0, cat_box_w, bottom_margin - 8.0),
                text=wrapped,
                size_pt=8.0,
                color_hex=profile.primary_ink_hex,
                latin_font=profile.fonts.body_latin_primary,
                ea_font=profile.fonts.body_ea_primary,
                align="CENTER",
                leading_mult=1.22,
                valign="TOP",
                word_wrap=True,
            )
        )

    bench = data.get("benchmark_line")
    bench_nodes: list[SceneNode] = []
    if isinstance(bench, Mapping) and "value" in bench:
        bv = float(bench["value"])
        by = y_to_pt(bv)
        b_color = normalize_hex(str(bench.get("color_hex") or profile.focal_accent_hex))
        bench_nodes.append(
            _dashed_line(
                f"{node_prefix}.benchmark_rule",
                plot_frame.x,
                by,
                plot_frame.x2,
                by,
                stroke_hex=b_color,
                stroke_width_pt=0.9,
                dash="dashed",
            )
        )
        b_lbl = str(bench.get("label") or f"Benchmark {_format_number(bv, suffix=y_unit)}")
        bw = atlas.measure(b_lbl, 8.0, bold=True) + 8.0
        bench_nodes.append(
            textbox(
                f"{node_prefix}.benchmark_lbl",
                FramePt(plot_frame.x2 - bw, max(plot_frame.y, by - 13.5), bw, 12.0),
                text=b_lbl,
                size_pt=8.0,
                color_hex=b_color,
                latin_font=profile.fonts.body_latin_primary,
                ea_font=profile.fonts.body_ea_primary,
                bold=True,
                align="RIGHT",
                valign="BOTTOM",
                word_wrap=False,
            )
        )

    ann_ctx: AnnotationContext | None = None
    if annotations:
        cat_map = {cat: group_centers[i] for i, cat in enumerate(categories)}
        ann_ctx = AnnotationContext(
            plot_frame=plot_frame,
            profile=profile,
            node_prefix=f"{node_prefix}.ann",
            x_to_pt=lambda v: cat_map.get(str(v), group_centers[int(_clamp(float(v), 0, n_cat - 1))]),
            y_to_pt=y_to_pt,
            point_lookup=lambda s, cat: point_coords.get((str(s or ""), str(cat))),
            atlas=atlas,
            anchor_map=anchor_map,
            mark_nodes=mark_nodes,
        )

    nodes: list[SceneNode] = []
    if ann_ctx is not None:
        nodes.extend(render_annotations(annotations, ann_ctx, layer="underlay"))
    if native_nodes:
        nodes.append(group(f"{node_prefix}.native", plot_frame, native_nodes))
    nodes.extend(
        [
            group(f"{node_prefix}.legend", FramePt(frame.x, frame.y, frame.w, legend_h), legend_nodes),
            group(f"{node_prefix}.axes", frame, axis_nodes + cat_label_nodes),
            group(f"{node_prefix}.stems", plot_frame, stem_nodes),
            group(f"{node_prefix}.dots", plot_frame, dot_nodes),
        ]
    )
    if mean_nodes or direct_label_nodes:
        nodes.append(group(f"{node_prefix}.means", plot_frame, mean_nodes + direct_label_nodes))
    if bench_nodes:
        nodes.append(group(f"{node_prefix}.benchmark", plot_frame, bench_nodes))
    if ann_ctx is not None:
        nodes.extend(render_annotations(annotations, ann_ctx, layer="overlay"))

    return nodes


# ==========================================================================
# A5 · stacked-alluvial (stacked-alluvial-flow)
# ==========================================================================


@register_solver(
    "stacked-alluvial",
    aliases=("A5", "a5", "stacked-alluvial-flow", "stacked_alluvial", "stacked_alluvial_flow"),
    group="A",
    description="Multi-period stacked columns linked by 32%-opacity cubic-Bezier alluvial ribbons + Y/X synced strips",
)
def solve_stacked_alluvial(
    data: Mapping[str, Any],
    frame: FramePt,
    profile: StyleProfile,
    *,
    annotations: Sequence[Mapping[str, Any]] | None = None,
    node_prefix: str = "exhibit.a5",
    **kwargs: Any,
) -> list[SceneNode]:
    """Compile A5 stacked-alluvial flow into canonical SceneNodes."""
    periods = [str(p) for p in (data.get("periods") or [])]
    segments = list(data.get("segments") or [])
    if len(periods) < 2 or not segments:
        raise ValueError("A5 stacked-alluvial requires >= 2 'periods' and >= 1 'segments'")

    atlas = _atlas_for(profile)
    n_per = len(periods)
    n_seg = len(segments)
    mode = str(data.get("mode", "100%")).lower()
    ribbon_opacity = float(data.get("ribbon_opacity", 0.32))
    right_col = data.get("right_column")
    bottom_strip = data.get("bottom_strip")

    palette = _series_palette(profile, n_seg)
    seg_colors = [
        normalize_hex(str(seg["color_hex"])) if seg.get("color_hex") else palette[idx]
        for idx, seg in enumerate(segments)
    ]

    raw_matrix: list[list[float]] = [
        [max(0.0, float((seg.get("values") or [0.0] * n_per)[t])) for seg in segments]
        for t in range(n_per)
    ]
    col_totals = [sum(col) for col in raw_matrix]
    max_total = max(col_totals) if col_totals and max(col_totals) > 0 else 1.0

    header_h = 26.0
    has_bridge_ann = any(
        str(a.get("type", "")).lower().replace("-", "_")
        in ("connector_bridge", "bridge", "cagr_bridge", "sloped_cagr_arrow", "sloped_cagr", "cagr_arrow")
        for a in (annotations or [])
    )
    bridge_headroom_h = 30.0 if has_bridge_ann else 0.0
    bottom_h = 40.0 if isinstance(bottom_strip, Mapping) else 10.0
    right_w = 165.0 if (isinstance(right_col, Mapping) or bool(data.get("show_right_labels", True))) else 0.0
    right_gap = 14.0 if right_w > 0 else 0.0

    chart_w = max(140.0, frame.w - right_w - right_gap)
    chart_h = max(100.0, frame.h - header_h - bridge_headroom_h - bottom_h)
    chart_x = frame.x
    chart_y = frame.y + header_h + bridge_headroom_h

    col_w = _clamp(chart_w * (0.19 if n_per == 2 else 0.14), 56.0, 84.0)
    flow_gap = (chart_w - n_per * col_w) / max(1, n_per - 1)
    col_xs = [chart_x + t * (col_w + flow_gap) for t in range(n_per)]

    seg_bounds: list[list[tuple[float, float, float, float]]] = []
    for t in range(n_per):
        tot = col_totals[t] if col_totals[t] > 0 else 1.0
        col_draw_h = chart_h if mode in ("100%", "normalized", "share") else chart_h * (tot / max_total)
        y_cursor = chart_y + (chart_h - col_draw_h)
        col_list: list[tuple[float, float, float, float]] = []
        for i in range(n_seg):
            v = raw_matrix[t][i]
            share = v / tot
            h_seg = col_draw_h * share
            col_list.append((y_cursor, y_cursor + h_seg, share * 100.0, v))
            y_cursor += h_seg
        seg_bounds.append(col_list)

    ribbon_nodes: list[SceneNode] = []
    column_nodes: list[SceneNode] = []
    header_nodes: list[SceneNode] = []
    right_nodes: list[SceneNode] = []
    bottom_nodes: list[SceneNode] = []

    for t in range(n_per - 1):
        x_r = col_xs[t] + col_w
        x_l = col_xs[t + 1]
        g = max(4.0, x_l - x_r)
        for i in range(n_seg):
            yt0, yb0, _, _ = seg_bounds[t][i]
            yt1, yb1, _, _ = seg_bounds[t + 1][i]
            min_y = min(yt0, yb0, yt1, yb1)
            max_y = max(yt0, yb0, yt1, yb1)
            r_frame = FramePt(x_r, min_y, g, max(1.0, max_y - min_y))
            cmds = [
                PathCommand("M", [0.0, yt0 - min_y]),
                PathCommand(
                    "C",
                    [
                        0.42 * g,
                        yt0 - min_y,
                        0.58 * g,
                        yt1 - min_y,
                        g,
                        yt1 - min_y,
                    ],
                ),
                PathCommand("L", [g, yb1 - min_y]),
                PathCommand(
                    "C",
                    [
                        0.58 * g,
                        yb1 - min_y,
                        0.42 * g,
                        yb0 - min_y,
                        0.0,
                        yb0 - min_y,
                    ],
                ),
                PathCommand("Z", []),
            ]
            ribbon_nodes.append(
                bezier_path(
                    f"{node_prefix}.ribbon_p{t}_s{i}",
                    r_frame,
                    cmds,
                    stroke_hex=None,
                    stroke_width_pt=0.0,
                    fill_hex=seg_colors[i],
                    fill_opacity=ribbon_opacity,
                )
            )

    period_totals_labels = list(data.get("period_totals") or [])
    anchor_map: dict[str, tuple[float, float, float, float, float]] = {}
    mark_nodes: dict[str, SceneNode] = {}
    is_abs_mode = mode not in ("100%", "normalized", "share")

    for t, period in enumerate(periods):
        hdr_text = period
        if t < len(period_totals_labels) and period_totals_labels[t]:
            hdr_text = f"{period}  ({period_totals_labels[t]})"
        header_nodes.append(
            textbox(
                f"{node_prefix}.period_hdr_{t}",
                FramePt(col_xs[t] - 10.0, frame.y + 2.0, col_w + 20.0, header_h - 4.0),
                text=hdr_text,
                size_pt=10.5,
                color_hex=profile.primary_ink_hex,
                latin_font=profile.fonts.headline_latin_primary,
                ea_font=profile.fonts.headline_ea_primary,
                bold=True,
                align="CENTER",
                valign="MIDDLE",
                word_wrap=False,
            )
        )
        col_top_y = seg_bounds[t][0][0]
        col_bot_y = seg_bounds[t][-1][1]
        anchor_map[period] = (
            col_xs[t] + col_w / 2.0,
            col_top_y,
            col_bot_y,
            col_xs[t],
            col_xs[t] + col_w,
        )

        for i in range(n_seg):
            yt, yb, share_pct, raw_v = seg_bounds[t][i]
            h_seg = max(0.5, yb - yt)
            seg_frame = FramePt(col_xs[t], yt, col_w, h_seg)
            seg_name = str(segments[i].get("name", f"Segment {i + 1}"))
            dm = None
            if (yb - yt) >= 1.0 and raw_v > 0.0:
                dm = {
                    "raw_value": raw_v if is_abs_mode else share_pct,
                    "baseline_value": 0.0,
                    "axis": "height",
                    "group": f"{node_prefix}.segments" if is_abs_mode else f"{node_prefix}.col_{t}",
                    "label": f"{period}:{seg_name}",
                }
            seg_rect = rect(
                f"{node_prefix}.seg_p{t}_s{i}",
                seg_frame,
                fill_hex=seg_colors[i],
                stroke_hex="#FFFFFF",
                stroke_width_pt=0.75,
                data_metric=dm,
            )
            column_nodes.append(seg_rect)
            comp_key = f"{period}:{seg_name}"
            anchor_map[comp_key] = (
                col_xs[t] + col_w / 2.0,
                yt,
                yb,
                col_xs[t],
                col_xs[t] + col_w,
            )
            mark_nodes[comp_key] = seg_rect
            if i == 0:
                mark_nodes[period] = seg_rect
            if h_seg >= 14.5:
                ink_hex, _ = best_foreground(seg_colors[i], min_contrast=4.5)
                pct_str = f"{share_pct:.0f}%" if abs(share_pct - round(share_pct)) < 0.05 else f"{share_pct:.1f}%"
                column_nodes.append(
                    textbox(
                        f"{node_prefix}.seg_lbl_p{t}_s{i}",
                        FramePt(col_xs[t] + 3.0, yt + 1.0, col_w - 6.0, h_seg - 2.0),
                        text=pct_str,
                        size_pt=8.5,
                        color_hex=ink_hex,
                        latin_font=profile.fonts.body_latin_primary,
                        ea_font=profile.fonts.body_ea_primary,
                        bold=True,
                        align="CENTER",
                        valign="MIDDLE",
                        word_wrap=False,
                    )
                )

    if right_w > 0:
        rx = chart_x + chart_w + right_gap
        rc_header = str(right_col.get("header", "")) if isinstance(right_col, Mapping) else ""
        if rc_header:
            right_nodes.append(
                textbox(
                    f"{node_prefix}.right_hdr",
                    FramePt(rx, frame.y + 2.0, right_w, header_h - 4.0),
                    text=rc_header,
                    size_pt=9.0,
                    color_hex=profile.primary_ink_hex,
                    latin_font=profile.fonts.headline_latin_primary,
                    ea_font=profile.fonts.headline_ea_primary,
                    bold=True,
                    align="RIGHT",
                    valign="MIDDLE",
                    word_wrap=False,
                )
            )

        last_bounds = seg_bounds[-1]
        raw_mids = [(yt + yb) / 2.0 for yt, yb, _, _ in last_bounds]
        row_h = 15.0
        packed_mids = _resolve_1d_vertical_slots(
            raw_mids,
            [row_h] * n_seg,
            chart_y,
            chart_y + chart_h,
            min_gap=2.5,
        )
        rc_vals = list(right_col.get("values") or []) if isinstance(right_col, Mapping) else []
        name_w = right_w * 0.58 if rc_vals else right_w - 14.0
        val_w = right_w - name_w - 14.0

        for i, seg in enumerate(segments):
            mid_y = packed_mids[i]
            raw_y = raw_mids[i]
            right_nodes.append(
                _dashed_line(
                    f"{node_prefix}.right_tick_{i}",
                    col_xs[-1] + col_w + 2.0,
                    raw_y,
                    rx - 3.0,
                    mid_y,
                    stroke_hex="#94A3B8",
                    stroke_width_pt=0.5,
                    dash="dotted",
                )
            )
            right_nodes.append(
                rect(
                    f"{node_prefix}.right_swatch_{i}",
                    FramePt(rx, mid_y - 4.0, 8.0, 8.0),
                    fill_hex=seg_colors[i],
                )
            )
            right_nodes.append(
                textbox(
                    f"{node_prefix}.right_name_{i}",
                    FramePt(rx + 11.0, mid_y - row_h / 2.0, name_w, row_h),
                    text=str(seg.get("name", f"Segment {i + 1}")),
                    size_pt=8.5,
                    color_hex=profile.primary_ink_hex,
                    latin_font=profile.fonts.body_latin_primary,
                    ea_font=profile.fonts.body_ea_primary,
                    bold=bool(seg.get("focal")),
                    align="LEFT",
                    valign="MIDDLE",
                    word_wrap=False,
                )
            )
            if i < len(rc_vals) and rc_vals[i] is not None:
                right_nodes.append(
                    textbox(
                        f"{node_prefix}.right_val_{i}",
                        FramePt(rx + 11.0 + name_w + 2.0, mid_y - row_h / 2.0, max(24.0, val_w), row_h),
                        text=str(rc_vals[i]),
                        size_pt=9.0,
                        color_hex=profile.focal_accent_hex if seg.get("focal") else profile.primary_ink_hex,
                        latin_font=profile.fonts.body_latin_primary,
                        ea_font=profile.fonts.body_ea_primary,
                        bold=True,
                        align="RIGHT",
                        valign="MIDDLE",
                        word_wrap=False,
                    )
                )

    if isinstance(bottom_strip, Mapping):
        strip_y = chart_y + chart_h + 8.0
        strip_h = bottom_h - 10.0
        bottom_nodes.append(
            hairline_rule(
                f"{node_prefix}.bottom_rule",
                frame.x,
                strip_y - 2.0,
                frame.x2,
                strip_y - 2.0,
                "#CBD5E1",
                width_pt=0.6,
            )
        )
        b_label = str(bottom_strip.get("label", ""))
        b_vals = list(bottom_strip.get("values") or [])
        if b_label:
            lbl_x = (chart_x + chart_w + right_gap) if right_w > 0 else frame.x
            lbl_w = right_w if right_w > 0 else 80.0
            bottom_nodes.append(
                textbox(
                    f"{node_prefix}.bottom_strip_lbl",
                    FramePt(lbl_x, strip_y + 2.0, lbl_w, strip_h - 2.0),
                    text=b_label,
                    size_pt=8.5,
                    color_hex="#475569",
                    latin_font=profile.fonts.body_latin_primary,
                    ea_font=profile.fonts.body_ea_primary,
                    bold=True,
                    align="LEFT",
                    valign="MIDDLE",
                    word_wrap=True,
                )
            )
        for t in range(n_per):
            if t < len(b_vals):
                pill_w = col_w + 16.0
                pill_frame = FramePt(col_xs[t] + col_w / 2.0 - pill_w / 2.0, strip_y + 3.0, pill_w, strip_h - 6.0)
                bottom_nodes.append(
                    round_tile(
                        f"{node_prefix}.bottom_pill_{t}",
                        pill_frame,
                        fill_hex=profile.recessed_surface_hex,
                        corner_radius_pt=3.0,
                        ooxml_round_adj=_ooxml_round_adj(3.0, pill_frame.w, pill_frame.h),
                    )
                )
                bottom_nodes.append(
                    textbox(
                        f"{node_prefix}.bottom_val_{t}",
                        pill_frame,
                        text=str(b_vals[t]),
                        size_pt=9.5,
                        color_hex=profile.primary_ink_hex,
                        latin_font=profile.fonts.body_latin_primary,
                        ea_font=profile.fonts.body_ea_primary,
                        bold=True,
                        align="CENTER",
                        valign="MIDDLE",
                        word_wrap=False,
                    )
                )

    ann_ctx: AnnotationContext | None = None
    if annotations:
        p_map = {p: col_xs[t] + col_w / 2.0 for t, p in enumerate(periods)}
        ann_ctx = AnnotationContext(
            plot_frame=FramePt(chart_x, chart_y, chart_w, chart_h),
            profile=profile,
            node_prefix=f"{node_prefix}.ann",
            x_to_pt=lambda v: p_map.get(str(v), col_xs[int(_clamp(float(v), 0, n_per - 1))] + col_w / 2.0),
            y_to_pt=lambda v: chart_y + chart_h * (1.0 - _clamp(float(v) / 100.0 if float(v) > 1.0 else float(v), 0.0, 1.0)),
            atlas=atlas,
            anchor_map=anchor_map,
            mark_nodes=mark_nodes,
        )

    nodes: list[SceneNode] = []
    if ann_ctx is not None:
        nodes.extend(render_annotations(annotations, ann_ctx, layer="underlay"))
    nodes.extend(
        [
            group(f"{node_prefix}.headers", frame, header_nodes),
            group(f"{node_prefix}.ribbons", FramePt(chart_x, chart_y, chart_w, chart_h), ribbon_nodes),
            group(f"{node_prefix}.columns", FramePt(chart_x, chart_y, chart_w, chart_h), column_nodes),
        ]
    )
    if right_nodes:
        nodes.append(group(f"{node_prefix}.y_synced_right", frame, right_nodes))
    if bottom_nodes:
        nodes.append(group(f"{node_prefix}.x_synced_bottom", frame, bottom_nodes))
    if ann_ctx is not None:
        nodes.extend(render_annotations(annotations, ann_ctx, layer="overlay"))

    return nodes


# ==========================================================================
# A6 · nested-area (nested-area-multiplier)
# ==========================================================================


@register_solver(
    "nested-area",
    aliases=("A6", "a6", "nested-area-multiplier", "nested_area", "nested_area_multiplier"),
    group="A",
    description="Exact sqrt(V) area-proportional nested squares/circles with 45-degree multiplier arrows",
)
def solve_nested_area(
    data: Mapping[str, Any],
    frame: FramePt,
    profile: StyleProfile,
    *,
    annotations: Sequence[Mapping[str, Any]] | None = None,
    node_prefix: str = "exhibit.a6",
    **kwargs: Any,
) -> list[SceneNode]:
    """Compile A6 nested-area multiplier facets into canonical SceneNodes."""
    facets = list(data.get("facets") or [])
    if not facets:
        raise ValueError("A6 nested-area requires a non-empty 'facets' list")

    atlas = _atlas_for(profile)
    shape = str(data.get("shape", "square")).lower()
    if shape not in ("square", "circle"):
        raise ValueError(f"A6 nested-area shape must be 'square' or 'circle', got {shape!r}")

    unit_prefix = str(data.get("unit_prefix", ""))
    unit_suffix = str(data.get("unit_suffix", ""))
    default_sublabel = str(data.get("multiplier_sublabel", "差距比"))
    min_side_pt = float(data.get("min_side_pt", 10.0))

    outer_fill = normalize_hex(str(data.get("outer_fill_hex") or profile.sequential_ramp[0]))
    outer_stroke = normalize_hex(str(data.get("outer_stroke_hex") or profile.sequential_ramp[2]))
    inner_fill = normalize_hex(str(data.get("inner_fill_hex") or profile.focal_accent_hex))

    legend_cfg = data.get("legend")
    legend_h = 20.0 if isinstance(legend_cfg, Mapping) else 0.0
    legend_nodes: list[SceneNode] = []
    if isinstance(legend_cfg, Mapping):
        l_large = str(legend_cfg.get("large_label", "Large cohort"))
        l_small = str(legend_cfg.get("small_label", "Small cohort"))
        lx = frame.x + 4.0
        ly = frame.y + 2.0
        for tag, fill, stroke, lbl in (
            ("large", outer_fill, outer_stroke, l_large),
            ("small", inner_fill, None, l_small),
        ):
            legend_nodes.append(
                oval(
                    f"{node_prefix}.legend_{tag}_swatch",
                    FramePt(lx, ly + 3.0, 9.0, 9.0),
                    fill_hex=fill,
                    stroke_hex=stroke,
                    stroke_width_pt=0.6 if stroke else 0.0,
                )
                if shape == "circle"
                else rect(
                    f"{node_prefix}.legend_{tag}_swatch",
                    FramePt(lx, ly + 3.0, 9.0, 9.0),
                    fill_hex=fill,
                    stroke_hex=stroke,
                    stroke_width_pt=0.6 if stroke else 0.0,
                )
            )
            tw = atlas.measure(lbl, 8.5) + 10.0
            legend_nodes.append(
                textbox(
                    f"{node_prefix}.legend_{tag}_lbl",
                    FramePt(lx + 12.0, ly, tw, 14.0),
                    text=lbl,
                    size_pt=8.5,
                    color_hex=profile.primary_ink_hex,
                    latin_font=profile.fonts.body_latin_primary,
                    ea_font=profile.fonts.body_ea_primary,
                    align="LEFT",
                    valign="MIDDLE",
                    word_wrap=False,
                )
            )
            lx += 12.0 + tw + 16.0

    k_count = len(facets)
    single_pair_auto_panel = (
        k_count == 1
        and frame.w >= 520.0
        and bool(data.get("auto_driver_panel", True))
    )

    layout_spec = str(data.get("layout", "auto")).lower()
    if layout_spec == "2x2" or (layout_spec == "auto" and k_count == 4):
        n_rows, n_cols = 2, 2
    elif layout_spec == "1xk" or (layout_spec == "auto" and k_count <= 3):
        n_rows, n_cols = 1, k_count
    else:
        n_cols = min(3, k_count)
        n_rows = math.ceil(k_count / n_cols)

    v_max = max(float(f["large_value"]) for f in facets)
    if v_max <= 0:
        raise ValueError("A6 nested-area requires positive 'large_value'")

    grid_w = frame.w * 0.54 if single_pair_auto_panel else frame.w
    grid_y = frame.y + legend_h + (6.0 if legend_h > 0 else 0.0)
    footnote_h = 14.0
    grid_h = max(100.0, frame.h - legend_h - (6.0 if legend_h > 0 else 0.0) - footnote_h)
    gap_x = 18.0
    gap_y = 14.0
    cell_w = (grid_w - gap_x * max(0, n_cols - 1)) / n_cols
    cell_h = (grid_h - gap_y * max(0, n_rows - 1)) / n_rows

    title_h = 18.0
    top_val_h = 15.0
    bot_val_h = 16.0
    width_frac = 0.68 if single_pair_auto_panel else 0.62
    l_box = min(cell_w * width_frac, cell_h - title_h - top_val_h - bot_val_h - 10.0)
    l_box = max(36.0, l_box)

    facet_groups: list[SceneNode] = []
    anchor_map: dict[str, tuple[float, float, float, float, float]] = {}
    mark_nodes: dict[str, SceneNode] = {}
    any_clamped = False

    for idx, facet in enumerate(facets):
        r_idx = idx // n_cols
        c_idx = idx % n_cols
        cx0 = frame.x + c_idx * (cell_w + gap_x)
        cy0 = grid_y + r_idx * (cell_h + gap_y)
        cell_frame = FramePt(cx0, cy0, cell_w, cell_h)

        v_large = float(facet["large_value"])
        v_small = float(facet["small_value"])
        if v_large <= 0 or v_small <= 0:
            raise ValueError(f"A6 nested-area facet {idx} requires positive large_value and small_value")

        ratio = v_large / v_small
        l_out = l_box * math.sqrt(v_large / v_max)
        l_in_exact = l_out * math.sqrt(v_small / v_large)
        clamped = l_in_exact < min_side_pt
        if clamped:
            l_in = min_side_pt
            any_clamped = True
        else:
            l_in = l_in_exact

        x_shape = cx0 + 14.0
        y_bot = cy0 + cell_h - bot_val_h - 4.0
        y_outer_top = y_bot - l_out

        # Flush bottom-left anchor: (x0, y0 + S_outer - S_inner)
        outer_frame = FramePt(x_shape, y_outer_top, l_out, l_out)
        inner_frame = FramePt(x_shape, y_outer_top + l_out - l_in, l_in, l_in)

        is_focal = bool(facet.get("focal"))
        f_inner = normalize_hex(str(facet.get("inner_fill_hex") or inner_fill))
        f_outer = normalize_hex(str(facet.get("outer_fill_hex") or outer_fill))
        title_str = str(facet.get("title", f"Scenario {idx + 1}"))

        outer_dm: dict[str, Any] = {
            "raw_value": v_large,
            "baseline_value": 0.0,
            "axis": "area",
            "group": f"{node_prefix}.areas",
            "label": f"{title_str}:outer",
        }
        inner_dm: dict[str, Any] = {
            "raw_value": v_small,
            "baseline_value": 0.0,
            "axis": "area",
            "group": f"{node_prefix}.areas",
            "label": f"{title_str}:inner",
        }
        if clamped:
            inner_dm["axis_break"] = True
            inner_dm["exempt_reason"] = "axis_break:min_side_clamp"

        children: list[SceneNode] = []

        children.append(
            textbox(
                f"{node_prefix}.f{idx}.title",
                FramePt(cx0 + 4.0, cy0, cell_w - 8.0, title_h),
                text=title_str,
                size_pt=10.0 if single_pair_auto_panel else 9.5,
                color_hex=profile.primary_ink_hex,
                latin_font=profile.fonts.headline_latin_primary,
                ea_font=profile.fonts.headline_ea_primary,
                bold=True,
                align="LEFT",
                valign="MIDDLE",
                word_wrap=False,
            )
        )
        if single_pair_auto_panel:
            children.append(
                hairline_rule(
                    f"{node_prefix}.f{idx}.title_rule",
                    cx0 + 4.0,
                    cy0 + title_h + 1.0,
                    cx0 + cell_w - 4.0,
                    cy0 + title_h + 1.0,
                    profile.primary_ink_hex,
                    width_pt=0.75,
                )
            )

        if shape == "circle":
            outer_node = oval(
                f"{node_prefix}.f{idx}.outer",
                outer_frame,
                fill_hex=f_outer,
                stroke_hex=outer_stroke,
                stroke_width_pt=0.75,
                data_metric=outer_dm,
            )
            inner_node = oval(
                f"{node_prefix}.f{idx}.inner",
                inner_frame,
                fill_hex=f_inner,
                stroke_hex="#FFFFFF",
                stroke_width_pt=0.6,
                data_metric=inner_dm,
            )
        else:
            outer_node = rect(
                f"{node_prefix}.f{idx}.outer",
                outer_frame,
                fill_hex=f_outer,
                stroke_hex=outer_stroke,
                stroke_width_pt=0.75,
                data_metric=outer_dm,
            )
            inner_node = rect(
                f"{node_prefix}.f{idx}.inner",
                inner_frame,
                fill_hex=f_inner,
                stroke_hex="#FFFFFF",
                stroke_width_pt=0.5,
                data_metric=inner_dm,
            )
        children.extend([outer_node, inner_node])
        anchor_map[title_str] = (
            outer_frame.cx,
            outer_frame.y,
            outer_frame.y2,
            outer_frame.x,
            outer_frame.x2,
        )
        anchor_map[f"facet_{idx}"] = anchor_map[title_str]
        mark_nodes[title_str] = outer_node
        mark_nodes[f"facet_{idx}"] = outer_node

        large_str = str(
            facet.get("large_formatted")
            or _format_number(v_large, prefix=unit_prefix, suffix=unit_suffix)
        )
        large_lbl_w = max(l_out, atlas.measure(large_str, 9.5, bold=True) + 8.0)
        children.append(
            textbox(
                f"{node_prefix}.f{idx}.large_val",
                FramePt(x_shape, max(cy0 + title_h + 2.5, y_outer_top - top_val_h - 1.0), min(cell_w - 18.0, large_lbl_w), top_val_h),
                text=large_str,
                size_pt=9.5,
                color_hex=profile.primary_ink_hex,
                latin_font=profile.fonts.body_latin_primary,
                ea_font=profile.fonts.body_ea_primary,
                bold=True,
                align="LEFT",
                valign="BOTTOM",
                word_wrap=False,
            )
        )

        small_str = str(
            facet.get("small_formatted")
            or _format_number(v_small, prefix=unit_prefix, suffix=unit_suffix)
        )
        if clamped:
            small_str = f"{small_str} [not to scale]"
        small_lbl_w = max(64.0, atlas.measure(small_str, 8.5, bold=True) + 8.0)
        children.append(
            textbox(
                f"{node_prefix}.f{idx}.small_val",
                FramePt(x_shape, y_bot + 3.0, min(cell_w - 18.0, small_lbl_w), bot_val_h - 2.0),
                text=small_str,
                size_pt=8.5,
                color_hex=f_inner,
                latin_font=profile.fonts.body_latin_primary,
                ea_font=profile.fonts.body_ea_primary,
                bold=True,
                align="LEFT",
                valign="TOP",
                word_wrap=False,
            )
        )

        # Hero Numeral unit-suffix split: 28pt bold digits + 16pt × suffix
        mult_digits = f"{ratio:.0f}" if ratio >= 10.0 else f"{ratio:.1f}"
        mult_suffix = "×"
        sublbl = str(facet.get("multiplier_sublabel", default_sublabel))
        use_full_hero = single_pair_auto_panel or l_box >= 150.0
        hero_digit_pt = 28.0 if use_full_hero else 18.0
        hero_suffix_pt = 16.0 if use_full_hero else 9.5
        sub_pt = 8.5
        hero_text_w = (
            atlas.measure(mult_digits, hero_digit_pt, bold=True)
            + atlas.measure(mult_suffix, hero_suffix_pt, bold=False)
            + 12.0
        )
        callout_w = max(64.0, hero_text_w, atlas.measure(sublbl, sub_pt) + 10.0)
        callout_h = 46.0 if use_full_hero else 34.0

        # 45-degree diagonal arrow from inner top-right corner toward outer top-right corner
        diag_x0 = x_shape + l_in
        diag_y0 = y_outer_top + l_out - l_in
        diag_x1 = x_shape + l_out
        diag_y1 = y_outer_top
        diag_span = max(0.0, l_out - l_in)

        # The multiplier callout always sits to the right of the outer square.
        # An inside placement collides with the outer square / diagonal-arrow
        # text marks and fails Gate 2's zero-overlap contract.
        if diag_span >= 8.0:
            ax0, ay0 = diag_x0 + 1.5, diag_y0 - 1.5
            ax1, ay1 = diag_x1 - 2.0, diag_y1 + 2.0
            dx_a = max(1.0, ax1 - ax0)
            dy_a = max(1.0, ay0 - ay1)
            side_a = min(dx_a, dy_a)
            children.append(
                bezier_path(
                    f"{node_prefix}.f{idx}.diag_arrow",
                    FramePt(ax0, ay0 - side_a, side_a, side_a),
                    [
                        PathCommand("M", [0.0, side_a]),
                        PathCommand("L", [side_a, 0.0]),
                    ],
                    stroke_hex=profile.primary_ink_hex,
                    stroke_width_pt=0.9,
                    arrow_end="triangle",
                )
            )
        min_call_x = x_shape + l_out + 12.0
        call_x = min(cx0 + cell_w - callout_w - 2.0, min_call_x)
        min_call_y = cy0 + title_h + top_val_h + 2.0
        if call_x < x_shape + large_lbl_w + 2.0 and (y_bot - callout_h) >= y_outer_top + 1.0:
            min_call_y = max(min_call_y, y_outer_top + 1.0)
        call_y = _clamp(y_outer_top + l_out / 2.0 - callout_h / 2.0, min_call_y, y_bot - callout_h)
        ink_mult = profile.focal_accent_hex if is_focal else profile.primary_ink_hex

        hero_runs = atlas.tokenize(mult_digits, size_pt=hero_digit_pt, color_hex=ink_mult, bold=True)
        hero_runs.extend(atlas.tokenize(mult_suffix, size_pt=hero_suffix_pt, color_hex=ink_mult, bold=False))
        mult_paras = [
            Paragraph(
                runs=hero_runs,
                align="CENTER",
                leading_mult=1.05,
            ),
            Paragraph(
                runs=atlas.tokenize(sublbl, size_pt=sub_pt, color_hex=ink_mult, bold=False),
                align="CENTER",
                leading_mult=1.12,
                space_before_pt=1.5,
            ),
        ]
        children.append(
            textbox(
                f"{node_prefix}.f{idx}.multiplier",
                FramePt(call_x, call_y, callout_w, callout_h),
                paragraphs=mult_paras,
                valign="MIDDLE",
                word_wrap=False,
            )
        )

        facet_groups.append(group(f"{node_prefix}.facet_{idx}", cell_frame, children))

    # Single-pair full-exhibit auto-paired right driver decomposition panel (48%-62% occupancy)
    driver_panel_nodes: list[SceneNode] = []
    if single_pair_auto_panel:
        facet0 = facets[0]
        v_large0 = float(facet0["large_value"])
        v_small0 = float(facet0["small_value"])
        ratio0 = v_large0 / v_small0
        panel_gap = 24.0
        px = frame.x + grid_w + panel_gap
        pw = max(160.0, frame.x2 - px)
        py = grid_y
        ph = grid_h
        panel_title = str(
            data.get("drivers_title")
            or facet0.get("drivers_title")
            or "Driver Decomposition & Scale Context"
        )
        driver_panel_nodes.append(
            textbox(
                f"{node_prefix}.drivers.title",
                FramePt(px, py, pw, title_h),
                text=panel_title,
                size_pt=10.0,
                color_hex=profile.primary_ink_hex,
                latin_font=profile.fonts.headline_latin_primary,
                ea_font=profile.fonts.headline_ea_primary,
                bold=True,
                align="LEFT",
                valign="MIDDLE",
                word_wrap=False,
            )
        )
        driver_panel_nodes.append(
            hairline_rule(
                f"{node_prefix}.drivers.title_rule",
                px,
                py + title_h + 1.0,
                px + pw,
                py + title_h + 1.0,
                profile.primary_ink_hex,
                width_pt=0.75,
            )
        )
        raw_drivers = list(data.get("drivers") or facet0.get("drivers") or [])
        if not raw_drivers:
            spread = v_large0 - v_small0
            raw_drivers = [
                {
                    "label": "Upper benchmark (outer area)",
                    "value": str(facet0.get("large_formatted") or _format_number(v_large0, prefix=unit_prefix, suffix=unit_suffix)),
                    "detail": "100% of visual area reference frame (side ∝ √V)",
                },
                {
                    "label": "Lower benchmark (inner area)",
                    "value": str(facet0.get("small_formatted") or _format_number(v_small0, prefix=unit_prefix, suffix=unit_suffix)),
                    "detail": f"{(v_small0 / v_large0) * 100.0:.2f}% of outer magnitude",
                },
                {
                    "label": "Absolute spread & ratio",
                    "value": f"{ratio0:.1f}×  (Δ {_format_number(spread, prefix=unit_prefix, suffix=unit_suffix)})",
                    "detail": "Nested √V area preserves magnitude without bar collapse",
                },
            ]
        n_drv = len(raw_drivers)
        cards_top = py + title_h + 12.0
        cards_h = max(90.0, ph - title_h - 18.0)
        card_gap = 10.0
        drv_h = min(84.0, (cards_h - card_gap * max(0, n_drv - 1)) / max(1, n_drv))
        drv_r = min(3.5, drv_h * 0.2)
        drv_adj = _ooxml_round_adj(drv_r, pw, drv_h)
        for d_idx, drv in enumerate(raw_drivers):
            dy = cards_top + d_idx * (drv_h + card_gap)
            c_frame = FramePt(px, dy, pw, drv_h)
            driver_panel_nodes.append(
                round_tile(
                    f"{node_prefix}.drivers.card_{d_idx}",
                    c_frame,
                    fill_hex=profile.recessed_surface_hex,
                    corner_radius_pt=drv_r,
                    ooxml_round_adj=drv_adj,
                )
            )
            d_lbl = str(drv.get("label", f"Driver {d_idx + 1}"))
            d_val = str(drv.get("value", ""))
            d_det = str(drv.get("detail", ""))
            paras_d: list[Paragraph] = [
                Paragraph(
                    runs=atlas.tokenize(d_lbl, size_pt=9.0, color_hex=profile.primary_ink_hex, bold=True),
                    align="LEFT",
                    leading_mult=1.18,
                )
            ]
            if d_val:
                paras_d.append(
                    Paragraph(
                        runs=atlas.tokenize(
                            d_val,
                            size_pt=12.5,
                            color_hex=profile.focal_accent_hex if d_idx == 0 else profile.primary_ink_hex,
                            bold=True,
                        ),
                        align="LEFT",
                        leading_mult=1.15,
                        space_before_pt=2.0,
                    )
                )
            if d_det:
                paras_d.append(
                    Paragraph(
                        runs=atlas.tokenize(d_det, size_pt=8.5, color_hex="#475569", bold=False),
                        align="LEFT",
                        leading_mult=1.2,
                        space_before_pt=2.0,
                    )
                )
            driver_panel_nodes.append(
                textbox(
                    f"{node_prefix}.drivers.card_txt_{d_idx}",
                    FramePt(px + 10.0, dy + 6.0, pw - 20.0, max(12.0, drv_h - 12.0)),
                    paragraphs=paras_d,
                    valign="MIDDLE",
                    word_wrap=True,
                )
            )

    ann_ctx: AnnotationContext | None = None
    if annotations:
        ann_ctx = AnnotationContext(
            plot_frame=FramePt(frame.x, grid_y, grid_w, grid_h),
            profile=profile,
            node_prefix=f"{node_prefix}.ann",
            atlas=atlas,
            anchor_map=anchor_map,
            mark_nodes=mark_nodes,
        )

    nodes: list[SceneNode] = []
    if ann_ctx is not None:
        nodes.extend(render_annotations(annotations, ann_ctx, layer="underlay"))
    if legend_nodes:
        nodes.append(group(f"{node_prefix}.legend", FramePt(frame.x, frame.y, frame.w, legend_h), legend_nodes))
    nodes.extend(facet_groups)
    if driver_panel_nodes:
        nodes.append(group(f"{node_prefix}.driver_panel", FramePt(frame.x + grid_w + 24.0, grid_y, max(160.0, frame.x2 - (frame.x + grid_w + 24.0)), grid_h), driver_panel_nodes))

    if any_clamped:
        nodes.append(
            textbox(
                f"{node_prefix}.clamp_footnote",
                FramePt(frame.x, frame.y2 - 11.0, frame.w, 11.0),
                text="Note: [not to scale] inner square min-clamped to 10 pt for legibility.",
                size_pt=7.0,
                color_hex="#64748B",
                latin_font=profile.fonts.body_latin_primary,
                ea_font=profile.fonts.body_ea_primary,
                align="RIGHT",
                valign="BOTTOM",
                word_wrap=False,
            )
        )

    if ann_ctx is not None:
        nodes.extend(render_annotations(annotations, ann_ctx, layer="overlay"))

    return nodes
