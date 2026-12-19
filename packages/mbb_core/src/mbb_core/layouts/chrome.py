"""Profile-specific page chrome with strict, non-overlapping Y-bands.

Reference ``16:9`` canvas (``960 x 540 pt``) — every band is coordinate-locked
and scales proportionally with canvas height (``4:3`` and ``1:1`` share the
same ``540 pt`` height):

======================  ==========================  =============
Band                    Y range (pt)                Height (pt)
======================  ==========================  =============
Top editorial rule      ``14.0 .. 15.5``            1.5 pt  (``economist-editorial`` only)
``L0`` breadcrumb       ``18.0 .. 30.0``            12 pt   (+ page index / ``status_sticker``)
``L1`` Action Title     ``33.0 .. 71.0``            38 pt   (max 2 lines)
``L2`` Unit line        ``73.0 .. 87.0``            14 pt
Header divider          ``90.0``                    0.5 pt
``L3`` Safe drawable    ``94.0 .. 492.0``           398 pt
``L4`` So-What strip    ``494.0 .. 514.0``          20 pt   (optional)
``L5`` Provenance bar   ``518.0 .. 531.0``          13 pt
======================  ==========================  =============
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..ir.nodes import (
    Canvas,
    DualScriptRun,
    FramePt,
    Paragraph,
    SceneNode,
    hairline_rule,
    rect,
    textbox,
)
from ..tokens.font_atlas import is_cjk_char
from ..tokens.profiles import StyleProfile

__all__ = [
    "ChromeLayout",
    "CHROME_BANDS_16_9",
    "CHROME_MICRO_PT",
    "CHROME_BODY_PT",
    "CHROME_TITLE_PT",
    "CHROME_TITLE_LEADING",
    "STATUS_STICKERS",
    "chrome_bands",
    "split_script_runs",
    "build_chrome",
    "add_chrome",
    "speaker_notes",
    "unit_line_node",
]

REFERENCE_HEIGHT = 540.0

#: ``band_name -> (y, height)`` in points on the 960 x 540 reference canvas.
CHROME_BANDS_16_9: dict[str, tuple[float, float]] = {
    "top_rule": (14.0, 1.5),
    "L0": (18.0, 12.0),
    "L1": (33.0, 38.0),
    "L2": (73.0, 14.0),
    "divider": (90.0, 0.5),
    "L3": (94.0, 398.0),
    "L4": (494.0, 20.0),
    "footer_rule": (516.0, 0.5),
    "L5": (518.0, 13.0),
}

STATUS_STICKERS: tuple[str, ...] = (
    "DRAFT",
    "PRELIMINARY",
    "ILLUSTRATIVE",
    "WORK IN PROGRESS",
    "CONFIDENTIAL",
    "INTERNAL",
)

#: Unified chrome type ramp — only three sizes slide-wide (SLOP-21 safe):
#: 8.0pt micro (breadcrumb / index / sticker / provenance / so-what kicker),
#: 10.5pt body (unit line / so-what copy), 18.0pt title (L1 Action Title).
CHROME_MICRO_PT = 8.0
CHROME_BODY_PT = 10.5
CHROME_TITLE_PT = 18.0
#: 2 lines at 18.0pt x 1.04 leading = 37.44pt, inside the 38pt L1 band (zero officecli overflow).
CHROME_TITLE_LEADING = 1.04
#: Rare fallback sizes used only when an over-long title would wrap past two lines.
_TITLE_SHRINK_STEPS: tuple[float, ...] = (18.0, 16.5, 15.0, 13.5, 12.0, 10.5)


@dataclass
class ChromeLayout:
    header: list[SceneNode]
    footer: list[SceneNode]
    content_frame: FramePt
    bands: dict[str, tuple[float, float]] = field(default_factory=dict)


def chrome_bands(canvas: Canvas) -> dict[str, tuple[float, float]]:
    """Return ``name -> (y_top, y_bottom)`` edges for *canvas* (height-scaled)."""
    sy = canvas.height_pt / REFERENCE_HEIGHT
    out: dict[str, tuple[float, float]] = {}
    for name, (y, hh) in CHROME_BANDS_16_9.items():
        out[name] = (round(y * sy, 3), round((y + hh) * sy, 3))
    return out


def speaker_notes(script: str, transition: str) -> str:
    """SOP-stable ``[Script] + [Transition]`` speaker-note split."""
    return f"[Script] {script.strip()}\n[Transition] {transition.strip()}"


def split_script_runs(
    text: str,
    *,
    size_pt: float,
    color_hex: str,
    latin_font: str,
    ea_font: str,
    bold: bool = False,
    tracking_em: float = 0.0,
) -> list[DualScriptRun]:
    """Tokenize *text* into CJK vs Latin/numeral ``DualScriptRun`` spans.

    Digits, punctuation and Latin bind to ``latin_font``; every CJK ideograph
    binds to ``ea_font`` (with ``italic=False`` enforced by the IR schema).
    """
    runs: list[DualScriptRun] = []
    buf: list[str] = []
    current: str | None = None
    for ch in str(text):
        script = "CJK" if is_cjk_char(ch) else "LATIN_NUMERAL"
        if current is None:
            current = script
        elif script != current:
            runs.append(
                DualScriptRun(
                    "".join(buf), current, latin_font, ea_font,
                    size_pt, color_hex, bold=bold, tracking_em=tracking_em,
                )
            )
            buf = []
            current = script
        buf.append(ch)
    if buf:
        runs.append(
            DualScriptRun(
                "".join(buf), current or "LATIN_NUMERAL", latin_font, ea_font,
                size_pt, color_hex, bold=bold, tracking_em=tracking_em,
            )
        )
    return runs


def _muted_color(profile: StyleProfile) -> str:
    if profile.id == "monochrome-minimal":
        return "#8E8E8E"
    if profile.id == "economist-editorial":
        return "#758D99"
    return "#758D99"


def _divider_color(profile: StyleProfile) -> str:
    return "#C1C1C1" if profile.id == "monochrome-minimal" else "#D8DDE2"


def unit_line_node(
    name: str,
    frame: FramePt,
    profile: StyleProfile,
    *,
    metric: str = "",
    unit: str = "",
    period: str = "",
) -> SceneNode:
    """T3 Unit Line: bold metric + muted unit/period, dual-script tokenized."""
    size = CHROME_BODY_PT
    full_text = " ".join(p for p in (metric, unit, period) if p)
    if full_text and _measure_text(full_text, size, bold=True) > frame.w * 0.92:
        size = CHROME_MICRO_PT
    latin = profile.fonts.body_latin_primary
    ea = profile.fonts.body_ea_primary
    runs: list[DualScriptRun] = []
    if metric:
        runs.extend(
            split_script_runs(
                metric + " ", size_pt=size, color_hex=profile.primary_ink_hex,
                latin_font=latin, ea_font=ea, bold=True,
            )
        )
    if unit:
        runs.extend(
            split_script_runs(
                unit + " ", size_pt=size, color_hex=_muted_color(profile),
                latin_font=latin, ea_font=ea,
            )
        )
    if period:
        runs.extend(
            split_script_runs(
                period, size_pt=size, color_hex=_muted_color(profile),
                latin_font=latin, ea_font=ea,
            )
        )
    if not runs:
        runs = split_script_runs(
            " ", size_pt=size, color_hex=profile.primary_ink_hex,
            latin_font=latin, ea_font=ea,
        )
    para = Paragraph(runs=runs, align="LEFT", leading_mult=1.08)
    return textbox(
        name, frame, paragraphs=[para], valign="MIDDLE",
        latin_font=latin, ea_font=ea,
    )


def _measure_text(text: str, size_pt: float, *, bold: bool = False, tracking_em: float = 0.0) -> float:
    total = 0.0
    for ch in text:
        if is_cjk_char(ch):
            total += 1.0
        elif ch == " ":
            total += 0.32
        elif ch.isupper() or ch.isdigit():
            total += 0.68
        else:
            total += 0.57
    return total * size_pt * (1.05 if bold else 1.0) + tracking_em * size_pt * len(text)


def _title_units(text: str) -> list[str]:
    """Atomic wrap units: whole Latin words (with trailing space) + single CJK ideographs."""
    units: list[str] = []
    buf = ""

    def flush() -> None:
        nonlocal buf
        if buf:
            units.append(buf)
            buf = ""

    for ch in text:
        if is_cjk_char(ch):
            flush()
            units.append(ch)
        elif ch == " ":
            buf += " "
            flush()
        else:
            buf += ch
    flush()
    return units


def _title_unit_width(unit: str, size_pt: float) -> float:
    """Advance width of one wrap unit: CJK = 1.0 em, Latin/numeral = measured bold + 3 %."""
    cjk = sum(1 for ch in unit if is_cjk_char(ch))
    rest = "".join(ch for ch in unit if not is_cjk_char(ch))
    width = cjk * size_pt
    if rest:
        width += _measure_text(rest, size_pt, bold=True) * 1.03
    return width


def _estimated_title_lines(text: str, max_w: float, size_pt: float) -> int:
    """Conservative greedy line count used to keep the L1 Action Title within 2 lines."""
    units = _title_units(str(text))
    if not units:
        return 0
    lines = 1
    cur = 0.0
    for unit in units:
        uw = _title_unit_width(unit, size_pt)
        if cur > 0.0 and cur + uw > max_w:
            lines += 1
            cur = _title_unit_width(unit.lstrip(), size_pt)
        else:
            cur += uw
        while cur > max_w:
            lines += 1
            cur -= max_w
    return lines


def _fit_title_size(text: str, max_w: float, *, base: float = CHROME_TITLE_PT) -> float:
    """18.0pt unless the title would overflow the two-line L1 band, then step down."""
    for size in _TITLE_SHRINK_STEPS:
        if size > base:
            continue
        if _estimated_title_lines(text, max_w * 0.985, size) <= 2:
            return size
    return _TITLE_SHRINK_STEPS[-1]


def build_chrome(
    profile: StyleProfile,
    canvas: Canvas,
    *,
    section_tracker: str = "",
    action_title: str = "",
    metric: str = "",
    unit: str = "",
    period: str = "",
    provenance: str = "",
    slide_number: int = 1,
    status_sticker: str = "",
    english_subtitle: str = "",
    so_what: str = "",
) -> ChromeLayout:
    """Build coordinate-locked chrome for any profile and canvas ratio."""
    w, h = canvas.width_pt, canvas.height_pt
    sy = h / REFERENCE_HEIGHT
    bands = chrome_bands(canvas)

    def band(name: str) -> tuple[float, float]:
        """Return ``(y_top, height)`` for *name* on this canvas."""
        y, hh = CHROME_BANDS_16_9[name]
        return y * sy, hh * sy

    margin = round(min(w, h) * 0.048, 2)
    cw = w - 2 * margin
    latin_body = profile.fonts.body_latin_primary
    ea_body = profile.fonts.body_ea_primary
    latin_head = profile.fonts.headline_latin_primary
    ea_head = profile.fonts.headline_ea_primary
    muted = _muted_color(profile)
    ink = profile.primary_ink_hex

    is_editorial = profile.id == "economist-editorial"
    is_mono = profile.id == "monochrome-minimal"
    header: list[SceneNode] = []
    footer: list[SceneNode] = []

    # ------------------------------------------------------------------
    # Top editorial red tag + 1.5pt rule (economist-editorial ONLY)
    # ------------------------------------------------------------------
    if is_editorial:
        tag_y = 4.0 * sy
        header.append(
            rect("chrome.top_tag", (margin, tag_y, min(39.6, w * 0.09), 6.5 * sy), "#E3120B")
        )
        rule_y, _ = band("top_rule")
        header.append(
            hairline_rule(
                "chrome.top_rule", margin, rule_y, w - margin, rule_y,
                "#E3120B", width_pt=1.5,
            )
        )

    # ------------------------------------------------------------------
    # L0 · breadcrumb / bilingual subtitle + top-right index & sticker
    # ------------------------------------------------------------------
    y0, h0 = band("L0")
    sticker = str(status_sticker or "").strip().upper()
    right_reserved = 28.0
    if sticker:
        sw = min(
            cw * 0.34,
            max(56.0, _measure_text(sticker, CHROME_MICRO_PT, bold=True, tracking_em=0.10) + 18.0),
        )
        sx = w - margin - sw
        header.append(
            rect(
                "chrome.status_sticker", (sx, y0, sw, h0),
                profile.canvas_ground_hex, stroke_hex=ink, stroke_width_pt=0.75,
            )
        )
        header.append(
            textbox(
                "chrome.status_sticker.text", (sx + 3.0, y0, sw - 6.0, h0),
                runs=split_script_runs(
                    sticker, size_pt=CHROME_MICRO_PT, color_hex=ink,
                    latin_font=latin_body, ea_font=ea_body, bold=True, tracking_em=0.10,
                ),
                align="CENTER", valign="MIDDLE", leading_mult=1.0,
                latin_font=latin_body, ea_font=ea_body,
            )
        )
        right_reserved = sw + 6.0 + 28.0

    index_x = (w - margin - right_reserved) if sticker else (w - margin - 28.0)
    header.append(
        textbox(
            "chrome.page_index", (index_x, y0, 28.0, h0),
            text=f"{slide_number:02d}", size_pt=CHROME_MICRO_PT, color_hex=muted,
            align="RIGHT", valign="MIDDLE", bold=False, leading_mult=1.0,
            latin_font=latin_body, ea_font=ea_body,
        )
    )

    tracker_w = max(20.0, cw - right_reserved - 10.0)
    if is_mono:
        subtitle = (english_subtitle or section_tracker or "").strip()
        if subtitle:
            header.append(
                textbox(
                    "chrome.english_subtitle", (margin, y0, tracker_w, h0),
                    runs=split_script_runs(
                        subtitle.upper() if subtitle.isascii() else subtitle,
                        size_pt=CHROME_MICRO_PT, color_hex=muted,
                        latin_font=latin_body, ea_font=ea_body,
                        bold=False, tracking_em=0.12,
                    ),
                    align="LEFT", valign="MIDDLE", leading_mult=1.0,
                    latin_font=latin_body, ea_font=ea_body,
                )
            )
    elif section_tracker:
        header.append(
            textbox(
                "chrome.section_tracker", (margin, y0, tracker_w, h0),
                runs=split_script_runs(
                    section_tracker, size_pt=CHROME_MICRO_PT, color_hex=muted,
                    latin_font=latin_body, ea_font=ea_body, bold=True,
                ),
                align="LEFT", valign="MIDDLE", leading_mult=1.0,
                latin_font=latin_body, ea_font=ea_body,
            )
        )
    if is_mono:
        rule_y = 31.5 * sy
        header.append(
            hairline_rule(
                "chrome.header_rule", margin, rule_y, w - margin, rule_y,
                "#C1C1C1", width_pt=0.5,
            )
        )

    # ------------------------------------------------------------------
    # L1 · Action Title (max 2 lines, 38pt band)
    # ------------------------------------------------------------------
    y1, h1 = band("L1")
    if action_title:
        # v2.0: unified 18.0pt title at 1.04 leading -> 2 lines = 37.44pt <= 38pt L1
        # band, so real ``officecli view issues`` reports zero overflow.
        title_size = _fit_title_size(action_title, cw - 2.0, base=CHROME_TITLE_PT)
        header.append(
            textbox(
                "chrome.action_title", (margin, y1, cw, h1),
                runs=split_script_runs(
                    action_title, size_pt=title_size, color_hex=ink,
                    latin_font=latin_head, ea_font=ea_head, bold=True,
                ),
                align="LEFT", valign="MIDDLE",
                latin_font=latin_head, ea_font=ea_head, leading_mult=CHROME_TITLE_LEADING,
            )
        )

    # ------------------------------------------------------------------
    # L2 · Metric / Unit / Period unit line
    # ------------------------------------------------------------------
    y2, h2 = band("L2")
    if metric or unit or period:
        header.append(
            unit_line_node(
                "chrome.unit_line", FramePt(margin, y2, cw, h2),
                profile, metric=metric, unit=unit, period=period,
            )
        )

    # header divider (sits between L2 and L3)
    y_div, _ = band("divider")
    header.append(
        hairline_rule(
            "chrome.header_divider", margin, y_div, w - margin, y_div,
            _divider_color(profile), width_pt=0.5,
        )
    )

    # ------------------------------------------------------------------
    # L4 · optional So-What strip (494..514)
    # ------------------------------------------------------------------
    if so_what:
        y4, h4 = band("L4")
        footer.append(
            rect("chrome.so_what.strip", (margin, y4, cw, h4), profile.recessed_surface_hex)
        )
        kicker = "SO WHAT  ·  "
        copy_pt = CHROME_BODY_PT
        if _measure_text(kicker + so_what, copy_pt, bold=True) > (cw - 16.0) * 0.98:
            copy_pt = CHROME_MICRO_PT  # long ask wraps to at most 2 x 8pt lines inside 20pt
        runs = split_script_runs(
            kicker, size_pt=CHROME_MICRO_PT, color_hex=muted,
            latin_font=latin_body, ea_font=ea_body, bold=True, tracking_em=0.08,
        )
        runs.extend(
            split_script_runs(
                so_what, size_pt=copy_pt, color_hex=ink,
                latin_font=latin_body, ea_font=ea_body, bold=True,
            )
        )
        footer.append(
            textbox(
                "chrome.so_what", (margin + 8.0, y4, cw - 16.0, h4),
                paragraphs=[Paragraph(runs=runs, align="LEFT", leading_mult=1.0)],
                valign="MIDDLE",
                latin_font=latin_body, ea_font=ea_body,
            )
        )

    # ------------------------------------------------------------------
    # L5 · provenance / source bar (518..531)
    # ------------------------------------------------------------------
    y5, h5 = band("L5")
    if is_mono:
        y_fr, _ = band("footer_rule")
        footer.append(
            hairline_rule(
                "chrome.footer_rule", margin, y_fr, w - margin, y_fr,
                "#C1C1C1", width_pt=0.5,
            )
        )
    if provenance:
        footer.append(
            textbox(
                "chrome.provenance", (margin, y5, cw, h5),
                runs=split_script_runs(
                    provenance, size_pt=CHROME_MICRO_PT, color_hex=muted,
                    latin_font=latin_body, ea_font=ea_body,
                ),
                align="LEFT", valign="MIDDLE", leading_mult=1.0,
                latin_font=latin_body, ea_font=ea_body,
            )
        )

    # ------------------------------------------------------------------
    # L3 · drawable safe zone (94..492)
    # ------------------------------------------------------------------
    y3, h3 = band("L3")
    content_frame = FramePt(margin, y3, cw, h3)
    return ChromeLayout(header=header, footer=footer, content_frame=content_frame, bands=bands)


add_chrome = build_chrome
