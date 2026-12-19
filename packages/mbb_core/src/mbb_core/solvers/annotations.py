"""Declarative layered chart micro-annotation primitives.

Every quantitative solver (Group A & Group B) composes an ``annotations[]``
list across a deterministic 3-layer stack (``underlay -> marks -> overlay``):
  - Underlay:
      * ``rangeX`` / ``rangeY``       shaded regime, forecast, or target corridor
  - Overlay (v1.0):
      * ``lineY`` / ``lineX``         threshold, target, mean, or event line
      * ``connector_bridge``          elevated step/arch bridge with delta pill
      * ``point_callout``             anchored elbow leader + callout card
      * ``span_bracket``              orthogonal bracket spanning a subset of marks
  - Overlay (v2.0 analytical precision micro-annotations):
      * ``sloped_cagr_arrow``         slope-preserving & chained CAGR vector
      * ``total_diff_arrow``          bar-to-bar total variance rail & arrow
      * ``level_diff_arrow``          intra-stack segment-to-segment variance rail
      * ``avg_value_pointer``         weighted-average reference line + ◀ Ø pointer
      * ``axis_break``                // scale-discontinuity mask + Lie-Factor flag
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence

from ..ir.nodes import (
    FramePt,
    Paragraph,
    PathCommand,
    SceneNode,
    bezier_path,
    group,
    rect,
    round_tile,
    textbox,
)
from ..tokens.font_atlas import FontAtlas
from ..tokens.oklch import best_foreground
from ..tokens.profiles import StyleProfile

__all__ = [
    "AnnotationContext",
    "UNDERLAY_ANNOTATION_TYPES",
    "split_annotation_layers",
    "build_line_y",
    "build_line_x",
    "build_range_x",
    "build_range_y",
    "build_connector_bridge",
    "build_point_callout",
    "build_span_bracket",
    "build_sloped_cagr_arrow",
    "build_total_diff_arrow",
    "build_level_diff_arrow",
    "build_avg_value_pointer",
    "build_axis_break",
    "render_annotations",
]

UNDERLAY_ANNOTATION_TYPES: frozenset[str] = frozenset(
    {"rangex", "range_x", "rangey", "range_y"}
)

AnchorTuple = tuple[float, float, float, float, float]


@dataclass
class AnnotationContext:
    """Coordinate and anchor mapping context supplied by a host chart solver.

    ``anchor_map`` maps canonical mark keys (e.g. ``"2022"``, ``"colA:segK"``)
    to 5-tuples ``(x_center, y_top, y_bottom, x_left, x_right)`` in points.
    ``mark_nodes`` optionally maps the same keys to their backing ``SceneNode``
    so ``axis_break`` can attach Lie-Factor scale-break exemption metadata.
    """

    plot_frame: FramePt
    profile: StyleProfile
    node_prefix: str = "exhibit.ann"
    x_to_pt: Callable[[Any], float] | None = None
    y_to_pt: Callable[[Any], float] | None = None
    point_lookup: Callable[[str | None, Any], tuple[float, float] | None] | None = None
    atlas: FontAtlas | None = None
    anchor_map: Mapping[str, AnchorTuple] | None = None
    mark_nodes: Mapping[str, SceneNode] | None = None

    def font_atlas(self) -> FontAtlas:
        if self.atlas is None:
            self.atlas = FontAtlas(
                self.profile.fonts.body_latin_primary,
                self.profile.fonts.body_ea_primary,
            )
        return self.atlas

    def map_x(self, value: Any) -> float:
        if self.anchor_map and str(value) in self.anchor_map:
            return float(self.anchor_map[str(value)][0])
        if self.x_to_pt is not None:
            return float(self.x_to_pt(value))
        f = self.plot_frame
        if isinstance(value, (int, float)):
            if 0.0 <= float(value) <= 1.0:
                return f.x + float(value) * f.w
            return float(value)
        return f.cx

    def map_y(self, value: Any) -> float:
        if self.y_to_pt is not None:
            return float(self.y_to_pt(value))
        f = self.plot_frame
        if isinstance(value, (int, float)):
            if 0.0 <= float(value) <= 1.0:
                return f.y2 - float(value) * f.h
            return float(value)
        return f.cy

    def lookup_point(self, series: str | None, category: Any) -> tuple[float, float]:
        if self.point_lookup is not None:
            found = self.point_lookup(series, category)
            if found is not None:
                return float(found[0]), float(found[1])
        if self.anchor_map:
            if series:
                comp = self.lookup_anchor(f"{category}:{series}")
                if comp is not None:
                    return comp[0], comp[1]
            anc = self.lookup_anchor(category)
            if anc is not None:
                return anc[0], anc[1]
        return self.map_x(category), self.plot_frame.cy

    def lookup_anchor(self, key: Any) -> AnchorTuple | None:
        if not self.anchor_map or key is None:
            return None
        skey = str(key)
        if skey in self.anchor_map:
            a = self.anchor_map[skey]
            return (float(a[0]), float(a[1]), float(a[2]), float(a[3]), float(a[4]))
        low = skey.strip().lower()
        for k, a in self.anchor_map.items():
            if str(k).strip().lower() == low:
                return (float(a[0]), float(a[1]), float(a[2]), float(a[3]), float(a[4]))
        return None

    def lookup_mark_node(self, key: Any) -> SceneNode | None:
        if not self.mark_nodes or key is None:
            return None
        skey = str(key)
        if skey in self.mark_nodes:
            return self.mark_nodes[skey]
        low = skey.strip().lower()
        for k, node in self.mark_nodes.items():
            if str(k).strip().lower() == low:
                return node
        return None

    def intermediate_tops(
        self,
        x0: float,
        x1: float,
        *,
        exclude_keys: set[str] | None = None,
    ) -> list[tuple[float, float]]:
        """Return ``(x_center, y_top)`` for every anchor strictly between ``x0`` and ``x1``."""
        if not self.anchor_map:
            return []
        lo, hi = min(x0, x1) + 1.0, max(x0, x1) - 1.0
        if hi <= lo:
            return []
        excl = {k.strip().lower() for k in (exclude_keys or set())}
        peaks_by_bucket: dict[int, tuple[float, float]] = {}
        for k, anc in self.anchor_map.items():
            if str(k).strip().lower() in excl:
                continue
            xc, y_top = float(anc[0]), float(anc[1])
            if lo < xc < hi:
                bucket = int(round(xc))
                prev = peaks_by_bucket.get(bucket)
                if prev is None or y_top < prev[1]:
                    peaks_by_bucket[bucket] = (xc, y_top)
        return sorted(peaks_by_bucket.values(), key=lambda p: p[0])


def _ooxml_adj_for(radius_pt: float, w: float, h: float) -> int:
    dim = min(w, h)
    if dim <= 1e-6:
        return 0
    return max(0, min(50000, int(round(radius_pt / dim * 50000.0))))


def _safe_pill_radius(w: float, h: float, preferred: float = 3.8) -> tuple[float, int]:
    """Return a SLOP-13 compliant corner radius (< 0.48 * min(w, h), adj < 25000)."""
    dim = min(w, h)
    r = min(preferred, 0.36 * dim)
    adj = min(19500, _ooxml_adj_for(r, w, h))
    return r, adj


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def _line_node(
    name: str,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    *,
    stroke_hex: str,
    stroke_width_pt: float = 0.75,
    dash: str = "dashed",
    arrow_start: str = "none",
    arrow_end: str = "none",
) -> SceneNode:
    min_x, min_y = min(x1, x2), min(y1, y2)
    frame = FramePt(min_x, min_y, max(0.5, abs(x2 - x1)), max(0.5, abs(y2 - y1)))
    node = bezier_path(
        name,
        frame,
        [
            PathCommand("M", [x1 - min_x, y1 - min_y]),
            PathCommand("L", [x2 - min_x, y2 - min_y]),
        ],
        stroke_hex=stroke_hex,
        stroke_width_pt=stroke_width_pt,
        arrow_start=arrow_start,
        arrow_end=arrow_end,
    )
    node.stroke_dash = dash if dash in ("solid", "dashed", "dotted") else "dashed"
    return node


def build_line_y(spec: Mapping[str, Any], ctx: AnnotationContext, idx: int = 0) -> SceneNode:
    """Horizontal threshold, target, or benchmark line with optional label/badge."""
    f = ctx.plot_frame
    y_val = spec["value"] if "value" in spec else spec.get("y", 0.5)
    y_pt = float(spec["y_pt"]) if "y_pt" in spec else ctx.map_y(y_val)
    y_pt = _clamp(y_pt, f.y, f.y2)
    dash = str(spec.get("style", spec.get("dash", "dashed")))
    color = str(spec.get("color_hex") or ctx.profile.primary_ink_hex)
    width_pt = float(spec.get("stroke_width_pt", 0.8))

    children: list[SceneNode] = [
        _line_node(
            f"{ctx.node_prefix}.line_y_{idx}.rule",
            f.x,
            y_pt,
            f.x2,
            y_pt,
            stroke_hex=color,
            stroke_width_pt=width_pt,
            dash=dash,
        )
    ]

    label = spec.get("label")
    if label:
        atlas = ctx.font_atlas()
        text = str(label)
        size_pt = float(spec.get("size_pt", 8.0))
        tw = atlas.measure(text, size_pt) + 10.0
        th = 13.5
        align = str(spec.get("label_align", "right")).lower()
        lx = (f.x2 - tw - 2.0) if align == "right" else (f.x + 2.0)
        ly = y_pt - th - 2.5 if (y_pt - th - 2.5 >= f.y) else (y_pt + 2.5)
        badge_fill = spec.get("badge_fill")
        if badge_fill:
            ink, _ = best_foreground(str(badge_fill))
            children.append(
                round_tile(
                    f"{ctx.node_prefix}.line_y_{idx}.badge",
                    FramePt(lx, ly, tw, th),
                    fill_hex=str(badge_fill),
                    corner_radius_pt=3.0,
                    ooxml_round_adj=_ooxml_adj_for(3.0, tw, th),
                )
            )
        else:
            ink = color
        children.append(
            textbox(
                f"{ctx.node_prefix}.line_y_{idx}.label",
                FramePt(lx, ly, tw, th),
                text=text,
                size_pt=size_pt,
                color_hex=ink,
                latin_font=ctx.profile.fonts.body_latin_primary,
                ea_font=ctx.profile.fonts.body_ea_primary,
                bold=bool(badge_fill),
                align="CENTER" if badge_fill else ("RIGHT" if align == "right" else "LEFT"),
                valign="MIDDLE",
                word_wrap=False,
            )
        )

    return group(f"{ctx.node_prefix}.line_y_{idx}", f, children)


def build_line_x(spec: Mapping[str, Any], ctx: AnnotationContext, idx: int = 0) -> SceneNode:
    """Vertical event or regime split line with optional top badge/label."""
    f = ctx.plot_frame
    x_val = spec["value"] if "value" in spec else spec.get("x", 0.5)
    x_pt = float(spec["x_pt"]) if "x_pt" in spec else ctx.map_x(x_val)
    x_pt = _clamp(x_pt, f.x, f.x2)
    dash = str(spec.get("style", spec.get("dash", "dashed")))
    color = str(spec.get("color_hex") or ctx.profile.primary_ink_hex)
    width_pt = float(spec.get("stroke_width_pt", 0.8))

    children: list[SceneNode] = [
        _line_node(
            f"{ctx.node_prefix}.line_x_{idx}.rule",
            x_pt,
            f.y,
            x_pt,
            f.y2,
            stroke_hex=color,
            stroke_width_pt=width_pt,
            dash=dash,
        )
    ]

    label = spec.get("label")
    if label:
        atlas = ctx.font_atlas()
        text = str(label)
        size_pt = float(spec.get("size_pt", 8.0))
        tw = atlas.measure(text, size_pt) + 10.0
        th = 13.5
        lx = _clamp(x_pt - tw / 2.0, f.x, f.x2 - tw)
        ly = f.y + 2.0
        badge_fill = spec.get("badge_fill")
        if badge_fill:
            ink, _ = best_foreground(str(badge_fill))
            children.append(
                round_tile(
                    f"{ctx.node_prefix}.line_x_{idx}.badge",
                    FramePt(lx, ly, tw, th),
                    fill_hex=str(badge_fill),
                    corner_radius_pt=3.0,
                    ooxml_round_adj=_ooxml_adj_for(3.0, tw, th),
                )
            )
        else:
            ink = color
        children.append(
            textbox(
                f"{ctx.node_prefix}.line_x_{idx}.label",
                FramePt(lx, ly, tw, th),
                text=text,
                size_pt=size_pt,
                color_hex=ink,
                latin_font=ctx.profile.fonts.body_latin_primary,
                ea_font=ctx.profile.fonts.body_ea_primary,
                bold=bool(badge_fill),
                align="CENTER",
                valign="MIDDLE",
                word_wrap=False,
            )
        )

    return group(f"{ctx.node_prefix}.line_x_{idx}", f, children)


def build_range_x(spec: Mapping[str, Any], ctx: AnnotationContext, idx: int = 0) -> SceneNode:
    """Shaded vertical regime, recession, or forecast corridor (default 8% opacity)."""
    f = ctx.plot_frame
    rng = spec.get("range")
    lo_val = rng[0] if isinstance(rng, Sequence) and len(rng) >= 2 else spec.get("min", spec.get("start", 0.6))
    hi_val = rng[1] if isinstance(rng, Sequence) and len(rng) >= 2 else spec.get("max", spec.get("end", 1.0))
    x1 = _clamp(ctx.map_x(lo_val), f.x, f.x2)
    x2 = _clamp(ctx.map_x(hi_val), f.x, f.x2)
    left, right = min(x1, x2), max(x1, x2)
    band_frame = FramePt(left, f.y, max(2.0, right - left), f.h)
    fill_hex = str(spec.get("fill_hex") or ctx.profile.focal_accent_hex)
    fill_opacity = float(spec.get("fill_opacity", 0.08))

    children: list[SceneNode] = [
        rect(
            f"{ctx.node_prefix}.range_x_{idx}.band",
            band_frame,
            fill_hex=fill_hex,
            fill_opacity=fill_opacity,
        )
    ]
    label = spec.get("label")
    if label:
        size_pt = float(spec.get("size_pt", 8.0))
        children.append(
            textbox(
                f"{ctx.node_prefix}.range_x_{idx}.label",
                FramePt(band_frame.x + 3.0, band_frame.y + 3.0, max(16.0, band_frame.w - 6.0), 13.0),
                text=str(label),
                size_pt=size_pt,
                color_hex=ctx.profile.primary_ink_hex,
                latin_font=ctx.profile.fonts.body_latin_primary,
                ea_font=ctx.profile.fonts.body_ea_primary,
                bold=True,
                align="CENTER",
                valign="MIDDLE",
                word_wrap=False,
            )
        )
    return group(f"{ctx.node_prefix}.range_x_{idx}", band_frame, children)


def build_range_y(spec: Mapping[str, Any], ctx: AnnotationContext, idx: int = 0) -> SceneNode:
    """Shaded horizontal target corridor (default 8% opacity)."""
    f = ctx.plot_frame
    rng = spec.get("range")
    lo_val = rng[0] if isinstance(rng, Sequence) and len(rng) >= 2 else spec.get("min", spec.get("start", 0.4))
    hi_val = rng[1] if isinstance(rng, Sequence) and len(rng) >= 2 else spec.get("max", spec.get("end", 0.7))
    y1 = _clamp(ctx.map_y(lo_val), f.y, f.y2)
    y2 = _clamp(ctx.map_y(hi_val), f.y, f.y2)
    top, bot = min(y1, y2), max(y1, y2)
    band_frame = FramePt(f.x, top, f.w, max(2.0, bot - top))
    fill_hex = str(spec.get("fill_hex") or ctx.profile.focal_accent_hex)
    fill_opacity = float(spec.get("fill_opacity", 0.08))

    children: list[SceneNode] = [
        rect(
            f"{ctx.node_prefix}.range_y_{idx}.band",
            band_frame,
            fill_hex=fill_hex,
            fill_opacity=fill_opacity,
        )
    ]
    label = spec.get("label")
    if label:
        size_pt = float(spec.get("size_pt", 8.0))
        children.append(
            textbox(
                f"{ctx.node_prefix}.range_y_{idx}.label",
                FramePt(band_frame.x + 4.0, band_frame.y + 2.0, min(140.0, max(24.0, band_frame.w - 8.0)), 13.0),
                text=str(label),
                size_pt=size_pt,
                color_hex=ctx.profile.primary_ink_hex,
                latin_font=ctx.profile.fonts.body_latin_primary,
                ea_font=ctx.profile.fonts.body_ea_primary,
                bold=True,
                align="LEFT",
                valign="MIDDLE",
                word_wrap=False,
            )
        )
    return group(f"{ctx.node_prefix}.range_y_{idx}", band_frame, children)


def build_connector_bridge(spec: Mapping[str, Any], ctx: AnnotationContext, idx: int = 0) -> SceneNode:
    """Elevated step/arch connector joining two periods with a masked CAGR/delta badge."""
    f = ctx.plot_frame
    x1 = float(spec["from_x_pt"]) if "from_x_pt" in spec else ctx.map_x(spec.get("from_x", 0.15))
    x2 = float(spec["to_x_pt"]) if "to_x_pt" in spec else ctx.map_x(spec.get("to_x", 0.85))
    y1 = float(spec["from_y_pt"]) if "from_y_pt" in spec else (
        ctx.map_y(spec["from_y"]) if "from_y" in spec else f.y + 26.0
    )
    y2 = float(spec["to_y_pt"]) if "to_y_pt" in spec else (
        ctx.map_y(spec["to_y"]) if "to_y" in spec else f.y + 26.0
    )
    arch_lift = float(spec.get("arch_lift_pt", spec.get("lift_pt", 18.0)))
    arch_y = float(spec.get("arch_y_pt", max(10.0, min(y1, y2) - arch_lift)))
    leg_y1 = max(arch_y + 2.0, y1 - 2.0) if y1 > arch_y + 3.0 else y1
    leg_y2 = max(arch_y + 2.0, y2 - 2.0) if y2 > arch_y + 3.0 else y2
    stroke_hex = str(spec.get("color_hex") or ctx.profile.primary_ink_hex)
    pill_fill = str(spec.get("pill_fill") or ctx.profile.canvas_ground_hex)
    pill_stroke = str(spec.get("pill_stroke") or stroke_hex)
    label = str(spec.get("label", ""))

    min_x, max_x = min(x1, x2), max(x1, x2)
    min_y, max_y = min(arch_y, leg_y1, leg_y2), max(arch_y, leg_y1, leg_y2)
    children: list[SceneNode] = []

    pill_frame: FramePt | None = None
    size_pt = float(spec.get("size_pt", 8.5))
    if label:
        atlas = ctx.font_atlas()
        pill_w = max(36.0, atlas.measure(label, size_pt, bold=True) + 14.0)
        pill_h = 15.0
        px = (x1 + x2) / 2.0 - pill_w / 2.0
        py = arch_y - pill_h / 2.0
        pill_frame = FramePt(px, py, pill_w, pill_h)

    gap_pad = 3.0
    if pill_frame is not None and (max_x - min_x) > pill_frame.w + 2.0 * gap_pad + 4.0:
        # Masked connector: split left and right arches cleanly around the badge
        if x1 <= x2:
            l_end = pill_frame.x - gap_pad
            r_start = pill_frame.x2 + gap_pad
            lf_x0, lf_x1 = min(x1, l_end), max(x1, l_end)
            lf_y0, lf_y1 = min(arch_y, leg_y1), max(arch_y, leg_y1)
            left_frame = FramePt(lf_x0, lf_y0, max(2.0, lf_x1 - lf_x0), max(2.0, lf_y1 - lf_y0))
            children.append(
                bezier_path(
                    f"{ctx.node_prefix}.bridge_{idx}.path_left",
                    left_frame,
                    [
                        PathCommand("M", [x1 - lf_x0, leg_y1 - lf_y0]),
                        PathCommand("L", [x1 - lf_x0, arch_y - lf_y0]),
                        PathCommand("L", [l_end - lf_x0, arch_y - lf_y0]),
                    ],
                    stroke_hex=stroke_hex,
                    stroke_width_pt=0.85,
                )
            )
            rf_x0, rf_x1 = min(r_start, x2), max(r_start, x2)
            rf_y0, rf_y1 = min(arch_y, leg_y2), max(arch_y, leg_y2)
            right_frame = FramePt(rf_x0, rf_y0, max(2.0, rf_x1 - rf_x0), max(2.0, rf_y1 - rf_y0))
            children.append(
                bezier_path(
                    f"{ctx.node_prefix}.bridge_{idx}.path",
                    right_frame,
                    [
                        PathCommand("M", [r_start - rf_x0, arch_y - rf_y0]),
                        PathCommand("L", [x2 - rf_x0, arch_y - rf_y0]),
                        PathCommand("L", [x2 - rf_x0, leg_y2 - rf_y0]),
                    ],
                    stroke_hex=stroke_hex,
                    stroke_width_pt=0.85,
                    arrow_end="triangle",
                )
            )
        else:
            r_start = pill_frame.x2 + gap_pad
            l_end = pill_frame.x - gap_pad
            rf_x0, rf_x1 = min(r_start, x1), max(r_start, x1)
            rf_y0, rf_y1 = min(arch_y, leg_y1), max(arch_y, leg_y1)
            right_frame = FramePt(rf_x0, rf_y0, max(2.0, rf_x1 - rf_x0), max(2.0, rf_y1 - rf_y0))
            children.append(
                bezier_path(
                    f"{ctx.node_prefix}.bridge_{idx}.path_left",
                    right_frame,
                    [
                        PathCommand("M", [x1 - rf_x0, leg_y1 - rf_y0]),
                        PathCommand("L", [x1 - rf_x0, arch_y - rf_y0]),
                        PathCommand("L", [r_start - rf_x0, arch_y - rf_y0]),
                    ],
                    stroke_hex=stroke_hex,
                    stroke_width_pt=0.85,
                )
            )
            lf_x0, lf_x1 = min(x2, l_end), max(x2, l_end)
            lf_y0, lf_y1 = min(arch_y, leg_y2), max(arch_y, leg_y2)
            left_frame = FramePt(lf_x0, lf_y0, max(2.0, lf_x1 - lf_x0), max(2.0, lf_y1 - lf_y0))
            children.append(
                bezier_path(
                    f"{ctx.node_prefix}.bridge_{idx}.path",
                    left_frame,
                    [
                        PathCommand("M", [l_end - lf_x0, arch_y - lf_y0]),
                        PathCommand("L", [x2 - lf_x0, arch_y - lf_y0]),
                        PathCommand("L", [x2 - lf_x0, leg_y2 - lf_y0]),
                    ],
                    stroke_hex=stroke_hex,
                    stroke_width_pt=0.85,
                    arrow_end="triangle",
                )
            )
    else:
        path_frame = FramePt(min_x, min_y, max(2.0, max_x - min_x), max(2.0, max_y - min_y))
        children.append(
            bezier_path(
                f"{ctx.node_prefix}.bridge_{idx}.path",
                path_frame,
                [
                    PathCommand("M", [x1 - min_x, leg_y1 - min_y]),
                    PathCommand("L", [x1 - min_x, arch_y - min_y]),
                    PathCommand("L", [x2 - min_x, arch_y - min_y]),
                    PathCommand("L", [x2 - min_x, leg_y2 - min_y]),
                ],
                stroke_hex=stroke_hex,
                stroke_width_pt=0.85,
                arrow_end="triangle",
            )
        )

    if label and pill_frame is not None:
        ink, _ = best_foreground(pill_fill)
        children.append(
            round_tile(
                f"{ctx.node_prefix}.bridge_{idx}.pill",
                pill_frame,
                fill_hex=pill_fill,
                corner_radius_pt=3.5,
                ooxml_round_adj=_ooxml_adj_for(3.5, pill_frame.w, pill_frame.h),
                stroke_hex=pill_stroke,
                stroke_width_pt=0.75,
            )
        )
        children.append(
            textbox(
                f"{ctx.node_prefix}.bridge_{idx}.label",
                pill_frame,
                text=label,
                size_pt=size_pt,
                color_hex=ink,
                latin_font=ctx.profile.fonts.body_latin_primary,
                ea_font=ctx.profile.fonts.body_ea_primary,
                bold=True,
                align="CENTER",
                valign="MIDDLE",
                word_wrap=False,
            )
        )

    outer_x = min(min_x, pill_frame.x if pill_frame else min_x)
    outer_y = min(min_y, pill_frame.y if pill_frame else min_y)
    outer_x2 = max(max_x, pill_frame.x2 if pill_frame else max_x)
    outer_y2 = max(max_y, pill_frame.y2 if pill_frame else max_y)
    outer = FramePt(
        outer_x,
        outer_y,
        max(outer_x2 - outer_x, 40.0),
        max(outer_y2 - outer_y, 20.0),
    )
    return group(f"{ctx.node_prefix}.bridge_{idx}", outer, children)


def build_point_callout(spec: Mapping[str, Any], ctx: AnnotationContext, idx: int = 0) -> SceneNode:
    """Anchor (series, category) or (x, y) -> elbow leader + callout card."""
    f = ctx.plot_frame
    if "x_pt" in spec and "y_pt" in spec:
        ax, ay = float(spec["x_pt"]), float(spec["y_pt"])
    elif "x" in spec and "y" in spec:
        ax, ay = ctx.map_x(spec["x"]), ctx.map_y(spec["y"])
    else:
        ax, ay = ctx.lookup_point(spec.get("series"), spec.get("category"))

    dx = float(spec.get("dx_pt", 26.0 if ax < f.cx else -26.0))
    dy = float(spec.get("dy_pt", -26.0 if ay > f.cy else 22.0))
    title = str(spec.get("title", spec.get("label", "")))
    detail = str(spec.get("detail", spec.get("body", "")))

    atlas = ctx.font_atlas()
    title_pt = float(spec.get("size_pt", 8.5))
    detail_pt = max(7.5, title_pt - 0.5)
    box_w = float(
        spec.get(
            "box_w_pt",
            min(
                150.0,
                max(
                    68.0,
                    atlas.measure(title, title_pt, bold=True) + 12.0,
                    atlas.measure(detail, detail_pt) * 0.65 + 12.0 if detail else 0.0,
                ),
            ),
        )
    )
    box_h = float(spec.get("box_h_pt", 28.0 if detail else 16.0))
    bx = _clamp(ax + dx - (0.0 if dx >= 0 else box_w), f.x + 2.0, f.x2 - box_w - 2.0)
    by = _clamp(ay + dy - box_h / 2.0, f.y + 2.0, f.y2 - box_h - 2.0)

    target_x = bx if bx > ax else (bx + box_w)
    target_y = by + box_h / 2.0
    elbow_x = ax + (target_x - ax) * 0.45

    lx0, ly0 = min(ax, elbow_x, target_x), min(ay, target_y)
    lx1, ly1 = max(ax, elbow_x, target_x), max(ay, target_y)
    leader_frame = FramePt(lx0, ly0, max(1.0, lx1 - lx0), max(1.0, ly1 - ly0))
    stroke_hex = str(spec.get("color_hex") or "#6B7280")

    leader = bezier_path(
        f"{ctx.node_prefix}.callout_{idx}.leader",
        leader_frame,
        [
            PathCommand("M", [ax - lx0, ay - ly0]),
            PathCommand("L", [elbow_x - lx0, target_y - ly0]),
            PathCommand("L", [target_x - lx0, target_y - ly0]),
        ],
        stroke_hex=stroke_hex,
        stroke_width_pt=0.65,
    )

    paras: list[Paragraph] = []
    if title:
        paras.append(
            Paragraph(
                runs=atlas.tokenize(
                    title,
                    size_pt=title_pt,
                    color_hex=ctx.profile.primary_ink_hex,
                    bold=True,
                ),
                align="LEFT",
                leading_mult=1.2,
            )
        )
    if detail:
        paras.append(
            Paragraph(
                runs=atlas.tokenize(
                    detail,
                    size_pt=detail_pt,
                    color_hex=ctx.profile.primary_ink_hex,
                    bold=False,
                ),
                align="LEFT",
                leading_mult=1.25,
                space_before_pt=1.5,
            )
        )

    box_frame = FramePt(bx, by, box_w, box_h)
    children: list[SceneNode] = [
        leader,
        round_tile(
            f"{ctx.node_prefix}.callout_{idx}.bg",
            box_frame,
            fill_hex=ctx.profile.recessed_surface_hex,
            corner_radius_pt=3.0,
            ooxml_round_adj=_ooxml_adj_for(3.0, box_w, box_h),
        ),
        textbox(
            f"{ctx.node_prefix}.callout_{idx}.text",
            FramePt(bx + 4.0, by + 2.0, max(8.0, box_w - 8.0), max(8.0, box_h - 4.0)),
            paragraphs=paras,
            valign="MIDDLE",
            word_wrap=True,
        ),
    ]
    return group(f"{ctx.node_prefix}.callout_{idx}", f, children)


def build_span_bracket(spec: Mapping[str, Any], ctx: AnnotationContext, idx: int = 0) -> SceneNode:
    """Orthogonal square bracket spanning a subset of bars/rows with centered label."""
    f = ctx.plot_frame
    orientation = str(spec.get("orientation", "top")).lower()
    stroke_hex = str(spec.get("color_hex") or ctx.profile.primary_ink_hex)
    label = str(spec.get("label", ""))
    size_pt = float(spec.get("size_pt", 8.5))
    tick = float(spec.get("tick_pt", 6.0))
    atlas = ctx.font_atlas()

    children: list[SceneNode] = []
    if orientation in ("top", "bottom"):
        x1 = float(spec["from_x_pt"]) if "from_x_pt" in spec else ctx.map_x(spec.get("from", 0.1))
        x2 = float(spec["to_x_pt"]) if "to_x_pt" in spec else ctx.map_x(spec.get("to", 0.5))
        left, right = min(x1, x2), max(x1, x2)
        if orientation == "top":
            y_bar = float(spec.get("y_pt", f.y + 14.0))
            cmds = [
                PathCommand("M", [0.0, tick]),
                PathCommand("L", [0.0, 0.0]),
                PathCommand("L", [max(2.0, right - left), 0.0]),
                PathCommand("L", [max(2.0, right - left), tick]),
            ]
            b_frame = FramePt(left, y_bar, max(2.0, right - left), tick)
            ly = max(f.y, y_bar - 14.0)
        else:
            y_bar = float(spec.get("y_pt", f.y2 - 14.0))
            cmds = [
                PathCommand("M", [0.0, 0.0]),
                PathCommand("L", [0.0, tick]),
                PathCommand("L", [max(2.0, right - left), tick]),
                PathCommand("L", [max(2.0, right - left), 0.0]),
            ]
            b_frame = FramePt(left, y_bar - tick, max(2.0, right - left), tick)
            ly = y_bar + 2.0
        children.append(
            bezier_path(
                f"{ctx.node_prefix}.bracket_{idx}.path",
                b_frame,
                cmds,
                stroke_hex=stroke_hex,
                stroke_width_pt=0.8,
            )
        )
        if label:
            tw = max(right - left, atlas.measure(label, size_pt, bold=True) + 8.0)
            lx = _clamp((left + right) / 2.0 - tw / 2.0, f.x, f.x2 - tw)
            children.append(
                textbox(
                    f"{ctx.node_prefix}.bracket_{idx}.label",
                    FramePt(lx, ly, tw, 13.0),
                    text=label,
                    size_pt=size_pt,
                    color_hex=stroke_hex,
                    latin_font=ctx.profile.fonts.body_latin_primary,
                    ea_font=ctx.profile.fonts.body_ea_primary,
                    bold=True,
                    align="CENTER",
                    valign="MIDDLE",
                    word_wrap=False,
                )
            )
    else:
        y1 = float(spec["from_y_pt"]) if "from_y_pt" in spec else ctx.map_y(spec.get("from", 0.2))
        y2 = float(spec["to_y_pt"]) if "to_y_pt" in spec else ctx.map_y(spec.get("to", 0.8))
        top, bot = min(y1, y2), max(y1, y2)
        if orientation == "right":
            x_bar = float(spec.get("x_pt", f.x2 - 8.0))
            cmds = [
                PathCommand("M", [0.0, 0.0]),
                PathCommand("L", [tick, 0.0]),
                PathCommand("L", [tick, max(2.0, bot - top)]),
                PathCommand("L", [0.0, max(2.0, bot - top)]),
            ]
            b_frame = FramePt(x_bar - tick, top, tick, max(2.0, bot - top))
            lx = x_bar + 3.0
        else:
            x_bar = float(spec.get("x_pt", f.x + 8.0))
            cmds = [
                PathCommand("M", [tick, 0.0]),
                PathCommand("L", [0.0, 0.0]),
                PathCommand("L", [0.0, max(2.0, bot - top)]),
                PathCommand("L", [tick, max(2.0, bot - top)]),
            ]
            b_frame = FramePt(x_bar, top, tick, max(2.0, bot - top))
            lx = max(f.x, x_bar - 72.0)
        children.append(
            bezier_path(
                f"{ctx.node_prefix}.bracket_{idx}.path",
                b_frame,
                cmds,
                stroke_hex=stroke_hex,
                stroke_width_pt=0.8,
            )
        )
        if label:
            tw = min(110.0, max(44.0, atlas.measure(label, size_pt, bold=True) + 8.0))
            children.append(
                textbox(
                    f"{ctx.node_prefix}.bracket_{idx}.label",
                    FramePt(lx, (top + bot) / 2.0 - 12.0, tw, 24.0),
                    text=label,
                    size_pt=size_pt,
                    color_hex=stroke_hex,
                    latin_font=ctx.profile.fonts.body_latin_primary,
                    ea_font=ctx.profile.fonts.body_ea_primary,
                    bold=True,
                    align="LEFT" if orientation == "right" else "RIGHT",
                    valign="MIDDLE",
                    word_wrap=True,
                )
            )

    return group(f"{ctx.node_prefix}.bracket_{idx}", f, children)


# ==========================================================================
# v2.0 analytical Precision Micro-Annotations
# ==========================================================================


def _resolve_anchor_endpoints(
    spec: Mapping[str, Any],
    ctx: AnnotationContext,
    *,
    default_x0_frac: float = 0.15,
    default_x1_frac: float = 0.85,
) -> tuple[AnchorTuple, AnchorTuple, str | None, str | None]:
    """Resolve start and end 5-tuple anchors from ``target`` or top-level keys."""
    f = ctx.plot_frame
    target = spec.get("target") if isinstance(spec.get("target"), Mapping) else {}

    from_key = target.get(
        "from_key",
        spec.get("from_key", target.get("from", spec.get("from"))),
    )
    to_key = target.get(
        "to_key",
        spec.get("to_key", target.get("to", spec.get("to"))),
    )
    if from_key is None and ("from_col" in target or "from_col" in spec):
        fc = target.get("from_col", spec.get("from_col"))
        fs = target.get("from_segment", spec.get("from_segment"))
        from_key = f"{fc}:{fs}" if fs is not None else str(fc)
    if to_key is None and ("to_col" in target or "to_col" in spec):
        tc = target.get("to_col", spec.get("to_col"))
        ts = target.get("to_segment", spec.get("to_segment"))
        to_key = f"{tc}:{ts}" if ts is not None else str(tc)

    a0 = ctx.lookup_anchor(from_key)
    a1 = ctx.lookup_anchor(to_key)

    if a0 is None:
        x0 = (
            float(spec["from_x_pt"])
            if "from_x_pt" in spec
            else ctx.map_x(target.get("from_x", spec.get("from_x", default_x0_frac)))
        )
        y0 = (
            float(spec["from_y_pt"])
            if "from_y_pt" in spec
            else (
                ctx.map_y(target["from_y"])
                if "from_y" in target
                else (ctx.map_y(spec["from_y"]) if "from_y" in spec else f.y + f.h * 0.45)
            )
        )
        a0 = (x0, y0, f.y2, x0 - 12.0, x0 + 12.0)

    if a1 is None:
        x1 = (
            float(spec["to_x_pt"])
            if "to_x_pt" in spec
            else ctx.map_x(target.get("to_x", spec.get("to_x", default_x1_frac)))
        )
        y1 = (
            float(spec["to_y_pt"])
            if "to_y_pt" in spec
            else (
                ctx.map_y(target["to_y"])
                if "to_y" in target
                else (ctx.map_y(spec["to_y"]) if "to_y" in spec else f.y + f.h * 0.25)
            )
        )
        a1 = (x1, y1, f.y2, x1 - 12.0, x1 + 12.0)

    return a0, a1, (str(from_key) if from_key is not None else None), (str(to_key) if to_key is not None else None)


def _compute_sloped_cagr_lift(
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    lift_pt: float,
    ctx: AnnotationContext,
    exclude_keys: set[str],
) -> float:
    """Uniform lift ``delta_h`` preserving slope ``atan2(y1 - y0, x1 - x0)``."""
    delta_h = float(lift_pt)
    if abs(x1 - x0) > 1e-6:
        for xm, ym in ctx.intermediate_tops(x0, x1, exclude_keys=exclude_keys):
            t = (xm - x0) / (x1 - x0)
            y_line = y0 + t * (y1 - y0)
            # Clear both intermediate bar tops AND their ~14pt value labels plus
            # the 15pt-tall centered CAGR pill (half-height 7.5pt) with margin.
            req = y_line - ym + 30.0
            if req > delta_h:
                delta_h = req
    # Keep endpoints on-slide while staying strictly uniform (preserving slope).
    max_safe_lift = max(8.0, min(y0, y1) - 8.0)
    return min(delta_h, max_safe_lift)


def _build_sloped_cagr_segment(
    prefix: str,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    Y0: float,
    Y1: float,
    label: str,
    ctx: AnnotationContext,
    *,
    stroke_hex: str,
    pill_fill: str,
    pill_stroke: str,
    size_pt: float,
    draw_left_riser: bool = True,
    draw_right_riser: bool = True,
) -> tuple[list[SceneNode], FramePt]:
    """Emit risers, sloped arrow shaft, and white-masked lozenge for one CAGR span."""
    children: list[SceneNode] = []
    if draw_left_riser:
        # Start riser cleanly above the bar's value label ([y - 14, y - 2]).
        r0_bot = (y0 - 15.5) if (y0 - 15.5) > Y0 else Y0
        children.append(
            _line_node(
                f"{prefix}.riser_left",
                x0,
                r0_bot,
                x0,
                Y0 - 4.0,
                stroke_hex=stroke_hex,
                stroke_width_pt=0.65,
                dash="solid",
            )
        )
    if draw_right_riser:
        r1_bot = (y1 - 15.5) if (y1 - 15.5) > Y1 else Y1
        children.append(
            _line_node(
                f"{prefix}.riser_right",
                x1,
                r1_bot,
                x1,
                Y1 - 4.0,
                stroke_hex=stroke_hex,
                stroke_width_pt=0.65,
                dash="solid",
            )
        )
    children.append(
        _line_node(
            f"{prefix}.shaft",
            x0,
            Y0,
            x1,
            Y1,
            stroke_hex=stroke_hex,
            stroke_width_pt=0.85,
            dash="solid",
            arrow_end="triangle",
        )
    )

    min_x, max_x = min(x0, x1), max(x0, x1)
    min_y, max_y = min(y0, y1, Y0 - 4.0, Y1 - 4.0), max(y0, y1, Y0, Y1)

    if label:
        atlas = ctx.font_atlas()
        pill_w = max(38.0, atlas.measure(label, size_pt, bold=True) + 12.0)
        pill_h = 15.0
        mx = (x0 + x1) / 2.0
        my = (Y0 + Y1) / 2.0
        pill_frame = FramePt(mx - pill_w / 2.0, my - pill_h / 2.0, pill_w, pill_h)
        r_pt, r_adj = _safe_pill_radius(pill_w, pill_h)
        ink, _ = best_foreground(pill_fill)
        children.append(
            round_tile(
                f"{prefix}.pill",
                pill_frame,
                fill_hex=pill_fill,
                corner_radius_pt=r_pt,
                ooxml_round_adj=r_adj,
                stroke_hex=pill_stroke,
                stroke_width_pt=0.75,
            )
        )
        children.append(
            textbox(
                f"{prefix}.label",
                pill_frame,
                text=label,
                size_pt=size_pt,
                color_hex=ink,
                latin_font=ctx.profile.fonts.body_latin_primary,
                ea_font=ctx.profile.fonts.body_ea_primary,
                bold=True,
                align="CENTER",
                valign="MIDDLE",
                word_wrap=False,
            )
        )
        min_x = min(min_x, pill_frame.x)
        max_x = max(max_x, pill_frame.x2)
        min_y = min(min_y, pill_frame.y)
        max_y = max(max_y, pill_frame.y2)

    bounds = FramePt(min_x, min_y, max(2.0, max_x - min_x), max(2.0, max_y - min_y))
    return children, bounds


def build_sloped_cagr_arrow(
    spec: Mapping[str, Any],
    ctx: AnnotationContext,
    idx: int = 0,
    *,
    _chain_y0_override: float | None = None,
    _skip_left_riser: bool = False,
) -> SceneNode:
    """Sloped CAGR vector preserving true growth slope with intermediate-peak clearance.

    Supports both single spans (``target: {from_key, to_key, lift_pt}``) and
    explicit multi-period chains (``segments: [{from_key, to_key, label}, ...]``)
    that share interior risers continuously.
    """
    stroke_hex = str(spec.get("color_hex") or ctx.profile.primary_ink_hex)
    pill_fill = str(spec.get("pill_fill") or "#FFFFFF")
    pill_stroke = str(spec.get("pill_stroke") or stroke_hex)
    size_pt = float(spec.get("size_pt", 8.5))
    target = spec.get("target") if isinstance(spec.get("target"), Mapping) else {}
    default_lift = float(target.get("lift_pt", spec.get("lift_pt", 22.0)))

    # Multi-period chained CAGR inside a single spec
    raw_segments = spec.get("segments") or spec.get("chain") or spec.get("periods")
    if isinstance(raw_segments, Sequence) and len(raw_segments) >= 2:
        resolved: list[tuple[float, float, float, float, float, str, str | None, str | None]] = []
        for seg in raw_segments:
            a0, a1, fk, tk = _resolve_anchor_endpoints(seg, ctx)
            seg_t = seg.get("target") if isinstance(seg.get("target"), Mapping) else {}
            lift = float(seg_t.get("lift_pt", seg.get("lift_pt", default_lift)))
            excl = {k for k in (fk, tk) if k}
            dh = _compute_sloped_cagr_lift(a0[0], a0[1], a1[0], a1[1], lift, ctx, excl)
            resolved.append((a0[0], a0[1], a1[0], a1[1], dh, str(seg.get("label", "")), fk, tk))
        # Uniform chain lift so shared interior nodes meet cleanly while preserving every slope
        uniform_dh = max(item[4] for item in resolved)
        min_y_all = min(min(item[1], item[3]) for item in resolved)
        uniform_dh = min(uniform_dh, max(8.0, min_y_all - 8.0))

        all_children: list[SceneNode] = []
        xs: list[float] = []
        ys: list[float] = []
        prev_tk: str | None = None
        for s_idx, (x0, y0, x1, y1, _dh, lbl, fk, tk) in enumerate(resolved):
            shared_left = (s_idx > 0 and prev_tk is not None and fk is not None and prev_tk.lower() == fk.lower())
            segs_children, b = _build_sloped_cagr_segment(
                f"{ctx.node_prefix}.cagr_{idx}_s{s_idx}",
                x0,
                y0,
                x1,
                y1,
                y0 - uniform_dh,
                y1 - uniform_dh,
                lbl,
                ctx,
                stroke_hex=stroke_hex,
                pill_fill=pill_fill,
                pill_stroke=pill_stroke,
                size_pt=size_pt,
                draw_left_riser=not shared_left,
                draw_right_riser=True,
            )
            all_children.extend(segs_children)
            xs.extend([b.x, b.x2])
            ys.extend([b.y, b.y2])
            prev_tk = tk
        outer = FramePt(min(xs), min(ys), max(2.0, max(xs) - min(xs)), max(2.0, max(ys) - min(ys)))
        return group(f"{ctx.node_prefix}.cagr_{idx}", outer, all_children)

    a0, a1, fk, tk = _resolve_anchor_endpoints(spec, ctx)
    x0, y0 = a0[0], a0[1]
    x1, y1 = a1[0], a1[1]
    excl = {k for k in (fk, tk) if k}
    delta_h = _compute_sloped_cagr_lift(x0, y0, x1, y1, default_lift, ctx, excl)
    if _chain_y0_override is not None:
        # Preserve slope while pinning start elevation to preceding chained riser
        delta_h = max(delta_h, y0 - _chain_y0_override)
    Y0 = y0 - delta_h
    Y1 = y1 - delta_h
    label = str(spec.get("label", ""))

    children, outer = _build_sloped_cagr_segment(
        f"{ctx.node_prefix}.cagr_{idx}",
        x0,
        y0,
        x1,
        y1,
        Y0,
        Y1,
        label,
        ctx,
        stroke_hex=stroke_hex,
        pill_fill=pill_fill,
        pill_stroke=pill_stroke,
        size_pt=size_pt,
        draw_left_riser=not _skip_left_riser,
        draw_right_riser=True,
    )
    return group(f"{ctx.node_prefix}.cagr_{idx}", outer, children)


def _build_vertical_diff_arrow(
    spec: Mapping[str, Any],
    ctx: AnnotationContext,
    idx: int,
    *,
    tag: str,
) -> SceneNode:
    """Shared vertical variance rail used by ``total_diff_arrow`` & ``level_diff_arrow``."""
    target = spec.get("target") if isinstance(spec.get("target"), Mapping) else {}
    a0, a1, _fk, _tk = _resolve_anchor_endpoints(spec, ctx)
    x0_r, y0 = a0[4], a0[1]
    x1_r, y1 = a1[4], a1[1]

    rail_spec = target.get("rail_x", spec.get("rail_x", "auto"))
    if isinstance(rail_spec, (int, float)):
        rail_x = float(rail_spec)
    else:
        # Place rail in the clean right gutter outside all bars/columns so it
        # never lands inside intermediate columns (e.g. Marimekko col 0 -> col 1).
        rail_x = max(x0_r, x1_r, ctx.plot_frame.x2) + 12.0

    stroke_hex = str(spec.get("color_hex") or ctx.profile.primary_ink_hex)
    proj_hex = str(spec.get("projection_hex") or "#64748B")
    pill_fill = str(spec.get("pill_fill") or "#FFFFFF")
    pill_stroke = str(spec.get("pill_stroke") or stroke_hex)
    size_pt = float(spec.get("size_pt", 8.5))
    label = str(spec.get("label", ""))

    # When an anchor sits far left of the gutter rail (separated by intermediate
    # columns/bars), draw a clean local reference tick at the rail rather than
    # slicing a horizontal line across intermediate bars and data labels.
    proj_from_x = (x0_r + 1.0) if (rail_x - x0_r) <= 24.0 else (rail_x - 8.0)
    proj_to_x = (x1_r + 1.0) if (rail_x - x1_r) <= 24.0 else (rail_x - 8.0)

    prefix = f"{ctx.node_prefix}.{tag}_{idx}"
    children: list[SceneNode] = [
        _line_node(
            f"{prefix}.proj_from",
            proj_from_x,
            y0,
            rail_x + 3.0,
            y0,
            stroke_hex=proj_hex,
            stroke_width_pt=0.5,
            dash="solid",
        ),
        _line_node(
            f"{prefix}.proj_to",
            proj_to_x,
            y1,
            rail_x + 3.0,
            y1,
            stroke_hex=proj_hex,
            stroke_width_pt=0.5,
            dash="solid",
        ),
        _line_node(
            f"{prefix}.arrow",
            rail_x,
            y0,
            rail_x,
            y1,
            stroke_hex=stroke_hex,
            stroke_width_pt=0.85,
            dash="solid",
            arrow_end="triangle",
        ),
    ]

    min_x = min(proj_from_x, proj_to_x, rail_x)
    max_x = max(proj_from_x, proj_to_x, rail_x + 3.0)
    min_y = min(y0, y1)
    max_y = max(y0, y1)

    if label:
        atlas = ctx.font_atlas()
        pill_w = max(34.0, atlas.measure(label, size_pt, bold=True) + 12.0)
        pill_h = 15.0
        mid_y = (y0 + y1) / 2.0
        # Always offset the pill cleanly to the right of the vertical rail with
        # a short leader tick so label text never overlaps the vertical shaft.
        px = rail_x + 6.0
        py = mid_y - pill_h / 2.0
        children.append(
            _line_node(
                f"{prefix}.tick",
                rail_x,
                mid_y,
                px,
                mid_y,
                stroke_hex=stroke_hex,
                stroke_width_pt=0.6,
                dash="solid",
            )
        )

        pill_frame = FramePt(px, py, pill_w, pill_h)
        r_pt, r_adj = _safe_pill_radius(pill_w, pill_h)
        ink, _ = best_foreground(pill_fill)
        children.append(
            round_tile(
                f"{prefix}.pill",
                pill_frame,
                fill_hex=pill_fill,
                corner_radius_pt=r_pt,
                ooxml_round_adj=r_adj,
                stroke_hex=pill_stroke,
                stroke_width_pt=0.75,
            )
        )
        children.append(
            textbox(
                f"{prefix}.label",
                pill_frame,
                text=label,
                size_pt=size_pt,
                color_hex=ink,
                latin_font=ctx.profile.fonts.body_latin_primary,
                ea_font=ctx.profile.fonts.body_ea_primary,
                bold=True,
                align="CENTER",
                valign="MIDDLE",
                word_wrap=False,
            )
        )
        min_x = min(min_x, pill_frame.x)
        max_x = max(max_x, pill_frame.x2)
        min_y = min(min_y, pill_frame.y)
        max_y = max(max_y, pill_frame.y2)

    outer = FramePt(min_x, min_y, max(2.0, max_x - min_x), max(2.0, max_y - min_y))
    return group(prefix, outer, children)


def build_total_diff_arrow(spec: Mapping[str, Any], ctx: AnnotationContext, idx: int = 0) -> SceneNode:
    """Bar-to-bar total variance bridge with projection guides and masked delta pill."""
    return _build_vertical_diff_arrow(spec, ctx, idx, tag="total_diff")


def build_level_diff_arrow(spec: Mapping[str, Any], ctx: AnnotationContext, idx: int = 0) -> SceneNode:
    """Intra-stack segment-to-segment variance bridge (``colA:segK`` -> ``colB:segK``)."""
    return _build_vertical_diff_arrow(spec, ctx, idx, tag="level_diff")


def build_avg_value_pointer(spec: Mapping[str, Any], ctx: AnnotationContext, idx: int = 0) -> SceneNode:
    """Weighted-average / hurdle line with 5.5pt filled inward triangle pointer (``◀ Ø``)."""
    f = ctx.plot_frame
    target = spec.get("target") if isinstance(spec.get("target"), Mapping) else {}
    axis = str(target.get("axis", spec.get("axis", "y"))).strip().lower()
    raw_val = target.get("value", spec.get("value", 0.5))
    dash = str(spec.get("style", spec.get("dash", "dashed")))
    color = str(spec.get("color_hex") or ctx.profile.primary_ink_hex)
    size_pt = float(spec.get("size_pt", 8.5))
    label = str(spec.get("label") or f"Ø {float(raw_val):g}")
    atlas = ctx.font_atlas()
    tw = max(32.0, atlas.measure(label, size_pt, bold=True) + 6.0)
    tri_sz = 5.5

    prefix = f"{ctx.node_prefix}.avg_ptr_{idx}"
    children: list[SceneNode] = []

    if axis == "x":
        x_pt = _clamp(float(spec["x_pt"]) if "x_pt" in spec else ctx.map_x(raw_val), f.x, f.x2)
        children.append(
            _line_node(
                f"{prefix}.rule",
                x_pt,
                f.y,
                x_pt,
                f.y2,
                stroke_hex=color,
                stroke_width_pt=0.65,
                dash=dash,
            )
        )
        tri_frame = FramePt(x_pt - tri_sz / 2.0, f.y - tri_sz, tri_sz, tri_sz)
        children.append(
            bezier_path(
                f"{prefix}.pointer",
                tri_frame,
                [
                    PathCommand("M", [tri_sz / 2.0, tri_sz]),
                    PathCommand("L", [0.0, 0.0]),
                    PathCommand("L", [tri_sz, 0.0]),
                    PathCommand("Z", []),
                ],
                stroke_hex=None,
                stroke_width_pt=0.0,
                fill_hex=color,
            )
        )
        lbl_frame = FramePt(x_pt - tw / 2.0, f.y - tri_sz - 14.0, tw, 13.0)
        children.append(
            textbox(
                f"{prefix}.label",
                lbl_frame,
                text=label,
                size_pt=size_pt,
                color_hex=color,
                latin_font=ctx.profile.fonts.body_latin_primary,
                ea_font=ctx.profile.fonts.body_ea_primary,
                bold=True,
                align="CENTER",
                valign="BOTTOM",
                word_wrap=False,
            )
        )
        outer = FramePt(
            min(f.x, lbl_frame.x),
            min(f.y, lbl_frame.y),
            max(f.x2, lbl_frame.x2) - min(f.x, lbl_frame.x),
            f.y2 - min(f.y, lbl_frame.y),
        )
        return group(prefix, outer, children)

    # Default: horizontal average line with right-margin inward triangle pointer ◀
    y_pt = _clamp(float(spec["y_pt"]) if "y_pt" in spec else ctx.map_y(raw_val), f.y, f.y2)
    children.append(
        _line_node(
            f"{prefix}.rule",
            f.x,
            y_pt,
            f.x2,
            y_pt,
            stroke_hex=color,
            stroke_width_pt=0.65,
            dash=dash,
        )
    )
    tri_frame = FramePt(f.x2, y_pt - tri_sz / 2.0, tri_sz, tri_sz)
    children.append(
        bezier_path(
            f"{prefix}.pointer",
            tri_frame,
            [
                PathCommand("M", [0.0, tri_sz / 2.0]),
                PathCommand("L", [tri_sz, 0.0]),
                PathCommand("L", [tri_sz, tri_sz]),
                PathCommand("Z", []),
            ],
            stroke_hex=None,
            stroke_width_pt=0.0,
            fill_hex=color,
        )
    )
    lbl_frame = FramePt(f.x2 + 8.0, y_pt - 7.0, tw, 14.0)
    children.append(
        textbox(
            f"{prefix}.label",
            lbl_frame,
            text=label,
            size_pt=size_pt,
            color_hex=color,
            latin_font=ctx.profile.fonts.body_latin_primary,
            ea_font=ctx.profile.fonts.body_ea_primary,
            bold=True,
            align="LEFT",
            valign="MIDDLE",
            word_wrap=False,
        )
    )
    outer = FramePt(
        f.x,
        min(y_pt - 7.0, f.y),
        lbl_frame.x2 - f.x,
        max(14.0, max(y_pt + 7.0, f.y2) - min(y_pt - 7.0, f.y)),
    )
    return group(prefix, outer, children)


def build_axis_break(spec: Mapping[str, Any], ctx: AnnotationContext, idx: int = 0) -> SceneNode:
    """``//`` scale-discontinuity parallel slash mask + Lie-Factor exemption flag."""
    f = ctx.plot_frame
    target = spec.get("target") if isinstance(spec.get("target"), Mapping) else {}
    axis = str(target.get("axis", spec.get("axis", "y"))).strip().lower()
    key = target.get("key", spec.get("key"))
    y_ratio = _clamp(float(target.get("y_ratio", spec.get("y_ratio", 0.18))), 0.05, 0.95)
    color = str(spec.get("color_hex") or ctx.profile.primary_ink_hex)
    mask_fill = str(spec.get("mask_fill_hex") or ctx.profile.canvas_ground_hex or "#FFFFFF")

    anc = ctx.lookup_anchor(key) if key is not None else None
    is_horizontal_bar = False
    if axis == "bar" or anc is not None:
        if anc is not None:
            _xc, y_top, y_bot, xl, xr = anc
            bar_w = max(2.0, xr - xl)
            bar_h = max(8.0, y_bot - y_top)
            is_horizontal_bar = bar_w > bar_h * 1.5
            yc = y_bot - y_ratio * bar_h
            span_l, span_r = xl, xr
        else:
            xc = ctx.map_x(target.get("x", spec.get("x", 0.5)))
            bar_h = max(16.0, f.h * 0.4)
            yc = f.y2 - y_ratio * f.h
            span_l, span_r = xc - 14.0, xc + 14.0
        # Register scale-break exemption on the target mark's data_metric
        mark_node = ctx.lookup_mark_node(key) if key is not None else None
        if mark_node is not None and mark_node.data_metric is not None:
            mark_node.data_metric["axis_break"] = True
            mark_node.data_metric["exempt_reason"] = "axis_break"
    else:
        bar_h = max(24.0, f.h)
        yc = f.y2 - y_ratio * f.h
        span_l, span_r = f.x - 3.5, f.x + 3.5
        # Y-axis scale discontinuity applies to all height-scaled bars on this axis
        if ctx.mark_nodes:
            for mark_node in ctx.mark_nodes.values():
                if mark_node.data_metric is not None:
                    mark_node.data_metric["axis_break"] = True
                    mark_node.data_metric["exempt_reason"] = "axis_break"

    extend = 3.5
    angle_rad = math.radians(22.0)
    if is_horizontal_bar and anc is not None:
        # Horizontal bar (e.g. B4 bar-table-combo): draw a vertical-slanted //
        # break cutting cleanly across the bar's height at x_ratio so it never
        # extends past the bar's right tip into the adjacent value label.
        _xc, y_top, y_bot, xl, xr = anc
        x_ratio = _clamp(
            float(target.get("x_ratio", spec.get("x_ratio", target.get("y_ratio", spec.get("y_ratio", 0.50))))),
            0.15,
            0.82,
        )
        xc_brk = xl + x_ratio * (xr - xl)
        y_t = y_top - 3.0
        y_b = y_bot + 3.0
        h_span = max(8.0, y_b - y_t)
        gap_h = 4.5 / math.cos(angle_rad)
        half_gap = gap_h / 2.0
        half_run = min(h_span * math.tan(angle_rad) / 2.0, max(2.5, (xr - xl) * 0.12))
        x_t_mid = xc_brk + half_run
        x_b_mid = xc_brk - half_run
        p_tl = (x_t_mid - half_gap, y_t)
        p_tr = (x_t_mid + half_gap, y_t)
        p_br = (x_b_mid + half_gap, y_b)
        p_bl = (x_b_mid - half_gap, y_b)
    else:
        x_l = span_l - extend
        x_r = span_r + extend
        w = max(8.0, x_r - x_l)
        # 4.5pt perpendicular white band rotated -22° (rising left -> right)
        gap_v = 4.5 / math.cos(angle_rad)
        half_gap = gap_v / 2.0
        half_rise = min(w * math.tan(angle_rad) / 2.0, max(3.0, bar_h * 0.30))

        y_l_mid = yc + half_rise
        y_r_mid = yc - half_rise

        p_tl = (x_l, y_l_mid - half_gap)
        p_tr = (x_r, y_r_mid - half_gap)
        p_br = (x_r, y_r_mid + half_gap)
        p_bl = (x_l, y_l_mid + half_gap)

    min_x = min(p_tl[0], p_tr[0], p_br[0], p_bl[0])
    max_x = max(p_tl[0], p_tr[0], p_br[0], p_bl[0])
    min_y = min(p_tl[1], p_tr[1], p_br[1], p_bl[1])
    max_y = max(p_tl[1], p_tr[1], p_br[1], p_bl[1])
    outer = FramePt(min_x, min_y, max(2.0, max_x - min_x), max(2.0, max_y - min_y))

    prefix = f"{ctx.node_prefix}.axis_break_{idx}"
    mask = bezier_path(
        f"{prefix}.mask",
        outer,
        [
            PathCommand("M", [p_tl[0] - min_x, p_tl[1] - min_y]),
            PathCommand("L", [p_tr[0] - min_x, p_tr[1] - min_y]),
            PathCommand("L", [p_br[0] - min_x, p_br[1] - min_y]),
            PathCommand("L", [p_bl[0] - min_x, p_bl[1] - min_y]),
            PathCommand("Z", []),
        ],
        stroke_hex=None,
        stroke_width_pt=0.0,
        fill_hex=mask_fill,
    )
    if is_horizontal_bar and anc is not None:
        top_stroke = _line_node(
            f"{prefix}.slash_top",
            p_bl[0],
            p_bl[1],
            p_tl[0],
            p_tl[1],
            stroke_hex=color,
            stroke_width_pt=0.85,
            dash="solid",
        )
        bot_stroke = _line_node(
            f"{prefix}.slash_bottom",
            p_br[0],
            p_br[1],
            p_tr[0],
            p_tr[1],
            stroke_hex=color,
            stroke_width_pt=0.85,
            dash="solid",
        )
    else:
        top_stroke = _line_node(
            f"{prefix}.slash_top",
            p_tl[0],
            p_tl[1],
            p_tr[0],
            p_tr[1],
            stroke_hex=color,
            stroke_width_pt=0.85,
            dash="solid",
        )
        bot_stroke = _line_node(
            f"{prefix}.slash_bottom",
            p_bl[0],
            p_bl[1],
            p_br[0],
            p_br[1],
            stroke_hex=color,
            stroke_width_pt=0.85,
            dash="solid",
        )
    return group(prefix, outer, [mask, top_stroke, bot_stroke])


_DISPATCH: dict[str, Callable[[Mapping[str, Any], AnnotationContext, int], SceneNode]] = {
    "liney": build_line_y,
    "line_y": build_line_y,
    "linex": build_line_x,
    "line_x": build_line_x,
    "rangex": build_range_x,
    "range_x": build_range_x,
    "rangey": build_range_y,
    "range_y": build_range_y,
    "connector_bridge": build_connector_bridge,
    "connector": build_connector_bridge,
    "point_callout": build_point_callout,
    "callout": build_point_callout,
    "span_bracket": build_span_bracket,
    "bracket": build_span_bracket,
    "sloped_cagr_arrow": build_sloped_cagr_arrow,
    "sloped_cagr": build_sloped_cagr_arrow,
    "cagr_arrow": build_sloped_cagr_arrow,
    "total_diff_arrow": build_total_diff_arrow,
    "total_diff": build_total_diff_arrow,
    "variance_arrow": build_total_diff_arrow,
    "level_diff_arrow": build_level_diff_arrow,
    "level_diff": build_level_diff_arrow,
    "segment_diff_arrow": build_level_diff_arrow,
    "avg_value_pointer": build_avg_value_pointer,
    "avg_pointer": build_avg_value_pointer,
    "average_line": build_avg_value_pointer,
    "avg_line": build_avg_value_pointer,
    "axis_break": build_axis_break,
    "scale_break": build_axis_break,
    "bar_break": build_axis_break,
}


def _norm_ann_type(spec: Mapping[str, Any]) -> str:
    return str(spec.get("type") or spec.get("kind") or "").strip().lower().replace("-", "_")


def split_annotation_layers(
    annotations: Sequence[Mapping[str, Any]] | None,
) -> tuple[list[tuple[int, Mapping[str, Any]]], list[tuple[int, Mapping[str, Any]]]]:
    """Partition annotations into ``(underlay, overlay)`` keeping original indices."""
    underlay: list[tuple[int, Mapping[str, Any]]] = []
    overlay: list[tuple[int, Mapping[str, Any]]] = []
    for idx, spec in enumerate(annotations or []):
        raw_type = _norm_ann_type(spec)
        if raw_type in UNDERLAY_ANNOTATION_TYPES:
            underlay.append((idx, spec))
        else:
            overlay.append((idx, spec))
    return underlay, overlay


def render_annotations(
    annotations: Sequence[Mapping[str, Any]] | None,
    ctx: AnnotationContext,
    *,
    layer: str = "all",
) -> list[SceneNode]:
    """Compile a declarative ``annotations[]`` array into SceneNodes.

    ``layer`` selects ``"underlay"`` (``rangeX``/``rangeY``), ``"overlay"``
    (all foreground lines, callouts, bridges, and analytical precision marks),
    or ``"all"`` (default).  Consecutive ``sloped_cagr_arrow`` specs sharing an
    interior period (``prev.to_key == curr.from_key``) automatically share one
    vertical mid-riser and align elevation continuously.
    """
    if not annotations:
        return []
    layer_norm = layer.strip().lower()
    if layer_norm not in ("all", "underlay", "overlay"):
        raise ValueError(f"Unsupported annotation layer {layer!r}; expected 'all', 'underlay', or 'overlay'")

    indexed: list[tuple[int, Mapping[str, Any]]]
    if layer_norm == "all":
        indexed = list(enumerate(annotations))
    else:
        under, over = split_annotation_layers(annotations)
        indexed = under if layer_norm == "underlay" else over

    nodes: list[SceneNode] = []
    prev_cagr_to_key: str | None = None
    prev_cagr_end_y: float | None = None

    for idx, spec in indexed:
        raw_type = _norm_ann_type(spec)
        builder = _DISPATCH.get(raw_type)
        if builder is None:
            supported = ", ".join(
                (
                    "lineY",
                    "lineX",
                    "rangeX",
                    "rangeY",
                    "connector_bridge",
                    "point_callout",
                    "span_bracket",
                    "sloped_cagr_arrow",
                    "total_diff_arrow",
                    "level_diff_arrow",
                    "avg_value_pointer",
                    "axis_break",
                )
            )
            raise ValueError(
                f"Unknown annotation type {raw_type!r}; supported: [{supported}]"
            )
        if builder is build_sloped_cagr_arrow and not (spec.get("segments") or spec.get("chain")):
            a0, a1, fk, tk = _resolve_anchor_endpoints(spec, ctx)
            chained = (
                prev_cagr_to_key is not None
                and fk is not None
                and prev_cagr_to_key.strip().lower() == fk.strip().lower()
            )
            target = spec.get("target") if isinstance(spec.get("target"), Mapping) else {}
            lift = float(target.get("lift_pt", spec.get("lift_pt", 22.0)))
            excl = {k for k in (fk, tk) if k}
            dh = _compute_sloped_cagr_lift(a0[0], a0[1], a1[0], a1[1], lift, ctx, excl)
            if chained and prev_cagr_end_y is not None:
                dh = max(dh, a0[1] - prev_cagr_end_y)
            node = build_sloped_cagr_arrow(
                spec,
                ctx,
                idx,
                _chain_y0_override=(prev_cagr_end_y if chained else None),
                _skip_left_riser=chained,
            )
            nodes.append(node)
            prev_cagr_to_key = tk
            prev_cagr_end_y = a1[1] - dh
        else:
            nodes.append(builder(spec, ctx, idx))
            prev_cagr_to_key = None
            prev_cagr_end_y = None
    return nodes
