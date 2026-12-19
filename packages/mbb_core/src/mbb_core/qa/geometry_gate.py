"""Gate 2 · Deterministic Geometry, Density & 25-Rule Anti-Slop Gate.

Checks operate purely on the canonical ``Scene-Graph IR`` (dataclasses or
JSON dicts) and optional local OOXML package XML.  They are deterministic,
local-only and never use an LLM:

* Canvas / frame overflow
* 2D bounding-box collisions across text labels, data marks, and hairline rules
* Quantitative Lie-Factor integrity (``|LF - 1| <= 0.05``) for linear bars and
  square-root area/bubble encodings
* 20×20 occupancy grid anti-empty-belly / vertical center-of-gravity detector
* 25-rule deterministic AI-Slop detector covering focal-hue restraint, card
  nesting, shadows/3D/glow/gradients, emoji, OOXML hygiene, typography limits,
  rubber table rows, and other documented slop signatures.
"""

from __future__ import annotations

import colorsys
import math
import re
import unicodedata
import zipfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Mapping, NamedTuple, Sequence

from .epistemic_gate import GateIssue, GateResult

__all__ = [
    "SlopRule",
    "SLOP_RULES",
    "SLOP_RULE_IDS",
    "AI_SLOP_RULES",
    "DEFAULT_CANVAS",
    "CONTENT_TOP_PT",
    "CONTENT_BOTTOM_PT",
    "compute_lie_factor",
    "compute_encoding_lie_factor",
    "check_frame_overflow",
    "check_collisions",
    "check_lie_factor",
    "check_data_metric_lie_factor",
    "check_text_box_overflow",
    "measure_text_node_height",
    "check_reading_deck_density",
    "check_peer_font_harmony",
    "build_occupancy_grid",
    "analyze_occupancy",
    "check_empty_belly",
    "check_ai_slop",
    "detect_ai_slop",
    "check_slop",
    "detect_slop",
    "lie_factor",
    "validate_lie_factor",
    "verify_lie_factor",
    "compute_occupancy_grid",
    "empty_belly_check",
    "run_geometry_gate",
    "run_gate2",
    "gate2",
    "geometry_gate",
    "GeometryGate",
]

DEFAULT_CANVAS: dict[str, Any] = {
    "aspect_ratio": "16:9",
    "width_pt": 960.0,
    "height_pt": 540.0,
    "ground_hex": "#FFFFFF",
}
CONTENT_TOP_PT = 1.45 * 72.0
CONTENT_BOTTOM_PT = 6.85 * 72.0
DEFAULT_LIE_TOLERANCE = 0.05
DATA_METRIC_LIE_TOLERANCE = 0.02
DENSITY_MIN_CJK = 300
DENSITY_MAX_CJK = 650
DENSITY_MIN_DATA_MARKS = 15
DEFAULT_GRID_SIZE = 20


class SlopRule(NamedTuple):
    id: str
    name: str
    description: str


SLOP_RULES: tuple[SlopRule, ...] = (
    SlopRule("SLOP-01", "MULTIPLE_FOCAL_ACCENT_HUES", "More than one high-saturation focal accent hue on a slide (semantic variance colors excluded)."),
    SlopRule("SLOP-02", "NESTED_CARD_BORDERS_DEPTH", "Nested bordered card-in-card containers deeper than 2 levels."),
    SlopRule("SLOP-03", "LEFT_STRIPE_ROUNDED_CARD", "Left-stripe accent bar attached to a rounded card (border-left: 4px pattern)."),
    SlopRule("SLOP-04", "DROP_SHADOW", "Drop shadow or inner shadow effect on shapes/theme (outerShdw/innerShdw)."),
    SlopRule("SLOP-05", "THREE_D_CHART", "3D chart enum/view (view3D/chart3D/3D bar/cone/cylinder/pyramid)."),
    SlopRule("SLOP-06", "GLOW_HALO", "Glow halo effect on shapes/text."),
    SlopRule("SLOP-07", "GRADIENT_TEXT", "Decorative gradient fill applied to text runs."),
    SlopRule("SLOP-08", "EMOJI_FUNCTIONAL_ICON", "Emoji pictographs used as functional icons or labels."),
    SlopRule("SLOP-09", "RAW_CONNECTOR_CXNSP", "Raw PowerPoint <p:cxnSp> connector element emitted instead of flat shapes."),
    SlopRule("SLOP-10", "PREFIXED_CONTENT_TYPES_NS0", "Prefixed <ns0:Types> namespace in [Content_Types].xml."),
    SlopRule("SLOP-11", "CJK_FAUX_ITALIC", "Italic attribute enabled on a CJK text run."),
    SlopRule("SLOP-12", "RUBBER_STRETCHED_TABLE_ROWS", "Table row height > 0.75in for <=2-line cells."),
    SlopRule("SLOP-13", "PILL_SHAPED_CARD", "Pill-shaped rounded card with corner radius beyond micro-rounded 2.5-4pt discipline."),
    SlopRule("SLOP-14", "BOXED_CHART_FRAME", "Heavy outer border/box around a chart or exhibit frame."),
    SlopRule("SLOP-15", "HEAVY_VERTICAL_GRIDLINES", "More than two vertical gridline rules inside a chart/content area."),
    SlopRule("SLOP-16", "RAINBOW_CATEGORY_PALETTE", "Five or more distinct chromatic hue families on a single slide."),
    SlopRule("SLOP-17", "DECORATIVE_GRADIENT_FILL", "Decorative gradient fill on a shape or background rather than flat tonal fills."),
    SlopRule("SLOP-18", "THREE_D_SHAPE_BEVEL", "3D shape bevel/scene effect (sp3d/bevelT/bevelB/scene3d)."),
    SlopRule("SLOP-19", "SHAPE_STYLE_LEAK", "PowerPoint <p:style> or theme style reference leaking onto a flat shape."),
    SlopRule("SLOP-20", "EXCESSIVE_FONT_FAMILIES", "More than four distinct font families on one slide."),
    SlopRule("SLOP-21", "TOO_MANY_FONT_SIZES", "More than eight distinct font sizes on one slide."),
    SlopRule("SLOP-22", "WALL_OF_BULLETS", "More than seven paragraphs/bullets packed into one text box."),
    SlopRule("SLOP-23", "BANNED_KAI_FONT", "KaiTi / 楷体 font used in display or body typography."),
    SlopRule("SLOP-24", "TITLE_TOO_LONG", "Action title exceeds 2 lines (<=36 CJK characters or <=22 English words)."),
    SlopRule("SLOP-25", "FULL_BLEED_SATURATED_BACKGROUND", "Saturated high-chroma full-bleed background covering the slide."),
)
SLOP_RULE_IDS: tuple[str, ...] = tuple(rule.id for rule in SLOP_RULES)
AI_SLOP_RULES = SLOP_RULES

_EMOJI_RE = re.compile(
    "["
    "\U0001F1E6-\U0001F1FF"
    "\U0001F300-\U0001FAFF"
    "\U0001F900-\U0001F9FF"
    "\u2728\u26A1\u26D4\u2705\u274C\u2B50\u2B55"
    "]"
)
_CJK_RANGE_RE = re.compile(r"[\u2e80-\u2eff\u3000-\u303f\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff01-\uff60]")
_CHROME_NAME_TOKENS = (
    "header",
    "footer",
    "chrome",
    "background",
    "bg",
    "ground",
    "paper",
    "breadcrumb",
    "kicker",
    "page_num",
    "pagenum",
    "slide_num",
    "slidenum",
    "source_line",
    "footnote",
)
_BACKGROUND_CONTAINER_TOKENS = (
    "background",
    "bg",
    "ground",
    "canvas",
    "paper",
    "surface",
    "card",
    "panel",
    "tile",
    "container",
    "sidebar",
    "banner",
    "band",
    "block_bg",
    "backdrop",
)
_BADGE_CONTAINER_TOKENS = ("badge", "chip", "pill", "marker", "node", "circle", "dot", "tile", "card", "button")
_SEMANTIC_NAME_TOKENS = (
    "positive",
    "negative",
    "semantic",
    "variance",
    "delta",
    "gain",
    "loss",
    "increase",
    "decrease",
    "up",
    "down",
    "pos",
    "neg",
)
_SKIP_EXHIBIT_CHROME_Y = (CONTENT_TOP_PT, CONTENT_BOTTOM_PT)


# ---------------------------------------------------------------------------
# Generic accessors / normalization
# ---------------------------------------------------------------------------


def _as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if hasattr(value, "to_dict") and callable(value.to_dict):
        return value.to_dict()
    if hasattr(value, "__dataclass_fields__"):
        from dataclasses import asdict

        return asdict(value)
    return {}


def _normalize_canvas(canvas: Any) -> dict[str, Any]:
    data = _as_dict(canvas) if canvas is not None else {}
    if not data:
        data = dict(DEFAULT_CANVAS)
    else:
        data = dict(DEFAULT_CANVAS) | data
    return {
        "aspect_ratio": data.get("aspect_ratio", "16:9"),
        "width_pt": float(data.get("width_pt", 960.0)),
        "height_pt": float(data.get("height_pt", 540.0)),
        "ground_hex": data.get("ground_hex", "#FFFFFF"),
    }


def _normalize_slides_canvas(target: Any) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any] | None]:
    data = _as_dict(target)
    if not data:
        return [], dict(DEFAULT_CANVAS), None
    if "slides" in data and isinstance(data["slides"], list):
        canvas = _normalize_canvas(data.get("canvas"))
        slides = [_as_dict(slide) for slide in data["slides"]]
        return slides, canvas, data
    if "nodes" in data or "slide_id" in data:
        canvas = _normalize_canvas(data.get("canvas"))
        return [data], canvas, None
    return [], dict(DEFAULT_CANVAS), data


def _node_frame(node: Mapping[str, Any]) -> tuple[float, float, float, float]:
    frame = node.get("frame")
    if isinstance(frame, dict):
        x, y, w, h = (
            float(frame.get("x", 0.0)),
            float(frame.get("y", 0.0)),
            float(frame.get("w", 0.0)),
            float(frame.get("h", 0.0)),
        )
    elif isinstance(frame, (list, tuple)) and len(frame) >= 4:
        x, y, w, h = (float(v) for v in frame[:4])
    else:
        x, y, w, h = (
            float(node.get("x", 0.0)),
            float(node.get("y", 0.0)),
            float(node.get("w", node.get("width", 0.0))),
            float(node.get("h", node.get("height", 0.0))),
        )
    angle = _node_rotation_deg(node)
    if abs(angle) < 1e-9:
        return (x, y, w, h)
    # Visual axis-aligned bounding box for rotated nodes (rotation_deg is
    # clockwise degrees around the frame center; 90deg swaps width/height).
    theta = math.radians(angle)
    cos_t = abs(math.cos(theta))
    sin_t = abs(math.sin(theta))
    if abs(sin_t) < 1e-9:
        if cos_t >= 0.999999:
            return (x, y, w, h)
    visual_w = w * cos_t + h * sin_t
    visual_h = w * sin_t + h * cos_t
    cx = x + w / 2.0
    cy = y + h / 2.0
    return (cx - visual_w / 2.0, cy - visual_h / 2.0, visual_w, visual_h)


def _node_rotation_deg(node: Mapping[str, Any]) -> float:
    value: Any = None
    if isinstance(node, Mapping):
        value = node.get("rotation_deg")
    if value is None:
        value = getattr(node, "rotation_deg", 0.0)
    try:
        angle = float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0
    return angle % 360.0


def _walk_nodes(
    nodes: Sequence[Any] | None,
    depth: int = 0,
    parent: dict[str, Any] | None = None,
) -> Iterable[tuple[dict[str, Any], int, dict[str, Any] | None]]:
    if not nodes:
        return
    for raw in nodes:
        node = _as_dict(raw)
        if not node:
            continue
        yield node, depth, parent
        children = node.get("children")
        if isinstance(children, list):
            yield from _walk_nodes(children, depth + 1, node)


def _node_all_text(node: Mapping[str, Any]) -> str:
    parts: list[str] = []
    paragraphs = node.get("paragraphs")
    if isinstance(paragraphs, list):
        for para in paragraphs:
            if not isinstance(para, dict):
                continue
            runs = para.get("runs") or []
            text = "".join(
                str(run.get("text", "")) for run in runs if isinstance(run, dict)
            )
            parts.append(text)
    if node.get("text") and not parts:
        parts.append(str(node.get("text")))
    return "\n".join(parts)


def _is_text_node(node: Mapping[str, Any]) -> bool:
    return node.get("kind") == "textbox" or (
        bool(node.get("paragraphs")) and bool(_node_all_text(node).strip())
    )


@lru_cache(maxsize=8)
def _font_atlas_for(latin_font: str = "Arial", ea_font: str = "PingFang SC") -> Any | None:
    try:
        from ..tokens.font_atlas import FontAtlas

        return FontAtlas(latin_font, ea_font)
    except Exception:
        return None


def _measure_text_width(text: str, size_pt: float, bold: bool, atlas: Any | None) -> float:
    if not text:
        return 0.0
    if atlas is not None:
        try:
            return float(atlas.measure(text, size_pt, bold=bold))
        except TypeError:
            try:
                return float(atlas.measure(text, size_pt))
            except Exception:
                pass
        except Exception:
            pass
    # Deterministic fallback when no host font is resolvable.
    return sum(
        size_pt * (1.0 if _is_cjk(ch) else 0.56)
        for ch in text
    )


_LATIN_WORD_RE = re.compile(r"[A-Za-z0-9$€¥%+.,\-–/]+")
_NO_LINE_START = frozenset("。、，；：？！）」』】〉》］｝〉〕〙％%…—～・,.;:?!)]}")
_NO_LINE_END = frozenset("（「『【〈《［｛〔〘¥$€£([{")


def _paragraph_units(paragraph: Mapping[str, Any]) -> list[dict[str, Any]]:
    units: list[dict[str, Any]] = []
    for run in paragraph.get("runs") or []:
        if not isinstance(run, Mapping):
            continue
        text = str(run.get("text", ""))
        if not text:
            continue
        size = float(run.get("size_pt", 10.0) or 10.0)
        bold = bool(run.get("bold", False))
        latin_font = str(run.get("latin_font") or "Arial")
        ea_font = str(run.get("ea_font") or "PingFang SC")
        idx = 0
        while idx < len(text):
            ch = text[idx]
            if ch == "\n":
                units.append({"text": "\n", "size": size, "bold": bold, "fonts": (latin_font, ea_font)})
                idx += 1
                continue
            if ch.isspace():
                j = idx + 1
                while j < len(text) and text[j].isspace() and text[j] != "\n":
                    j += 1
                units.append(
                    {
                        "text": text[idx:j],
                        "size": size,
                        "bold": bold,
                        "fonts": (latin_font, ea_font),
                        "space": True,
                    }
                )
                idx = j
                continue
            if not _is_cjk(ch):
                match = _LATIN_WORD_RE.match(text, idx)
                if match:
                    units.append(
                        {
                            "text": match.group(0),
                            "size": size,
                            "bold": bold,
                            "fonts": (latin_font, ea_font),
                        }
                    )
                    idx = match.end()
                    continue
            units.append(
                {
                    "text": ch,
                    "size": size,
                    "bold": bold,
                    "fonts": (latin_font, ea_font),
                }
            )
            idx += 1
    return units


def _wrap_paragraph_lines(
    paragraph: Mapping[str, Any],
    max_width_pt: float,
    *,
    word_wrap: bool = True,
    atlases: dict[tuple[str, str], Any | None] | None = None,
) -> tuple[int, float]:
    """Return (wrapped_line_count, max_run_size_pt) using FontAtlas widths."""
    units = _paragraph_units(paragraph)
    if not units:
        return 0, 0.0
    max_size = max(float(unit["size"]) for unit in units if unit["text"] != "\n") if any(
        unit["text"] != "\n" for unit in units
    ) else 0.0
    if not word_wrap or max_width_pt <= 0:
        lines = 1
        for unit in units:
            if unit["text"] == "\n":
                lines += 1
        return lines, max_size

    atlases = atlases if atlases is not None else {}

    def width_of(unit: Mapping[str, Any]) -> float:
        fonts = tuple(unit.get("fonts") or ("Arial", "PingFang SC"))
        atlas = atlases.get(fonts)
        if fonts not in atlases:
            atlas = _font_atlas_for(*fonts)
            atlases[fonts] = atlas
        return _measure_text_width(
            str(unit["text"]), float(unit["size"]), bool(unit.get("bold")), atlas
        )

    lines = 1
    current_width = 0.0
    have_content = False
    last_char = ""
    for unit in units:
        text = str(unit["text"])
        if text == "\n":
            lines += 1
            current_width = 0.0
            have_content = False
            last_char = ""
            continue
        if unit.get("space"):
            if have_content:
                current_width += width_of(unit)
            continue
        token_width = width_of(unit)
        if have_content and current_width + token_width > max_width_pt:
            if text[0] in _NO_LINE_START:
                # Kinsoku: never begin a line with closing punctuation.
                current_width += token_width
                last_char = text[-1]
                continue
            if last_char in _NO_LINE_END:
                # Kinsoku: carry dangling opening punctuation to next line.
                lines += 1
                current_width = token_width
                have_content = True
                last_char = text[-1]
                continue
            lines += 1
            current_width = token_width
            have_content = True
            last_char = text[-1]
            continue
        current_width += token_width
        have_content = True
        last_char = text[-1]
    return lines, max_size


def measure_text_node_height(
    node: Mapping[str, Any],
    *,
    max_width_pt: float | None = None,
    atlases: dict[tuple[str, str], Any | None] | None = None,
) -> dict[str, float | int]:
    """Measure required height of a textbox node using FontAtlas wrapping."""
    node_dict = _as_dict(node) if not isinstance(node, Mapping) else node
    frame = _node_frame(node_dict)
    width = float(max_width_pt if max_width_pt is not None else frame[2])
    word_wrap = bool(node_dict.get("word_wrap", True))
    total_height = 0.0
    total_lines = 0
    line_heights: list[float] = []
    paragraphs = node_dict.get("paragraphs")
    if not isinstance(paragraphs, list) or not paragraphs:
        text = str(node_dict.get("text", ""))
        if not text.strip():
            return {"wrapped_lines": 0, "height_pt": 0.0, "line_height_pt": 0.0}
        paragraphs = [
            {
                "runs": [
                    {
                        "text": text,
                        "size_pt": float(node_dict.get("size_pt", 10.0)),
                        "bold": bool(node_dict.get("bold", False)),
                        "latin_font": str(node_dict.get("latin_font") or "Arial"),
                        "ea_font": str(node_dict.get("ea_font") or "PingFang SC"),
                    }
                ],
                "leading_mult": float(node_dict.get("leading_mult", 1.35)),
                "space_before_pt": 0.0,
            }
        ]
    for paragraph in paragraphs:
        if not isinstance(paragraph, Mapping):
            continue
        line_count, max_size = _wrap_paragraph_lines(
            paragraph,
            width,
            word_wrap=word_wrap,
            atlases=atlases,
        )
        if line_count <= 0:
            continue
        leading = float(paragraph.get("leading_mult", 1.35) or 1.35)
        line_height = max_size * leading
        total_lines += line_count
        total_height += line_count * line_height + float(
            paragraph.get("space_before_pt", 0.0) or 0.0
        )
        line_heights.extend([line_height] * line_count)
    return {
        "wrapped_lines": total_lines,
        "height_pt": round(total_height, 3),
        "line_height_pt": round(max(line_heights) if line_heights else 0.0, 3),
    }


def check_text_box_overflow(
    slide_or_nodes: Any,
    canvas: Any = None,
    *,
    slide_id: str | None = None,
    tolerance_pt: float = 1.5,
) -> list[GateIssue]:
    """Flag textboxes where wrapped_lines * line_height > frame.h + 1.5pt."""
    issues: list[GateIssue] = []
    if isinstance(slide_or_nodes, (list, tuple)):
        nodes: Sequence[Any] = slide_or_nodes
        sid = slide_id or "slide"
    else:
        slide_dict = _as_dict(slide_or_nodes)
        if "slides" in slide_dict and isinstance(slide_dict["slides"], list):
            slide_dict = _as_dict(slide_dict["slides"][0]) if slide_dict["slides"] else {}
        nodes = slide_dict.get("nodes") or []
        sid = slide_id or _slide_id(slide_dict)
    atlases: dict[tuple[str, str], Any | None] = {}
    for node, _depth, _parent in _walk_nodes(nodes):
        if not _is_text_node(node):
            continue
        if not _node_all_text(node).strip():
            continue
        frame = _node_frame(node)
        measured = measure_text_node_height(node, max_width_pt=frame[2], atlases=atlases)
        lines = int(measured["wrapped_lines"])
        needed = float(measured["height_pt"])
        allowed = float(frame[3]) + tolerance_pt
        if needed > allowed + 1e-9:
            name = str(node.get("name", node.get("kind", "textbox")))
            issues.append(
                GateIssue(
                    "TEXT_BOX_OVERFLOW",
                    f"textbox {name!r} needs {needed:.1f}pt height "
                    f"({lines} wrapped line(s) x {measured['line_height_pt']:.1f}pt) "
                    f"but frame provides {frame[3]:.1f}pt (+{tolerance_pt:.1f}pt tolerance)",
                    slide_id=sid,
                    field=name,
                    details={
                        "node": name,
                        "wrapped_lines": lines,
                        "line_height_pt": measured["line_height_pt"],
                        "required_height_pt": needed,
                        "frame_height_pt": round(float(frame[3]), 3),
                        "allowed_height_pt": round(allowed, 3),
                    },
                )
            )
    return issues


def _is_cjk(char: str) -> bool:
    return bool(char) and bool(_CJK_RANGE_RE.match(char))


def _contains_cjk(text: str) -> bool:
    return any(_is_cjk(ch) for ch in text)


def _hex_to_rgb(value: str | None) -> tuple[float, float, float] | None:
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r"#?([0-9A-Fa-f]{6})", value.strip())
    if not match:
        return None
    raw = match.group(1)
    return tuple(int(raw[i : i + 2], 16) / 255.0 for i in (0, 2, 4))  # type: ignore[return-value]


def _hsv(hex_color: str | None) -> tuple[float, float, float] | None:
    rgb = _hex_to_rgb(hex_color)
    if rgb is None:
        return None
    return colorsys.rgb_to_hsv(*rgb)


def _is_high_sat(hex_color: str | None, *, min_sat: float = 0.5, min_val: float = 0.35) -> bool:
    hsv = _hsv(hex_color)
    if hsv is None:
        return False
    _h, s, v = hsv
    return s >= min_sat and v >= min_val


def _is_chromatic(hex_color: str | None) -> bool:
    rgb = _hex_to_rgb(hex_color)
    if rgb is None:
        return False
    _h, s, v = colorsys.rgb_to_hsv(*rgb)
    return s >= 0.35 and v >= 0.25 and (max(rgb) - min(rgb)) >= 0.15


def _hue_family_count(colors: Iterable[str]) -> int:
    hues: list[float] = []
    for color in colors:
        hsv = _hsv(color)
        if hsv is None or hsv[1] < 0.35 or hsv[2] < 0.25:
            continue
        hue = hsv[0] * 360.0
        if not any(min(abs(hue - other), 360.0 - abs(hue - other)) <= 22.0 for other in hues):
            hues.append(hue)
    return len(hues)


def _overlap_rect(
    a: tuple[float, float, float, float], b: tuple[float, float, float, float]
) -> tuple[float, float, float, float]:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ix1, iy1 = max(ax, bx), max(ay, by)
    ix2, iy2 = min(ax + aw, bx + bw), min(ay + ah, by + bh)
    return ix1, iy1, max(0.0, ix2 - ix1), max(0.0, iy2 - iy1)


def _overlap_area(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    _x, _y, iw, ih = _overlap_rect(a, b)
    return iw * ih


def _contains_frame(
    outer: tuple[float, float, float, float],
    inner: tuple[float, float, float, float],
    margin: float = 0.0,
) -> bool:
    ox, oy, ow, oh = outer
    ix, iy, iw, ih = inner
    return (
        ix >= ox + margin
        and iy >= oy + margin
        and ix + iw <= ox + ow - margin
        and iy + ih <= oy + oh - margin
    )


def _name_tokens(name: str) -> set[str]:
    return {tok for tok in re.split(r"[^a-z0-9]+", str(name).lower()) if tok}


def _slide_id(slide: Mapping[str, Any], default: str = "slide") -> str:
    return str(slide.get("slide_id") or slide.get("id") or default)


# ---------------------------------------------------------------------------
# Frame overflow
# ---------------------------------------------------------------------------


def check_frame_overflow(
    slide_or_nodes: Any,
    canvas: Any = None,
    *,
    tolerance_pt: float = 0.01,
    slide_id: str | None = None,
) -> list[GateIssue]:
    """Flag any node frame extending outside the canvas boundary."""
    issues: list[GateIssue] = []
    if isinstance(slide_or_nodes, (list, tuple)):
        nodes: Sequence[Any] = slide_or_nodes
        slide_dict: dict[str, Any] = {}
        resolved_canvas = _normalize_canvas(canvas)
        sid = slide_id or "slide"
    else:
        slide_dict = _as_dict(slide_or_nodes)
        if "slides" in slide_dict and isinstance(slide_dict["slides"], list):
            # Deck-level convenience: handle first slide or callers loop.
            slide_dict = _as_dict(slide_dict["slides"][0]) if slide_dict["slides"] else {}
            resolved_canvas = _normalize_canvas(slide_dict.get("canvas") or canvas)
        else:
            resolved_canvas = _normalize_canvas(canvas or slide_dict.get("canvas"))
        nodes = slide_dict.get("nodes") or []
        sid = slide_id or _slide_id(slide_dict)
    width = resolved_canvas["width_pt"]
    height = resolved_canvas["height_pt"]
    for node, _depth, _parent in _walk_nodes(nodes):
        x, y, w, h = _node_frame(node)
        name = str(node.get("name", node.get("kind", "node")))
        if w < 0 or h < 0:
            issues.append(
                GateIssue(
                    "INVALID_FRAME",
                    f"node {name!r} has negative width/height ({w:.2f}, {h:.2f})",
                    slide_id=sid,
                    details={"node": name, "frame": [x, y, w, h]},
                )
            )
            continue
        overflow = (
            x < -tolerance_pt
            or y < -tolerance_pt
            or x + w > width + tolerance_pt
            or y + h > height + tolerance_pt
        )
        if overflow:
            issues.append(
                GateIssue(
                    "FRAME_OVERFLOW",
                    f"node {name!r} frame exceeds canvas {width:.1f}x{height:.1f}pt: "
                    f"({x:.1f}, {y:.1f}, {w:.1f}, {h:.1f})",
                    slide_id=sid,
                    details={"node": name, "frame": [x, y, w, h], "canvas": [width, height]},
                )
            )
    return issues


# ---------------------------------------------------------------------------
# Collision
# ---------------------------------------------------------------------------


def _is_background_container(
    node: Mapping[str, Any],
    text_nodes: Sequence[Mapping[str, Any]],
    canvas: Mapping[str, Any],
) -> bool:
    kind = str(node.get("kind", ""))
    if kind == "textbox":
        return False
    if kind == "group":
        return True
    tokens = _name_tokens(node.get("name", ""))
    if tokens & set(_BACKGROUND_CONTAINER_TOKENS):
        return True
    x, y, w, h = _node_frame(node)
    canvas_area = canvas["width_pt"] * canvas["height_pt"]
    if w * h >= 0.65 * canvas_area and kind in ("rect", "round_tile"):
        return True
    if kind in ("rect", "round_tile"):
        frame = (x, y, w, h)
        for text_node in text_nodes:
            tx, ty, tw, th = _node_frame(text_node)
            text_frame = (tx, ty, tw, th)
            if tw <= 0 or th <= 0:
                continue
            if _contains_frame(frame, text_frame, margin=0.5) and w * h >= 1.3 * tw * th:
                return True
    return False


def _is_shared_badge_container(
    mark: Mapping[str, Any], text: Mapping[str, Any]
) -> bool:
    mark_tokens = _name_tokens(mark.get("name", ""))
    text_tokens = _name_tokens(text.get("name", ""))
    if mark_tokens & set(_BADGE_CONTAINER_TOKENS):
        return True
    mark_name = str(mark.get("name", ""))
    text_name = str(text.get("name", ""))
    prefix = mark_name.split(".")[0] if "." in mark_name else mark_name
    if prefix and text_name.startswith(prefix) and prefix in mark_name and prefix in text_name:
        if mark_tokens & (text_tokens | set(_BADGE_CONTAINER_TOKENS)):
            return True
    return False


def check_collisions(
    slide_or_nodes: Any,
    canvas: Any = None,
    *,
    min_clearance_pt: float = 0.0,
    include_hairlines: bool = True,
    slide_id: str | None = None,
) -> list[GateIssue]:
    """Detect pairwise bbox collisions between text labels, data marks, and rules."""
    issues: list[GateIssue] = []
    if isinstance(slide_or_nodes, (list, tuple)):
        nodes: Sequence[Any] = slide_or_nodes
        resolved_canvas = _normalize_canvas(canvas)
        sid = slide_id or "slide"
    else:
        slide_dict = _as_dict(slide_or_nodes)
        if "slides" in slide_dict and isinstance(slide_dict["slides"], list):
            slide_dict = _as_dict(slide_dict["slides"][0]) if slide_dict["slides"] else {}
        resolved_canvas = _normalize_canvas(canvas or slide_dict.get("canvas"))
        nodes = slide_dict.get("nodes") or []
        sid = slide_id or _slide_id(slide_dict)

    leaf_nodes: list[dict[str, Any]] = []
    for node, _depth, _parent in _walk_nodes(nodes):
        if node.get("kind") == "group":
            continue
        leaf_nodes.append(node)
    text_nodes = [n for n in leaf_nodes if _is_text_node(n)]
    background_containers = {
        id(n) for n in leaf_nodes if _is_background_container(n, text_nodes, resolved_canvas)
    }
    data_marks = [
        n
        for n in leaf_nodes
        if not _is_text_node(n)
        and id(n) not in background_containers
        and n.get("kind")
        in (
            "rect",
            "round_tile",
            "oval",
            "block_arc",
            "bezier_path",
            "native_chart_slot",
            "svg_icon",
        )
    ]
    hairlines = [n for n in leaf_nodes if n.get("kind") == "hairline_rule"]

    def add_collision(a: Mapping[str, Any], b: Mapping[str, Any], kind: str) -> None:
        ax, ay, aw, ah = _node_frame(a)
        bx, by, bw, bh = _node_frame(b)
        ix, iy, iw, ih = _overlap_rect((ax, ay, aw, ah), (bx, by, bw, bh))
        area = iw * ih
        if iw <= 0.05 or ih <= 0.05 or area <= 0.25:
            return
        name_a = str(a.get("name", a.get("kind", "node")))
        name_b = str(b.get("name", b.get("kind", "node")))
        issues.append(
            GateIssue(
                "BBOX_COLLISION",
                f"{kind} collision between {name_a!r} and {name_b!r} "
                f"(overlap {iw:.1f}x{ih:.1f}pt)",
                slide_id=sid,
                details={
                    "nodes": [name_a, name_b],
                    "overlap_pt": [round(iw, 2), round(ih, 2)],
                    "overlap_area_pt2": round(area, 2),
                    "kind": kind,
                },
            )
        )

    # Text vs text.
    for i, first in enumerate(text_nodes):
        for second in text_nodes[i + 1 :]:
            add_collision(first, second, "text-text")
    # Text vs data marks (skip intentional containment in background/badge containers).
    for text in text_nodes:
        text_frame = _node_frame(text)
        for mark in data_marks:
            mark_frame = _node_frame(mark)
            ix, iy, iw, ih = _overlap_rect(text_frame, mark_frame)
            area = iw * ih
            if iw <= 0.05 or ih <= 0.05 or area <= 0.25:
                continue
            text_area = max(1e-6, text_frame[2] * text_frame[3])
            fully_inside = _contains_frame(mark_frame, text_frame, margin=0.25) or (
                area >= 0.9 * text_area
            )
            if fully_inside and _is_shared_badge_container(mark, text):
                continue
            add_collision(text, mark, "text-mark")
    # Text vs hairline rules.
    if include_hairlines:
        for text in text_nodes:
            for rule in hairlines:
                add_collision(text, rule, "text-rule")
    return issues


# ---------------------------------------------------------------------------
# Lie Factor
# ---------------------------------------------------------------------------


def compute_lie_factor(displayed_effect: float, data_effect: float) -> float:
    """Lie Factor = displayed effect size / true data effect size."""
    displayed = float(displayed_effect)
    data = float(data_effect)
    if data == 0.0:
        return 1.0 if displayed == 0.0 else math.inf
    return abs(displayed) / abs(data)


def compute_encoding_lie_factor(
    kind: str,
    value: float,
    measured_size: float,
    reference_value: float,
    reference_size: float,
) -> float:
    """Compute LF for a linear or square-root area/bubble encoding."""
    kind_l = (kind or "").lower()
    value_f = float(value)
    ref_value = float(reference_value)
    measured = abs(float(measured_size))
    ref_size = abs(float(reference_size))
    if ref_value == 0.0 or ref_size == 0.0:
        return math.inf
    area_kind = any(
        token in kind_l
        for token in ("bubble", "area", "square", "nested", "radius", "circle", "side")
    )
    if area_kind:
        if value_f < 0:
            return math.inf
        expected = ref_size * math.sqrt(value_f / ref_value)
    else:
        expected = ref_size * abs(value_f / ref_value)
    if expected == 0.0:
        return 1.0 if measured == 0.0 else math.inf
    return measured / expected


def is_lie_factor_valid(lf: float, tolerance: float = DEFAULT_LIE_TOLERANCE) -> bool:
    return math.isfinite(lf) and abs(lf - 1.0) <= tolerance + 1e-12


def _extract_lie_checks_from_slide(slide: Mapping[str, Any]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    for key in ("lie_factor_checks", "encodings", "lie_factors"):
        value = slide.get(key)
        if isinstance(value, list):
            checks.extend(item for item in value if isinstance(item, dict))
    for node, _depth, _parent in _walk_nodes(slide.get("nodes") or []):
        for key in ("lie_factor_check", "encoding", "lie_factor"):
            value = node.get(key)
            if isinstance(value, dict):
                merged = dict(value)
                merged.setdefault("node", node.get("name", node.get("kind")))
                checks.append(merged)
            elif isinstance(value, (int, float)) and key == "lie_factor":
                checks.append({"node": node.get("name", node.get("kind")), "lie_factor": value})
        if "data_value" in node and (
            "measured_size" in node or "encoded_size" in node
        ):
            checks.append(
                {
                    "node": node.get("name", node.get("kind")),
                    "kind": node.get("encoding_kind", node.get("kind_kind", "bar")),
                    "value": node.get("data_value"),
                    "measured_size": node.get("measured_size", node.get("encoded_size")),
                    "reference_value": node.get("reference_value", node.get("max_value")),
                    "reference_size": node.get("reference_size", node.get("max_size")),
                }
            )
    return checks


def _first_present(mapping: Mapping[str, Any], keys: Sequence[str]) -> Any:
    for key in keys:
        if key in mapping and mapping[key] is not None:
            return mapping[key]
    return None


def _check_lie_entry(entry: Mapping[str, Any], tolerance: float) -> list[dict[str, Any]]:
    """Return violation detail dicts for one encoding check."""
    violations: list[dict[str, Any]] = []
    node = entry.get("node") or entry.get("name") or entry.get("id") or "encoding"
    direct = _first_present(entry, ("lie_factor", "lf"))
    if direct is not None:
        try:
            lf = float(direct)
        except (TypeError, ValueError):
            return [{"node": node, "error": "invalid lie_factor"}]
        if not is_lie_factor_valid(lf, tolerance):
            violations.append(
                {
                    "node": node,
                    "lie_factor": round(lf, 6),
                    "tolerance": tolerance,
                    "kind": entry.get("kind", "unspecified"),
                }
            )
        return violations
    kind = str(_first_present(entry, ("kind", "type", "encoding_kind")) or "bar")
    measured = _first_present(
        entry,
        (
            "measured",
            "measured_size",
            "displayed",
            "displayed_size",
            "displayed_value",
            "rendered",
            "rendered_size",
            "actual",
            "actual_size",
            "actual_length",
            "size",
            "length",
            "height",
            "width",
            "radius",
            "radius_px",
            "r",
            "side",
            "encoded_size",
        ),
    )
    if isinstance(measured, (list, tuple)):
        values_list = _first_present(entry, ("values", "data_values", "true_values"))
        sizes_list = _first_present(entry, ("sizes", "measured_sizes"))
        if isinstance(values_list, list) and isinstance(sizes_list, list) and values_list:
            max_value = max(abs(float(v)) for v in values_list)
            max_size = max(abs(float(s)) for s in sizes_list)
            for value, size in zip(values_list, sizes_list):
                lf = compute_encoding_lie_factor(kind, float(value), float(size), max_value, max_size)
                if not is_lie_factor_valid(lf, tolerance):
                    violations.append(
                        {
                            "node": node,
                            "value": value,
                            "measured_size": size,
                            "reference_value": max_value,
                            "reference_size": max_size,
                            "lie_factor": round(lf, 6) if math.isfinite(lf) else "inf",
                            "tolerance": tolerance,
                            "kind": kind,
                        }
                    )
            return violations
    pairs = entry.get("pairs")
    if isinstance(pairs, list) and pairs:
        first_pair = pairs[0] if isinstance(pairs[0], dict) else {}
        if isinstance(first_pair, dict):
            values = [float(p.get("value", p.get("data_value", 0.0))) for p in pairs if isinstance(p, dict)]
            sizes = [float(p.get("size", p.get("measured_size", 0.0))) for p in pairs if isinstance(p, dict)]
            if values and sizes:
                reference_value = max(abs(v) for v in values) or 1.0
                reference_size = max(abs(s) for s in sizes) or 1.0
                for value, size in zip(values, sizes):
                    lf = compute_encoding_lie_factor(kind, value, size, reference_value, reference_size)
                    if not is_lie_factor_valid(lf, tolerance):
                        violations.append(
                            {
                                "node": node,
                                "value": value,
                                "measured_size": size,
                                "reference_value": reference_value,
                                "reference_size": reference_size,
                                "lie_factor": round(lf, 6) if math.isfinite(lf) else "inf",
                                "tolerance": tolerance,
                                "kind": kind,
                            }
                        )
            return violations
    value = _first_present(entry, ("value", "data_value", "true_value", "data"))
    reference_value = _first_present(
        entry, ("reference_value", "ref_value", "max_value", "baseline_value", "data_max")
    )
    reference_size = _first_present(
        entry,
        (
            "reference_size",
            "ref_size",
            "max_size",
            "baseline_size",
            "max_radius",
            "max_r",
            "ref_radius",
            "max_length",
            "max_height",
            "max_width",
            "max_side",
            "baseline_length",
        ),
    )
    if measured is None or value is None or reference_value is None or reference_size is None:
        return [
            {
                "node": node,
                "error": "unverifiable lie-factor check (needs value, measured_size, reference_value, reference_size)",
            }
        ]
    lf = compute_encoding_lie_factor(
        kind,
        float(value),
        float(measured),
        float(reference_value),
        float(reference_size),
    )
    if not is_lie_factor_valid(lf, tolerance):
        violations.append(
            {
                "node": node,
                "kind": kind,
                "value": float(value),
                "measured_size": float(measured),
                "reference_value": float(reference_value),
                "reference_size": float(reference_size),
                "lie_factor": round(lf, 6) if math.isfinite(lf) else "inf",
                "tolerance": tolerance,
            }
        )
    return violations


def _node_data_metric(node: Mapping[str, Any]) -> dict[str, Any] | None:
    value: Any = None
    if isinstance(node, Mapping):
        value = node.get("data_metric")
    if value is None:
        value = getattr(node, "data_metric", None)
    if value is None:
        return None
    if isinstance(value, Mapping):
        return dict(value)
    if hasattr(value, "to_dict") and callable(value.to_dict):
        return dict(value.to_dict())
    return None


def _axis_break_exempt(node: Mapping[str, Any], data_metric: Mapping[str, Any]) -> bool:
    for key in (
        "axis_break",
        "scale_break",
        "break_axis",
        "exempt_axis_break",
        "axis_break_exempt",
    ):
        if data_metric.get(key) or node.get(key):
            return True
    reason = str(data_metric.get("exempt_reason") or data_metric.get("exemption") or "").lower()
    return "axis_break" in reason or "scale_break" in reason or "scale break" in reason


def _axis_measured_size(node: Mapping[str, Any], axis: str) -> float:
    _x, _y, w, h = _node_frame(node)
    if axis == "width":
        return max(0.0, w)
    if axis == "height":
        return max(0.0, h)
    if axis == "area":
        return max(0.0, w * h)
    if axis in ("x", "y"):
        return max(0.0, w if axis == "x" else h)
    return 0.0


def _analyze_data_metric_lie_factor(
    slide_or_nodes: Any,
    *,
    slide: Any = None,
    tolerance: float = DATA_METRIC_LIE_TOLERANCE,
    slide_id: str | None = None,
) -> tuple[list[GateIssue], dict[str, Any]]:
    """Enforce Tufte Lie Factor ∈ [0.98, 1.02] from ``SceneNode.data_metric``."""
    issues: list[GateIssue] = []
    if isinstance(slide_or_nodes, (list, tuple)):
        nodes: Sequence[Any] = slide_or_nodes
        sid = slide_id or "slide"
    else:
        slide_dict = _as_dict(slide if slide is not None else slide_or_nodes)
        if "slides" in slide_dict and isinstance(slide_dict["slides"], list):
            slide_dict = _as_dict(slide_dict["slides"][0]) if slide_dict["slides"] else {}
        sid = slide_id or _slide_id(slide_dict)
        nodes = slide_dict.get("nodes") or []
    entries: list[dict[str, Any]] = []
    exemptions = 0
    invalid_count = 0
    for node, _depth, parent in _walk_nodes(nodes):
        dm = _node_data_metric(node)
        if dm is None:
            continue
        node_name = str(node.get("name", node.get("kind", "node")))
        raw_value = dm.get("raw_value")
        axis = str(dm.get("axis", "")).lower().strip()
        if (
            raw_value is None
            or axis not in ("width", "height", "area", "x", "y")
            or not isinstance(raw_value, (int, float))
        ):
            invalid_count += 1
            issues.append(
                GateIssue(
                    "DATA_METRIC_INVALID",
                    f"node {node_name!r} has malformed data_metric "
                    "(requires numeric raw_value and axis in width/height/area/x/y)",
                    slide_id=sid,
                    field=node_name,
                    details={"node": node_name, "data_metric": dict(dm)},
                )
            )
            continue
        baseline = dm.get("baseline_value", 0.0)
        try:
            baseline_f = float(baseline)
        except (TypeError, ValueError):
            baseline_f = 0.0
        raw_f = float(raw_value)
        data_delta = abs(raw_f - baseline_f)
        measured = _axis_measured_size(node, axis)
        exempt = _axis_break_exempt(node, dm)
        if exempt:
            exemptions += 1
            continue
        direct_lf = dm.get("lie_factor")
        expected_size = dm.get("expected_size", dm.get("expected_dimension", dm.get("expected_measure")))
        if direct_lf is not None:
            try:
                lf = float(direct_lf)
            except (TypeError, ValueError):
                continue
            if not is_lie_factor_valid(lf, tolerance):
                issues.append(
                    GateIssue(
                        "LIE_FACTOR_VIOLATION",
                        f"Lie Factor {lf:.4f} outside [{1 - tolerance:.2f}, {1 + tolerance:.2f}] "
                        f"for data_metric node {node_name!r}",
                        slide_id=sid,
                        field=node_name,
                        details={
                            "metric_source": "data_metric",
                            "node": node_name,
                            "axis": axis,
                            "raw_value": raw_f,
                            "baseline_value": baseline_f,
                            "measured_size": round(measured, 3),
                            "lie_factor": round(lf, 6),
                            "tolerance": tolerance,
                        },
                    )
                )
            continue
        group_name = ""
        if isinstance(parent, Mapping):
            group_name = str(parent.get("name", ""))
        group_key = str(dm.get("group") or dm.get("chart_id") or dm.get("series") or group_name or "root")
        entries.append(
            {
                "node": node_name,
                "axis": axis,
                "group": group_key,
                "raw_value": raw_f,
                "baseline_value": baseline_f,
                "data_delta": data_delta,
                "measured_size": measured,
                "scale_span": dm.get("scale_span"),
                "expected_size": expected_size,
            }
        )

    # Direct expected-size checks first.
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for entry in entries:
        if entry["expected_size"] is not None:
            try:
                expected = float(entry["expected_size"])
            except (TypeError, ValueError):
                expected = 0.0
            measured = float(entry["measured_size"])
            lf = measured / expected if expected > 0 else (1.0 if measured == 0 else math.inf)
            if not is_lie_factor_valid(lf, tolerance):
                issues.append(
                    GateIssue(
                        "LIE_FACTOR_VIOLATION",
                        f"Lie Factor {lf:.4f} outside [{1 - tolerance:.2f}, {1 + tolerance:.2f}] "
                        f"for data_metric node {entry['node']!r}",
                        slide_id=sid,
                        field=entry["node"],
                        details={
                            "metric_source": "data_metric",
                            "node": entry["node"],
                            "axis": entry["axis"],
                            "raw_value": entry["raw_value"],
                            "baseline_value": entry["baseline_value"],
                            "measured_size": round(measured, 3),
                            "expected_size": round(expected, 3),
                            "lie_factor": round(lf, 6) if math.isfinite(lf) else "inf",
                            "tolerance": tolerance,
                        },
                    )
                )
        else:
            grouped.setdefault((entry["group"], entry["axis"]), []).append(entry)

    checked_groups = 0
    for (group_key, axis), members in sorted(grouped.items()):
        if len(members) < 2:
            # A single mark cannot establish a scale without a reference; it is
            # still validated structurally above and via explicit checks.
            continue
        checked_groups += 1
        reference = max(members, key=lambda item: item["data_delta"])
        ref_delta = float(reference["data_delta"])
        ref_measured = float(reference["measured_size"])
        if ref_delta <= 0:
            continue
        for member in members:
            if member is reference:
                continue
            delta = float(member["data_delta"])
            expected = ref_measured * (delta / ref_delta)
            measured = float(member["measured_size"])
            if expected <= 0:
                lf = 1.0 if measured == 0 else math.inf
            else:
                lf = measured / expected
            if not is_lie_factor_valid(lf, tolerance):
                issues.append(
                    GateIssue(
                        "LIE_FACTOR_VIOLATION",
                        f"Lie Factor {lf:.4f} outside [{1 - tolerance:.2f}, {1 + tolerance:.2f}] "
                        f"for data_metric node {member['node']!r} ({axis} scale)",
                        slide_id=sid,
                        field=member["node"],
                        details={
                            "metric_source": "data_metric",
                            "node": member["node"],
                            "group": group_key,
                            "axis": axis,
                            "raw_value": member["raw_value"],
                            "baseline_value": member["baseline_value"],
                            "data_delta": delta,
                            "measured_size": round(measured, 3),
                            "expected_size": round(expected, 3),
                            "reference_node": reference["node"],
                            "reference_measured_size": round(ref_measured, 3),
                            "reference_data_delta": round(ref_delta, 3),
                            "lie_factor": round(lf, 6) if math.isfinite(lf) else "inf",
                            "tolerance": tolerance,
                        },
                    )
                )
    return issues, {
        "data_metric_nodes": len(entries) + exemptions + invalid_count,
        "data_metric_groups_checked": checked_groups,
        "axis_break_exemptions": exemptions,
        "data_metric_invalid": invalid_count,
        "data_metric_violations": len([i for i in issues if i.code == "LIE_FACTOR_VIOLATION"]),
    }


def check_data_metric_lie_factor(
    slide_or_nodes: Any,
    *,
    slide: Any = None,
    tolerance: float = DATA_METRIC_LIE_TOLERANCE,
    slide_id: str | None = None,
) -> list[GateIssue]:
    issues, _metrics = _analyze_data_metric_lie_factor(
        slide_or_nodes, slide=slide, tolerance=tolerance, slide_id=slide_id
    )
    return issues


def check_lie_factor(
    encodings: Any = None,
    tolerance: float = DEFAULT_LIE_TOLERANCE,
    *,
    slide: Any = None,
    slide_id: str | None = None,
) -> list[GateIssue]:
    """Validate explicit Lie-Factor encodings (``|LF - 1| <= tolerance``)."""
    issues: list[GateIssue] = []
    checks: list[dict[str, Any]] = []
    sid = slide_id or "slide"
    if encodings is not None:
        if isinstance(encodings, dict):
            if any(k in encodings for k in ("slides", "nodes", "lie_factor_checks", "encodings", "lie_factors")):
                slide_dict = _as_dict(encodings)
                sid = slide_id or _slide_id(slide_dict)
                checks.extend(_extract_lie_checks_from_slide(slide_dict))
            else:
                checks.append(encodings)
        elif isinstance(encodings, (list, tuple)):
            if all(isinstance(item, dict) for item in encodings) and not any(
                "nodes" in item or "slides" in item for item in encodings
            ):
                checks.extend(dict(item) for item in encodings)
            else:
                for item in encodings:
                    slide_dict = _as_dict(item)
                    checks.extend(_extract_lie_checks_from_slide(slide_dict))
        elif hasattr(encodings, "to_dict"):
            slide_dict = _as_dict(encodings)
            sid = slide_id or _slide_id(slide_dict)
            checks.extend(_extract_lie_checks_from_slide(slide_dict))
    if slide is not None:
        slide_dict = _as_dict(slide)
        if sid == "slide":
            sid = slide_id or _slide_id(slide_dict)
        checks.extend(_extract_lie_checks_from_slide(slide_dict))
    for entry in checks:
        for violation in _check_lie_entry(entry, tolerance):
            if "error" in violation:
                issues.append(
                    GateIssue(
                        "LIE_FACTOR_INVALID_INPUT",
                        f"Lie Factor check for {violation['node']!r} is unverifiable: {violation['error']}",
                        slide_id=sid,
                        details=violation,
                    )
                )
                continue
            issues.append(
                GateIssue(
                    "LIE_FACTOR_VIOLATION",
                    f"Lie Factor {violation['lie_factor']} outside [{1 - tolerance:.2f}, "
                    f"{1 + tolerance:.2f}] for {violation['node']!r}",
                    slide_id=sid,
                    details=violation,
                )
            )
    # data_metric ground-truth enforcement uses the strict Tufte window
    # ``[0.98, 1.02]`` unless the caller requests an even tighter tolerance.
    data_sources: list[Any] = []
    if slide is not None:
        data_sources.append(slide)
    if encodings is not None:
        if isinstance(encodings, dict):
            if any(k in encodings for k in ("slides", "nodes", "data_metric")):
                data_sources.append(encodings)
        elif isinstance(encodings, (list, tuple)):
            data_sources.extend(
                item for item in encodings if isinstance(item, (dict,)) and (
                    "nodes" in item or "slides" in item
                )
            )
        elif hasattr(encodings, "to_dict"):
            data_sources.append(encodings)
    data_tolerance = min(float(tolerance), DATA_METRIC_LIE_TOLERANCE)
    for source in data_sources:
        dm_issues, _metrics = _analyze_data_metric_lie_factor(
            source, tolerance=data_tolerance, slide_id=sid
        )
        issues.extend(dm_issues)
    return issues


# ---------------------------------------------------------------------------
# 20×20 occupancy grid / anti-empty-belly
# ---------------------------------------------------------------------------


def _is_chrome_or_background_node(
    node: Mapping[str, Any],
    text_nodes: Sequence[Mapping[str, Any]],
    canvas: Mapping[str, Any],
) -> bool:
    tokens = _name_tokens(node.get("name", ""))
    if tokens & set(_CHROME_NAME_TOKENS):
        return True
    kind = str(node.get("kind", ""))
    if kind in ("group", "hairline_rule"):
        return True
    x, y, w, h = _node_frame(node)
    canvas_area = canvas["width_pt"] * canvas["height_pt"]
    if kind in ("rect", "round_tile") and w * h >= 0.72 * canvas_area:
        return True
    if _is_background_container(node, text_nodes, canvas):
        # Container cards/surfaces do not count as analytical content marks.
        return True
    return False


def _slide_nodes_for_checks(slide_or_nodes: Any) -> tuple[dict[str, Any], list[Any], dict[str, Any]]:
    if isinstance(slide_or_nodes, (list, tuple)):
        return {}, list(slide_or_nodes), dict(DEFAULT_CANVAS)
    slide_dict = _as_dict(slide_or_nodes)
    if "slides" in slide_dict and isinstance(slide_dict["slides"], list):
        slide_dict = _as_dict(slide_dict["slides"][0]) if slide_dict["slides"] else {}
    canvas = _normalize_canvas(slide_dict.get("canvas"))
    return slide_dict, list(slide_dict.get("nodes") or []), canvas


def _count_cjk_chars(nodes: Sequence[Any]) -> int:
    count = 0
    for node, _depth, _parent in _walk_nodes(nodes):
        if not _is_text_node(node):
            continue
        count += sum(1 for ch in _node_all_text(node) if _is_cjk(ch))
    return count


def _count_data_marks(
    slide_or_nodes: Any, canvas: Any = None
) -> int:
    slide_dict, nodes, resolved_canvas = _slide_nodes_for_checks(slide_or_nodes)
    if canvas is not None:
        resolved_canvas = _normalize_canvas(canvas)
    leaf_nodes = [n for n, _d, _p in _walk_nodes(nodes) if n.get("kind") != "group"]
    text_nodes = [n for n in leaf_nodes if _is_text_node(n)]
    marks = 0
    data_kinds = {
        "rect",
        "round_tile",
        "oval",
        "block_arc",
        "bezier_path",
        "native_chart_slot",
        "svg_icon",
    }
    for node in leaf_nodes:
        kind = str(node.get("kind", ""))
        if kind not in data_kinds:
            continue
        if _is_chrome_or_background_node(node, text_nodes, resolved_canvas):
            continue
        if kind == "native_chart_slot":
            native = node.get("native_chart") or {}
            point_count = 0
            if isinstance(native, Mapping):
                for series in native.get("series") or []:
                    if isinstance(series, Mapping):
                        point_count += sum(
                            1
                            for value in series.get("values") or []
                            if isinstance(value, (int, float))
                        )
            marks += max(1, point_count)
        else:
            marks += 1
    return marks


def _analytic_density_applicable(slide: Mapping[str, Any], *, apply_when_role_missing: bool) -> bool:
    role = str(
        slide.get("role")
        or slide.get("slide_role")
        or slide.get("layout_role")
        or slide.get("page_type")
        or ""
    ).lower().strip()
    exempt_roles = {
        "cover",
        "closing",
        "section-divider",
        "section_divider",
        "divider",
        "decision",
        "statement",
    }
    if role in exempt_roles:
        return False
    if role in ("analytical", "analysis", "analytic", "body", "chart"):
        return True
    if slide.get("analytical") or slide.get("density_required") or slide.get("check_density"):
        return True
    if role:
        return False
    return bool(apply_when_role_missing)


def _analyze_reading_deck_density(
    slide_or_nodes: Any,
    canvas: Any = None,
    *,
    slide_id: str | None = None,
    min_cjk: int = DENSITY_MIN_CJK,
    max_cjk: int = DENSITY_MAX_CJK,
    min_data_marks: int = DENSITY_MIN_DATA_MARKS,
    apply_when_role_missing: bool = True,
) -> tuple[list[GateIssue], dict[str, Any]]:
    slide_dict, nodes, resolved_canvas = _slide_nodes_for_checks(slide_or_nodes)
    if canvas is not None:
        resolved_canvas = _normalize_canvas(canvas)
    sid = slide_id or _slide_id(slide_dict)
    cjk_chars = _count_cjk_chars(nodes)
    data_marks = _count_data_marks({"slide_id": sid, "nodes": nodes}, resolved_canvas)
    applicable = _analytic_density_applicable(
        slide_dict, apply_when_role_missing=apply_when_role_missing
    )
    metrics = {
        "slide_id": sid,
        "applicable": applicable,
        "cjk_chars": cjk_chars,
        "data_marks": data_marks,
        "min_cjk_chars": min_cjk,
        "max_cjk_chars": max_cjk,
        "min_data_marks": min_data_marks,
    }
    if not applicable:
        return [], metrics
    in_band = min_cjk <= cjk_chars <= max_cjk
    enough_marks = data_marks >= min_data_marks
    if in_band or enough_marks:
        return [], metrics
    issues = [
        GateIssue(
            "READING_DECK_DENSITY",
            f"analytical slide density outside reading band: {cjk_chars} CJK chars "
            f"(target {min_cjk}-{max_cjk}) and {data_marks} data marks "
            f"(minimum {min_data_marks})",
            slide_id=sid,
            details=metrics,
        )
    ]
    return issues, metrics


def check_reading_deck_density(
    slide_or_nodes: Any,
    canvas: Any = None,
    *,
    slide_id: str | None = None,
    min_cjk: int = DENSITY_MIN_CJK,
    max_cjk: int = DENSITY_MAX_CJK,
    min_data_marks: int = DENSITY_MIN_DATA_MARKS,
    apply_when_role_missing: bool = True,
) -> list[GateIssue]:
    issues, _metrics = _analyze_reading_deck_density(
        slide_or_nodes,
        canvas,
        slide_id=slide_id,
        min_cjk=min_cjk,
        max_cjk=max_cjk,
        min_data_marks=min_data_marks,
        apply_when_role_missing=apply_when_role_missing,
    )
    return issues


def check_peer_font_harmony(
    slide_or_nodes: Any,
    *,
    tolerance_pt: float = 0.25,
    slide_id: str | None = None,
) -> list[GateIssue]:
    from ..ir.collision import PeerFontHarmonizer

    slide_dict, nodes, _canvas = _slide_nodes_for_checks(slide_or_nodes)
    sid = slide_id or _slide_id(slide_dict)
    groups: dict[str, list[dict[str, Any]]] = {}
    for node, _depth, _parent in _walk_nodes(nodes):
        if not _is_text_node(node):
            continue
        name = str(node.get("name", ""))
        sizes: list[float] = []
        for paragraph in node.get("paragraphs") or []:
            for run in paragraph.get("runs") or []:
                if not isinstance(run, Mapping):
                    continue
                try:
                    sizes.append(round(float(run.get("size_pt", 0.0) or 0.0), 2))
                except (TypeError, ValueError):
                    continue
        if not sizes:
            continue
        peer_key = re.sub(r"\d+", "#", name)
        # Treat single-letter peer suffixes (e.g. ``row_a`` / ``row_b``) as
        # the same peer level while leaving descriptive names untouched.
        peer_key = re.sub(r"([._-])[a-z]$", r"\1#", peer_key)
        groups.setdefault(peer_key, []).append(
            {
                "node": name,
                "sizes": sorted(set(sizes)),
                "max_size": max(sizes),
                "min_size": min(sizes),
            }
        )
    issues: list[GateIssue] = []
    for peer_key, members in sorted(groups.items()):
        if len(members) < 2:
            continue
        if len({m["node"] for m in members}) < 2:
            continue
        max_sizes = [float(m["max_size"]) for m in members]
        profiles = {tuple(m["sizes"]) for m in members}
        harmonized = PeerFontHarmonizer.harmonize(max_sizes)
        target = float(harmonized[0]) if harmonized else 0.0
        spread = max(max_sizes) - min(max_sizes) if max_sizes else 0.0
        # Mixed sub-level sizes inside a card are legitimate; compare each
        # peer's primary (maximum) run size for same-level consistency.
        if spread > tolerance_pt:
            issues.append(
                GateIssue(
                    "PEER_FONT_MISMATCH",
                    f"peer text group {peer_key!r} has inconsistent font sizes "
                    f"{sorted(set(max_sizes))} (harmonized target {target:.2f}pt, "
                    f"tolerance {tolerance_pt:.2f}pt)",
                    slide_id=sid,
                    details={
                        "peer_group": peer_key,
                        "nodes": sorted(m["node"] for m in members),
                        "sizes_by_node": {m["node"]: m["sizes"] for m in members},
                        "profiles_differ": len(profiles) > 1,
                        "harmonized_target_pt": round(target, 2),
                        "tolerance_pt": tolerance_pt,
                    },
                )
            )
    return issues


def build_occupancy_grid(
    slide_or_nodes: Any,
    canvas: Any = None,
    *,
    grid_size: int = DEFAULT_GRID_SIZE,
    content_top_pt: float = CONTENT_TOP_PT,
    content_bottom_pt: float = CONTENT_BOTTOM_PT,
) -> list[list[bool]]:
    """Project non-chrome content shapes onto a 20×20 occupancy grid."""
    if isinstance(slide_or_nodes, (list, tuple)):
        nodes: Sequence[Any] = slide_or_nodes
        resolved_canvas = _normalize_canvas(canvas)
    else:
        slide_dict = _as_dict(slide_or_nodes)
        if "slides" in slide_dict and isinstance(slide_dict["slides"], list):
            slide_dict = _as_dict(slide_dict["slides"][0]) if slide_dict["slides"] else {}
        resolved_canvas = _normalize_canvas(canvas or slide_dict.get("canvas"))
        nodes = slide_dict.get("nodes") or []
    leaf_nodes = [n for n, _d, _p in _walk_nodes(nodes) if n.get("kind") != "group"]
    text_nodes = [n for n in leaf_nodes if _is_text_node(n)]
    grid = [[False] * grid_size for _ in range(grid_size)]
    width = resolved_canvas["width_pt"]
    zone_height = max(1.0, content_bottom_pt - content_top_pt)
    if width <= 0:
        return grid
    for node in leaf_nodes:
        if _is_text_node(node) is False and node.get("kind") not in (
            "rect",
            "round_tile",
            "oval",
            "block_arc",
            "bezier_path",
            "native_chart_slot",
            "svg_icon",
            "textbox",
        ):
            continue
        if _is_chrome_or_background_node(node, text_nodes, resolved_canvas):
            continue
        x, y, w, h = _node_frame(node)
        if w <= 0 or h <= 0:
            continue
        y2 = y + h
        if y2 <= content_top_pt or y >= content_bottom_pt:
            continue
        # Clip to the content zone.
        cy1 = max(y, content_top_pt)
        cy2 = min(y2, content_bottom_pt)
        if cy2 <= cy1:
            continue
        col_start = max(0, min(grid_size - 1, int(math.floor((x / width) * grid_size))))
        col_end = max(0, min(grid_size - 1, int(math.ceil(((x + w) / width) * grid_size)) - 1))
        row_start = max(
            0,
            min(grid_size - 1, int(math.floor(((cy1 - content_top_pt) / zone_height) * grid_size))),
        )
        row_end = max(
            0,
            min(grid_size - 1, int(math.ceil(((cy2 - content_top_pt) / zone_height) * grid_size)) - 1),
        )
        for row in range(row_start, row_end + 1):
            for col in range(col_start, col_end + 1):
                grid[row][col] = True
    return grid


def analyze_occupancy(
    slide_or_nodes: Any,
    canvas: Any = None,
    *,
    grid_size: int = DEFAULT_GRID_SIZE,
) -> dict[str, Any]:
    grid = build_occupancy_grid(slide_or_nodes, canvas, grid_size=grid_size)
    occupied = sum(1 for row in grid for cell in row if cell)
    total = grid_size * grid_size
    cutoff = int(math.floor(grid_size * 0.65))  # bottom/right 35%
    bottom_cells = [cell for row in grid[cutoff:] for cell in row]
    right_cells = [row[col] for row in grid for col in range(cutoff, grid_size)]
    bottom_occ = sum(1 for c in bottom_cells if c) / max(1, len(bottom_cells))
    right_occ = sum(1 for c in right_cells if c) / max(1, len(right_cells))
    weighted_row = 0.0
    weighted_col = 0.0
    for r in range(grid_size):
        for c in range(grid_size):
            if grid[r][c]:
                weighted_row += r
                weighted_col += c
    if occupied:
        vertical_cog = (weighted_row / occupied + 0.5) / grid_size
        horizontal_cog = (weighted_col / occupied + 0.5) / grid_size
    else:
        vertical_cog = 0.0
        horizontal_cog = 0.0
    return {
        "grid": grid,
        "grid_size": grid_size,
        "occupied_cells": occupied,
        "total_cells": total,
        "occupancy_ratio": occupied / max(1, total),
        "bottom_35_occupancy": round(bottom_occ, 4),
        "right_35_occupancy": round(right_occ, 4),
        "vertical_center_of_gravity": round(vertical_cog, 4),
        "horizontal_center_of_gravity": round(horizontal_cog, 4),
    }


def _is_centered_statement_exempt(slide: Mapping[str, Any], canvas: Mapping[str, Any]) -> bool:
    if canvas.get("aspect_ratio") == "1:1":
        return True
    role = str(slide.get("role") or "").lower()
    if role in ("cover", "closing", "section-divider", "section_divider", "statement"):
        return True
    layout = str(
        slide.get("layout")
        or slide.get("spatial_grammar")
        or slide.get("layout_hint")
        or ""
    ).lower()
    if "statement" in layout or "centered" in layout:
        return True
    return False


def check_empty_belly(
    slide_or_nodes: Any,
    canvas: Any = None,
    *,
    grid_size: int = DEFAULT_GRID_SIZE,
    exempt_centered_statement: bool = True,
    slide_id: str | None = None,
) -> tuple[list[GateIssue], dict[str, Any]]:
    """Run anti-empty-belly check on the 20×20 occupancy grid."""
    issues: list[GateIssue] = []
    if isinstance(slide_or_nodes, (list, tuple)):
        slide_dict: dict[str, Any] = {}
        resolved_canvas = _normalize_canvas(canvas)
        sid = slide_id or "slide"
        analysis = analyze_occupancy(slide_or_nodes, resolved_canvas, grid_size=grid_size)
    else:
        slide_dict = _as_dict(slide_or_nodes)
        if "slides" in slide_dict and isinstance(slide_dict["slides"], list):
            slide_dict = _as_dict(slide_dict["slides"][0]) if slide_dict["slides"] else {}
        resolved_canvas = _normalize_canvas(canvas or slide_dict.get("canvas"))
        sid = slide_id or _slide_id(slide_dict)
        analysis = analyze_occupancy(slide_dict, resolved_canvas, grid_size=grid_size)
    metrics = {k: v for k, v in analysis.items() if k != "grid"}
    if analysis["occupied_cells"] == 0:
        if not (exempt_centered_statement and _is_centered_statement_exempt(slide_dict, resolved_canvas)):
            issues.append(
                GateIssue(
                    "EMPTY_SLIDE",
                    "no non-chrome content shapes occupy the 20x20 content grid",
                    slide_id=sid,
                    details=metrics,
                )
            )
        return issues, metrics
    if exempt_centered_statement and _is_centered_statement_exempt(slide_dict, resolved_canvas):
        return issues, metrics
    if analysis["bottom_35_occupancy"] <= 0.0:
        issues.append(
            GateIssue(
                "EMPTY_BELLY_BOTTOM",
                "empty-belly layout: bottom 35% of the 20x20 content grid is completely vacant",
                slide_id=sid,
                details=metrics,
            )
        )
    if analysis["right_35_occupancy"] <= 0.0:
        issues.append(
            GateIssue(
                "EMPTY_BELLY_RIGHT",
                "empty-belly layout: right 35% of the 20x20 content grid is completely vacant",
                slide_id=sid,
                details=metrics,
            )
        )
    if analysis["vertical_center_of_gravity"] < 0.28:
        issues.append(
            GateIssue(
                "EMPTY_BELLY_TOP_HEAVY",
                "vertical center of gravity is pulled into the top band (<0.28); rebalance content downward",
                slide_id=sid,
                details=metrics,
            )
        )
    return issues, metrics


# ---------------------------------------------------------------------------
# 25-Rule deterministic AI-Slop detector
# ---------------------------------------------------------------------------


def _collect_ooxml_parts(target: Any = None, pptx_path: Any = None) -> dict[str, str]:
    parts: dict[str, str] = {}
    data = _as_dict(target) if target is not None else {}
    if isinstance(target, dict):
        raw_parts = target.get("ooxml_parts")
        if isinstance(raw_parts, dict):
            parts.update({str(k): str(v) for k, v in raw_parts.items()})
        for key in ("content_types_xml", "slide_xml", "xml"):
            if isinstance(target.get(key), str):
                name = "[Content_Types].xml" if key == "content_types_xml" else key
                parts[name] = target[key]
    path_candidate = pptx_path or data.get("pptx_path") or data.get("file_path")
    if path_candidate:
        path = Path(path_candidate)
        if path.is_file():
            try:
                with zipfile.ZipFile(path, "r") as archive:
                    for name in archive.namelist():
                        if name.endswith(".xml") or name.endswith(".rels"):
                            try:
                                parts[name] = archive.read(name).decode("utf-8", errors="replace")
                            except Exception:
                                continue
            except Exception:
                pass
    return parts


def _all_node_colors(nodes: Sequence[dict[str, Any]]) -> list[tuple[str, dict[str, Any], str]]:
    """Return (hex_color, node, source_field) for all colors in nodes."""
    colors: list[tuple[str, dict[str, Any], str]] = []
    for node, _depth, _parent in _walk_nodes(nodes):
        for key in ("fill_hex", "stroke_hex"):
            val = node.get(key)
            if isinstance(val, str) and _hex_to_rgb(val) is not None:
                colors.append((val, node, key))
        paragraphs = node.get("paragraphs")
        if isinstance(paragraphs, list):
            for para in paragraphs:
                if not isinstance(para, dict):
                    continue
                for run in para.get("runs") or []:
                    if isinstance(run, dict):
                        val = run.get("color_hex")
                        if isinstance(val, str) and _hex_to_rgb(val) is not None:
                            colors.append((val, node, "run.color_hex"))
    return colors


def _is_semantic_node(node: Mapping[str, Any]) -> bool:
    tokens = _name_tokens(node.get("name", ""))
    return bool(tokens & set(_SEMANTIC_NAME_TOKENS))


def _node_flag(node: Mapping[str, Any], *keys: str) -> bool:
    for key in keys:
        if node.get(key):
            return True
    effects = node.get("effects")
    if isinstance(effects, (list, tuple)) and any(
        str(effect).lower() in keys for effect in effects
    ):
        return True
    return False


def _collect_fonts_and_sizes(
    nodes: Sequence[dict[str, Any]],
) -> tuple[set[str], set[float], int]:
    families: set[str] = set()
    sizes: set[float] = set()
    max_paragraphs = 0
    for node, _depth, _parent in _walk_nodes(nodes):
        paragraphs = node.get("paragraphs")
        if isinstance(paragraphs, list):
            nonempty = 0
            for para in paragraphs:
                if not isinstance(para, dict):
                    continue
                runs = para.get("runs") or []
                text = "".join(str(run.get("text", "")) for run in runs if isinstance(run, dict))
                if text.strip():
                    nonempty += 1
                for run in runs:
                    if not isinstance(run, dict):
                        continue
                    for key in ("latin_font", "ea_font"):
                        val = run.get(key)
                        if isinstance(val, str) and val.strip():
                            families.add(val.strip().lower())
                    val_size = run.get("size_pt")
                    if isinstance(val_size, (int, float)) and val_size > 0:
                        sizes.add(round(float(val_size), 1))
            max_paragraphs = max(max_paragraphs, nonempty)
        if isinstance(node.get("font_family"), str):
            families.add(node["font_family"].strip().lower())
        if isinstance(node.get("bullet_count"), int):
            max_paragraphs = max(max_paragraphs, int(node["bullet_count"]))
    return families, sizes, max_paragraphs


def _visible_strings(target: Any) -> Iterable[tuple[str, str]]:
    if isinstance(target, str):
        yield "", target
    elif isinstance(target, dict):
        for key, val in target.items():
            if key in ("ooxml_parts", "xml", "slide_xml", "content_types_xml"):
                continue
            yield from _visible_strings(val)
    elif isinstance(target, (list, tuple)):
        for item in target:
            yield from _visible_strings(item)


def _compute_slop_hits(
    target: Any = None,
    *,
    slide: Any = None,
    pptx_path: Any = None,
    ooxml_parts: Mapping[str, str] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Return a mapping rule_id -> list of evidence dicts for all 25 rules."""
    hits: dict[str, list[dict[str, Any]]] = {rule.id: [] for rule in SLOP_RULES}
    data = _as_dict(target) if target is not None else {}
    slide_dict = _as_dict(slide) if slide is not None else (
        data if ("nodes" in data or "slide_id" in data) else {}
    )
    deck_dict = data if "slides" in data else {}
    leaves = slide_dict
    if not slide_dict and deck_dict:
        slide_dict = _as_dict(deck_dict["slides"][0]) if deck_dict.get("slides") else {}
        leaves = slide_dict
    nodes = list(_walk_nodes(slide_dict.get("nodes") or []))
    node_dicts = [node for node, _d, _p in nodes]
    canvas = _normalize_canvas(slide_dict.get("canvas") or deck_dict.get("canvas"))
    parts = _collect_ooxml_parts(data if data else target, pptx_path)
    if ooxml_parts:
        parts.update({str(k): str(v) for k, v in ooxml_parts.items()})
    all_xml = "\n".join(parts.values())
    slide_xml = "\n".join(
        text for name, text in parts.items() if name.endswith(".xml") and "slide" in name.lower()
    ) or all_xml
    content_types_xml = next(
        (
            text
            for name, text in parts.items()
            if name.lower().endswith("[content_types].xml") or name.lower() == "content_types_xml"
        ),
        data.get("content_types_xml", "") if isinstance(data, dict) else "",
    )
    colors = _all_node_colors(slide_dict.get("nodes") or [])
    canvas_area = max(1.0, canvas["width_pt"] * canvas["height_pt"])

    # SLOP-01 · >1 high-saturation focal accent hue (semantic colors excluded).
    focal_colors = [
        color
        for color, node, _field in colors
        if _is_high_sat(color) and not _is_semantic_node(node)
    ]
    hue_families = _hue_family_count(focal_colors)
    if hue_families > 1:
        hits["SLOP-01"].append({"focal_hue_families": hue_families, "colors": sorted(set(focal_colors))})

    # SLOP-02 · nested card-in-card borders >2 levels deep.
    bordered = [
        node
        for node in node_dicts
        if node.get("kind") in ("rect", "round_tile", "group")
        and (
            ((node.get("stroke_width_pt") or 0) > 0 and bool(node.get("stroke_hex")))
            or _node_flag(node, "border", "bordered", "outlined")
        )
        and not (_name_tokens(node.get("name", "")) & set(_CHROME_NAME_TOKENS))
        and not (_node_frame(node)[2] * _node_frame(node)[3] >= 0.72 * canvas_area)
    ]
    max_depth = 0
    for node in bordered:
        frame = _node_frame(node)
        depth = 1 + sum(
            1
            for other in bordered
            if other is not node
            and _node_frame(other)[2] * _node_frame(other)[3] > frame[2] * frame[3]
            and _contains_frame(_node_frame(other), frame, margin=0.1)
        )
        max_depth = max(max_depth, depth)
    if max_depth > 2:
        hits["SLOP-02"].append({"bordered_card_nesting_depth": max_depth})

    # SLOP-03 · left-stripe rounded cards.
    for node in node_dicts:
        if node.get("kind") not in ("rect", "round_tile") or node.get("kind") == "hairline_rule":
            continue
        x, y, w, h = _node_frame(node)
        if not (1.0 <= w <= 8.0 and h >= 12.0):
            continue
        if not (node.get("fill_hex") or ""):
            continue
        for card in node_dicts:
            if card is node or card.get("kind") not in ("rect", "round_tile"):
                continue
            cx, cy, cw, ch = _node_frame(card)
            card_tokens = _name_tokens(card.get("name", ""))
            if card.get("kind") != "round_tile" and not (
                card_tokens & set(_BACKGROUND_CONTAINER_TOKENS)
            ):
                continue
            if cw < 60.0 or ch < 12.0:
                continue
            if abs(x - cx) <= 3.0 and abs(y - cy) <= 3.0 and abs(h - ch) <= max(3.0, 0.15 * ch):
                hits["SLOP-03"].append(
                    {"stripe": node.get("name", "rect"), "card": card.get("name", "card")}
                )
        if any(tok in _name_tokens(node.get("name", "")) for tok in ("left_stripe", "accent_stripe")):
            hits["SLOP-03"].append({"stripe": node.get("name", "rect")})

    # SLOP-04 · drop shadows.
    shadow_nodes = [
        node.get("name", "node")
        for node in node_dicts
        if _node_flag(
            node,
            "shadow",
            "has_shadow",
            "drop_shadow",
            "inner_shadow",
            "shadow_enabled",
        )
        or (
            isinstance(node.get("style"), dict)
            and any(k in node["style"] for k in ("shadow", "outerShdw", "innerShdw"))
        )
    ]
    if re.search(r"<a:(?:outerShdw|innerShdw)\b", slide_xml) or shadow_nodes:
        hits["SLOP-04"].append(
            {"xml": bool(re.search(r"<a:(?:outerShdw|innerShdw)\b", slide_xml)), "nodes": shadow_nodes}
        )

    # SLOP-05 · 3D chart enums.
    three_d_chart_nodes = [
        node.get("name", "node")
        for node in node_dicts
        if _node_flag(
            node,
            "is_3d",
            "chart_3d",
            "three_d_chart",
            "three_d",
            "is_3d_chart",
            "has_3d_chart",
        )
        or (
            isinstance(node.get("native_chart"), dict)
            and re.search(
                r"3d|cone|cylinder|pyramid|surface",
                str(node["native_chart"].get("chart_kind", "")),
                re.IGNORECASE,
            )
        )
    ]
    if re.search(
        r"<c:(?:view3D|chart3D|bar3D|pie3D|line3D|surface3D|area3D)\b|plotArea3D",
        slide_xml,
    ) or three_d_chart_nodes:
        hits["SLOP-05"].append({"nodes": three_d_chart_nodes})

    # SLOP-06 · glow halos.
    glow_nodes = [
        node.get("name", "node")
        for node in node_dicts
        if _node_flag(node, "glow", "has_glow", "glow_halo")
    ]
    if re.search(r"<a:glow\b", slide_xml) or glow_nodes:
        hits["SLOP-06"].append({"xml": bool(re.search(r"<a:glow\b", slide_xml)), "nodes": glow_nodes})

    # SLOP-07 · gradient text.
    gradient_text_nodes = []
    for node in node_dicts:
        for para in node.get("paragraphs") or []:
            if not isinstance(para, dict):
                continue
            for run in para.get("runs") or []:
                if isinstance(run, dict) and (
                    run.get("gradient") or run.get("fill_gradient") or run.get("text_gradient")
                ):
                    gradient_text_nodes.append(node.get("name", "node"))
    xml_gradient_text = bool(
        re.search(
            r"<a:(?:rPr|defRPr)\b[^>]*>.*?<a:gradFill\b.*?</a:(?:rPr|defRPr)>",
            slide_xml,
            re.DOTALL,
        )
    )
    if xml_gradient_text or gradient_text_nodes:
        hits["SLOP-07"].append({"nodes": gradient_text_nodes, "xml": xml_gradient_text})

    # SLOP-08 · emoji functional icons.
    emoji_hits: list[dict[str, str]] = []
    for path, text in _visible_strings(slide_dict if slide_dict else target):
        match = _EMOJI_RE.search(text)
        if match:
            emoji_hits.append({"field": path or "<root>", "emoji": match.group(0)})
    if emoji_hits:
        hits["SLOP-08"].append({"hits": emoji_hits[:10], "count": len(emoji_hits)})

    # SLOP-09 · raw <p:cxnSp> connectors.
    raw_connector_nodes = [
        node.get("name", "node")
        for node in node_dicts
        if node.get("kind") in ("connector", "cxnSp")
        or _node_flag(node, "raw_connector", "cxn_sp", "has_connector", "connector")
    ]
    if re.search(r"<p:cxnSp\b", all_xml) or raw_connector_nodes:
        hits["SLOP-09"].append(
            {"xml": bool(re.search(r"<p:cxnSp\b", all_xml)), "nodes": raw_connector_nodes}
        )

    # SLOP-10 · prefixed <ns0:Types> in [Content_Types].xml.
    prefixed_ct = bool(re.search(r"<ns\d+:Types\b", content_types_xml or ""))
    if prefixed_ct or (isinstance(data, dict) and data.get("content_types_prefixed")):
        hits["SLOP-10"].append({"prefixed_content_types": True})

    # SLOP-11 · CJK faux italic.
    cjk_italic_nodes: list[dict[str, Any]] = []
    for node in node_dicts:
        for para in node.get("paragraphs") or []:
            if not isinstance(para, dict):
                continue
            for run in para.get("runs") or []:
                if not isinstance(run, dict) or not run.get("italic"):
                    continue
                text = str(run.get("text", ""))
                if run.get("script") == "CJK" or _contains_cjk(text):
                    cjk_italic_nodes.append({"node": node.get("name", "node"), "text": text[:40]})
    xml_cjk_italic = False
    for run_match in re.finditer(r"<a:r\b[^>]*>(.*?)</a:r>", slide_xml, re.DOTALL):
        chunk = run_match.group(1)
        if not re.search(r'<a:rPr\b[^>]*\bi="(?:1|true)"', chunk, re.IGNORECASE):
            continue
        texts = re.findall(r"<a:t\b[^>]*>(.*?)</a:t>", chunk, re.DOTALL)
        if any(_contains_cjk(text) for text in texts):
            xml_cjk_italic = True
            break
    if cjk_italic_nodes or xml_cjk_italic:
        hits["SLOP-11"].append({"nodes": cjk_italic_nodes, "xml": xml_cjk_italic})

    # SLOP-12 · rubber-stretched table rows.
    stretched_rows: list[dict[str, Any]] = []
    for node in node_dicts:
        rows = node.get("table_rows")
        if isinstance(rows, list):
            for idx, row in enumerate(rows):
                if not isinstance(row, dict):
                    continue
                height_pt = row.get("height_pt")
                if height_pt is None and row.get("height_in") is not None:
                    height_pt = float(row["height_in"]) * 72.0
                lines = row.get("line_count", row.get("max_cell_lines", row.get("lines", 1)))
                if height_pt is not None and float(height_pt) > 0.75 * 72.0 and int(lines or 1) <= 2:
                    stretched_rows.append(
                        {"node": node.get("name", "table"), "row": idx, "height_pt": float(height_pt)}
                    )
        row_height = node.get("row_height_pt")
        if (
            row_height is not None
            and float(row_height) > 54.0
            and int(node.get("max_cell_lines", node.get("line_count", 1)) or 1) <= 2
        ):
            stretched_rows.append(
                {"node": node.get("name", "table"), "height_pt": float(row_height)}
            )
    for row_match in re.finditer(r"<a:tr\b([^>]*)>(.*?)</a:tr>", slide_xml, re.DOTALL):
        attrs, inner = row_match.group(1), row_match.group(2)
        h_match = re.search(r'\bh="(\d+)"', attrs)
        if not h_match:
            continue
        height_emu = int(h_match.group(1))
        if height_emu <= 0.75 * 914400:
            continue
        cells = re.findall(r"<a:tc\b[^>]*>(.*?)</a:tc>", inner, re.DOTALL)
        max_cell_lines = 1
        for cell in cells:
            cell_inner = re.search(r"<a:txBody\b[^>]*>(.*?)</a:txBody>", cell, re.DOTALL)
            cell_text = cell_inner.group(1) if cell_inner else cell
            lines = 1 + len(re.findall(r"<a:br\b", cell_text))
            max_cell_lines = max(max_cell_lines, lines)
        if max_cell_lines <= 2:
            stretched_rows.append({"xml_tr_height_emu": height_emu, "max_cell_lines": max_cell_lines})
    if stretched_rows:
        hits["SLOP-12"].append({"rows": stretched_rows[:10], "count": len(stretched_rows)})

    # SLOP-13 · pill-shaped rounded cards.
    pill_nodes: list[dict[str, Any]] = []
    for node in node_dicts:
        x, y, w, h = _node_frame(node)
        radius = node.get("corner_radius_pt")
        adj = node.get("ooxml_round_adj")
        is_pill = bool(node.get("pill"))
        if node.get("kind") == "round_tile" and radius is not None:
            if float(radius) > 10.0 or (min(w, h) > 0 and float(radius) >= 0.48 * min(w, h)):
                is_pill = True
        if adj is not None and int(adj) >= 25000:
            is_pill = True
        if is_pill:
            pill_nodes.append({"node": node.get("name", "round_tile"), "radius_pt": radius, "adj": adj})
    if pill_nodes:
        hits["SLOP-13"].append({"nodes": pill_nodes[:10]})

    # SLOP-14 · boxed chart frames.
    boxed_frames: list[dict[str, Any]] = []
    for node in node_dicts:
        tokens = _name_tokens(node.get("name", ""))
        has_box_token = bool(tokens & {"box", "frame", "border", "outline", "cage"})
        has_chart_token = bool(tokens & {"chart", "exhibit", "plot", "figure", "graphic"})
        if has_box_token and has_chart_token and (
            (node.get("stroke_width_pt") or 0) > 0 or node.get("kind") == "native_chart_slot"
        ):
            boxed_frames.append({"node": node.get("name", "node")})
        if _node_flag(node, "boxed_chart_frame", "chart_frame_border", "boxed"):
            boxed_frames.append({"node": node.get("name", "node")})
        if node.get("kind") == "native_chart_slot" and (node.get("stroke_width_pt") or 0) > 0:
            boxed_frames.append({"node": node.get("name", "chart")})
    if boxed_frames:
        hits["SLOP-14"].append({"frames": boxed_frames[:10]})

    # SLOP-15 · heavy vertical gridlines.
    vertical_rules = []
    for node in node_dicts:
        if node.get("kind") != "hairline_rule":
            continue
        x, y, w, h = _node_frame(node)
        tokens = _name_tokens(node.get("name", ""))
        if tokens & {"axis", "spine", "baseline", "zero", "yaxis", "stem", "stems", "leader"}:
            continue
        if w < h and h >= 36.0:
            vertical_rules.append(node.get("name", "rule"))
    if len(vertical_rules) > 2:
        hits["SLOP-15"].append({"vertical_rule_count": len(vertical_rules), "nodes": vertical_rules[:10]})
    for node in node_dicts:
        count = node.get("vertical_gridlines", node.get("gridlines_vertical"))
        if isinstance(count, int) and count > 2:
            hits["SLOP-15"].append({"node": node.get("name", "node"), "vertical_gridlines": count})
        if node.get("gridlines") is True and node.get("gridline_orientation") == "vertical":
            hits["SLOP-15"].append({"node": node.get("name", "node"), "vertical_gridlines": "enabled"})

    # SLOP-16 · rainbow category palette (>=5 chromatic hue families).
    chromatic_colors = [color for color, _node, _field in colors if _is_chromatic(color)]
    chromatic_hues = _hue_family_count(chromatic_colors)
    if chromatic_hues >= 5:
        hits["SLOP-16"].append(
            {"hue_families": chromatic_hues, "colors": sorted(set(chromatic_colors))}
        )

    # SLOP-17 · decorative gradient fill on shapes/background.
    gradient_nodes = [
        node.get("name", "node")
        for node in node_dicts
        if _node_flag(
            node,
            "gradient",
            "has_gradient",
            "fill_gradient",
            "gradient_fill",
        )
        or str(node.get("fill_type", "")).lower() == "gradient"
    ]
    xml_shape_gradient = bool(
        re.search(r"<p:spPr\b[^>]*>.*?<a:gradFill\b.*?</p:spPr>", slide_xml, re.DOTALL)
    ) or bool(re.search(r"<a:gradFill\b", slide_xml)) and not xml_gradient_text
    if gradient_nodes or xml_shape_gradient:
        hits["SLOP-17"].append({"nodes": gradient_nodes, "xml": xml_shape_gradient})

    # SLOP-18 · 3D shape bevel / scene3d.
    bevel_nodes = [
        node.get("name", "node")
        for node in node_dicts
        if _node_flag(
            node,
            "bevel",
            "has_bevel",
            "bevel3d",
            "three_d_shape",
            "sp3d",
            "scene3d",
        )
        or (isinstance(node.get("effects"), (list, tuple)) and "bevel" in [str(e).lower() for e in node["effects"]])
    ]
    if re.search(r"<a:(?:sp3d|scene3d|bevelT|bevelB|bevel)\b", slide_xml) or bevel_nodes:
        hits["SLOP-18"].append({"nodes": bevel_nodes})

    # SLOP-19 · <p:style> shape style leak.
    style_nodes = [
        node.get("name", "node")
        for node in node_dicts
        if _node_flag(node, "style_ref", "p_style", "style_leak", "has_style")
    ]
    if re.search(r"<p:style\b", slide_xml) or style_nodes:
        hits["SLOP-19"].append({"nodes": style_nodes, "xml": bool(re.search(r"<p:style\b", slide_xml))})

    # SLOP-20 · excessive font families.
    families, sizes, max_paragraphs = _collect_fonts_and_sizes(slide_dict.get("nodes") or [])
    if len(families) > 4:
        hits["SLOP-20"].append({"font_family_count": len(families), "families": sorted(families)})

    # SLOP-21 · too many font sizes.
    if len(sizes) > 8:
        hits["SLOP-21"].append({"font_size_count": len(sizes), "sizes": sorted(sizes)})

    # SLOP-22 · wall of bullets.
    if max_paragraphs > 7:
        hits["SLOP-22"].append({"max_paragraphs_in_textbox": max_paragraphs})

    # SLOP-23 · banned KaiTi font.
    kai_families = [
        family
        for family in families
        if any(tok in family for tok in ("kaiti", "楷体", "stkaiti", "dfkai", "simkai"))
    ]
    if kai_families:
        hits["SLOP-23"].append({"families": sorted(kai_families)})

    # SLOP-24 · action title too long (>2 lines / >36 CJK chars / >22 English words).
    title_candidates: list[str] = []
    if isinstance(slide_dict.get("action_title"), str):
        title_candidates.append(slide_dict["action_title"])
    for node in node_dicts:
        tokens = _name_tokens(node.get("name", ""))
        if tokens & {"action_title", "title", "headline"}:
            text = _node_all_text(node)
            if text.strip():
                title_candidates.append(text)
            if isinstance(node.get("line_count"), int) and node["line_count"] > 2:
                hits["SLOP-24"].append({"node": node.get("name", "title"), "line_count": node["line_count"]})
    for title in title_candidates:
        cjk_count = sum(1 for ch in title if _is_cjk(ch))
        word_count = len(re.findall(r"[A-Za-z0-9][A-Za-z0-9%.,+/-]*", title))
        explicit_lines = title.count("\n") + 1
        if explicit_lines > 2 or cjk_count > 36 or (cjk_count <= 4 and word_count > 22):
            hits["SLOP-24"].append(
                {"title": title[:120], "cjk_chars": cjk_count, "english_words": word_count, "lines": explicit_lines}
            )
            break

    # SLOP-25 · full-bleed saturated background.
    saturated_bg: list[dict[str, Any]] = []
    for node in node_dicts:
        if node.get("kind") not in ("rect", "round_tile"):
            continue
        x, y, w, h = _node_frame(node)
        if w * h < 0.85 * canvas_area:
            continue
        fill = node.get("fill_hex")
        if _is_high_sat(fill, min_sat=0.45, min_val=0.3):
            saturated_bg.append({"node": node.get("name", "background"), "fill_hex": fill})
    bg_hex = slide_dict.get("background_hex")
    if bg_hex and _is_high_sat(bg_hex, min_sat=0.45, min_val=0.3):
        saturated_bg.append({"node": "slide.background_hex", "fill_hex": bg_hex})
    if saturated_bg:
        hits["SLOP-25"].append({"backgrounds": saturated_bg[:5]})

    return {rule_id: found for rule_id, found in hits.items() if found}


def check_ai_slop(
    target: Any = None,
    *,
    slide: Any = None,
    pptx_path: Any = None,
    ooxml_parts: Mapping[str, str] | None = None,
    slide_id: str | None = None,
) -> list[GateIssue]:
    """Return deterministic GateIssue objects for every triggered slop rule."""
    issues: list[GateIssue] = []
    slide_dict = _as_dict(slide) if slide is not None else (
        _as_dict(target) if isinstance(target, dict) else {}
    )
    sid = slide_id or _slide_id(slide_dict) if slide_dict else (slide_id or "slide")
    hits = _compute_slop_hits(
        target, slide=slide, pptx_path=pptx_path, ooxml_parts=ooxml_parts
    )
    rule_by_id = {rule.id: rule for rule in SLOP_RULES}
    for rule_id in sorted(hits):
        rule = rule_by_id[rule_id]
        evidence = hits[rule_id]
        issues.append(
            GateIssue(
                rule.id,
                f"{rule.name}: {rule.description}",
                slide_id=sid,
                details={"rule": rule.name, "evidence": evidence},
            )
        )
    return issues


detect_ai_slop = check_ai_slop
check_slop = check_ai_slop
detect_slop = check_ai_slop
lie_factor = compute_lie_factor
validate_lie_factor = check_lie_factor
verify_lie_factor = check_lie_factor
compute_occupancy_grid = build_occupancy_grid
empty_belly_check = check_empty_belly


# ---------------------------------------------------------------------------
# Gate 2 entry point
# ---------------------------------------------------------------------------


def run_geometry_gate(
    deck_or_slide: Any,
    canvas: Any = None,
    *,
    tolerance: float = DEFAULT_LIE_TOLERANCE,
    check_overflow: bool = True,
    check_text_overflow: bool = True,
    check_collisions_enabled: bool = True,
    check_lie_factor_enabled: bool = True,
    check_occupancy: bool = True,
    check_density: bool = True,
    check_peer_fonts: bool = True,
    check_slop: bool = True,
    pptx_path: Any = None,
    ooxml_parts: Mapping[str, str] | None = None,
    slide_id: str | None = None,
) -> GateResult:
    """Run all Gate 2 geometry, density, Lie-Factor and 25-rule slop checks."""
    slides, resolved_canvas, deck_dict = _normalize_slides_canvas(deck_or_slide)
    if canvas is not None:
        resolved_canvas = _normalize_canvas(canvas)
    issues: list[GateIssue] = []
    metrics: dict[str, Any] = {
        "slides_checked": len(slides),
        "slop_rules_total": len(SLOP_RULES),
    }
    occupancy_metrics: list[dict[str, Any]] = []
    density_metrics: list[dict[str, Any]] = []
    overflow_count = 0
    text_overflow_count = 0
    collision_count = 0
    lie_count = 0
    data_metric_violations = 0
    data_metric_exemptions = 0
    data_metric_nodes = 0
    peer_font_mismatches = 0
    slop_count = 0
    for idx, slide in enumerate(slides, start=1):
        sid = slide_id or _slide_id(slide, f"slide-{idx:02d}")
        local_canvas = _normalize_canvas(slide.get("canvas") or resolved_canvas)
        if check_overflow:
            found = check_frame_overflow(slide, local_canvas, slide_id=sid)
            overflow_count += len(found)
            issues.extend(found)
        if check_text_overflow:
            found = check_text_box_overflow(slide, local_canvas, slide_id=sid)
            text_overflow_count += len(found)
            issues.extend(found)
        if check_collisions_enabled:
            found = check_collisions(slide, local_canvas, slide_id=sid)
            collision_count += len(found)
            issues.extend(found)
        if check_lie_factor_enabled:
            found = check_lie_factor(slide=slide, tolerance=tolerance, slide_id=sid)
            lie_count += len(found)
            issues.extend(found)
            _dm_issues, dm_metrics = _analyze_data_metric_lie_factor(
                slide,
                tolerance=min(float(tolerance), DATA_METRIC_LIE_TOLERANCE),
                slide_id=sid,
            )
            data_metric_violations += int(dm_metrics.get("data_metric_violations", 0))
            data_metric_exemptions += int(dm_metrics.get("axis_break_exemptions", 0))
            data_metric_nodes += int(dm_metrics.get("data_metric_nodes", 0))
        if check_occupancy:
            found, stats = check_empty_belly(
                slide, local_canvas, slide_id=sid
            )
            occupancy_metrics.append(stats)
            issues.extend(found)
        if check_density:
            found, density = _analyze_reading_deck_density(
                slide,
                local_canvas,
                slide_id=sid,
                apply_when_role_missing=False,
            )
            density_metrics.append(density)
            issues.extend(found)
        if check_peer_fonts:
            found = check_peer_font_harmony(slide, slide_id=sid)
            peer_font_mismatches += len(found)
            issues.extend(found)
        if check_slop:
            found = check_ai_slop(
                slide=slide,
                pptx_path=pptx_path,
                ooxml_parts=ooxml_parts,
                slide_id=sid,
            )
            slop_count += len(found)
            issues.extend(found)
    metrics["overflow_count"] = overflow_count
    metrics["text_box_overflows"] = text_overflow_count
    metrics["collision_count"] = collision_count
    metrics["lie_factor_violations"] = lie_count
    metrics["data_metric_nodes"] = data_metric_nodes
    metrics["data_metric_violations"] = data_metric_violations
    metrics["axis_break_exemptions"] = data_metric_exemptions
    metrics["peer_font_mismatches"] = peer_font_mismatches
    metrics["slop_hits"] = slop_count
    if density_metrics:
        metrics["reading_density"] = density_metrics
    if occupancy_metrics:
        metrics["occupancy"] = occupancy_metrics[0] if len(occupancy_metrics) == 1 else occupancy_metrics
    passed = not any(issue.severity == "error" for issue in issues)
    return GateResult(
        gate="gate2-geometry",
        passed=passed,
        issues=issues,
        checked_slides=len(slides),
        metrics=metrics,
    )


run_gate2 = run_geometry_gate
gate2 = run_geometry_gate
geometry_gate = run_geometry_gate


class GeometryGate:
    """Convenience facade around the Gate 2 functions."""

    run = staticmethod(run_geometry_gate)
    check_frame_overflow = staticmethod(check_frame_overflow)
    check_collisions = staticmethod(check_collisions)
    check_lie_factor = staticmethod(check_lie_factor)
    check_data_metric_lie_factor = staticmethod(check_data_metric_lie_factor)
    check_text_box_overflow = staticmethod(check_text_box_overflow)
    check_reading_deck_density = staticmethod(check_reading_deck_density)
    check_peer_font_harmony = staticmethod(check_peer_font_harmony)
    check_empty_belly = staticmethod(check_empty_belly)
    check_ai_slop = staticmethod(check_ai_slop)
    build_occupancy_grid = staticmethod(build_occupancy_grid)
