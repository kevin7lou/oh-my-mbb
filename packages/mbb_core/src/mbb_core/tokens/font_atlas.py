"""Host/PowerPoint font discovery, O(1) 1000-UPM width atlas, dual-script
tokenization and W3C ``clreq`` kinsoku line wrapping.

The hot measurement path is a single dict lookup per character, so warming the
atlas once lets hundreds of mixed CJK/Latin strings be measured in a few ms.
All work is local/offline; no network calls are made.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

from fontTools.ttLib import TTCollection, TTFont

__all__ = [
    "KINSOKU_NO_LINE_START",
    "KINSOKU_NO_LINE_END",
    "ScriptRun",
    "FontAtlas",
    "is_cjk_char",
    "wrap_kinsoku",
    "count_line_start_violations",
]

# W3C clreq: closing punctuation must never begin a line.
KINSOKU_NO_LINE_START = frozenset(
    "。、，；：？！）」』】〉》］｝〉〕〙％%…—～・"
)
# Opening punctuation / currency must never dangle at a line end.
KINSOKU_NO_LINE_END = frozenset("（「『【〈《［｛〔〘¥$€£")

_FONT_SEARCH_DIRS: tuple[str, ...] = (
    "/System/Library/Fonts",
    "/System/Library/Fonts/Supplemental",
    "/Library/Fonts",
    "/Applications/Microsoft PowerPoint.app/Contents/Resources/Fonts",
    "/Applications/Microsoft Office 16/Fonts",
    "/Applications/Keynote.app/Contents/Resources/Fonts",
)

# Representative CJK glyphs pre-warmed into the width table.  Any CJK codepoint
# not present falls back to the fullwidth default of 1000 UPM (correct for
# Han/Hiragino/PingFang fullwidth glyphs).
_CJK_SAMPLE = (
    "的一是在不了有和人这中大为上个国我以要他时来用们生到作地于出就分对成会可主发年动同工"
    "也能下过子说产种面而方后多定行学法所民得经十三之进着等部度家电力里如水化高自二理起小"
    "物现实加量都两体制机当使点从业本去把性好应开它合还因由其些然前外天政四日那社义事平形"
    "相全表间样与关各重新线内数正心反你明看原又么利比或但质气第向道命此变条只没结解问意建"
    "月公无系军很情者最立代想已通并提直题党程展五果料象员革位入常文总次品式活设及管特件长"
    "求老头基资边流路级少图山统接知较将组见计别她手角期根论运农指几九区强放决西被干做必战"
    "先回则任取据处队南给色光门即保治北造百规热领七海口东导器压志世金增争济阶油思术极交受"
    "联什认六共权收证改清己美再采转更单风切打白教速花带安场身车例真务具万每目至达走积示议"
    "声报斗完类八离华名确才科张信马节话米整空元况今集温传土许步群广石记需段研界拉林律叫且"
    "究观越织装影算低持音众书布复容儿须际商非验连断深难近矿千周委素技备半办青省列习响约支"
    "般史感劳便团往酸历市克何除消构府称太准精值号率族维划选标写存候毛亲快效斯院查江型眼王"
    "按格养易置派层片始却专状育厂京识适属圆包火住调满县局照参红细引听该铁价严龙飞中国经济"
    "增长市场策略消费者行为分析报告营业收入利润率同比环比复合增速基准情景敏感性测试"
    "．，、：；！？（）％￥"
)


def is_cjk_char(ch: str) -> bool:
    """True for Han / Kana / Hangul / CJK punctuation codepoints."""
    if not ch:
        return False
    cp = ord(ch[0])
    return (
        0x2E80 <= cp <= 0x2EFF  # CJK radicals supplement
        or 0x3000 <= cp <= 0x303F  # CJK symbols & punctuation
        or 0x3040 <= cp <= 0x30FF  # Hiragana + Katakana
        or 0x3400 <= cp <= 0x4DBF  # CJK ext A
        or 0x4E00 <= cp <= 0x9FFF  # CJK unified
        or 0xF900 <= cp <= 0xFAFF  # CJK compatibility
        or 0xAC00 <= cp <= 0xD7AF  # Hangul syllables
        or 0xFF01 <= cp <= 0xFF60  # Fullwidth forms
        or 0xFFE0 <= cp <= 0xFFE6
    )


@dataclass(frozen=True)
class ScriptRun:
    text: str
    script: str  # "LATIN_NUMERAL" | "CJK"
    italic: bool = False


def _family_name(font: TTFont) -> str:
    try:
        for rec in font["name"].names:
            if rec.nameID == 1:  # family
                try:
                    return rec.toUnicode()
                except Exception:
                    continue
    except Exception:
        pass
    return ""


FONT_ATLAS_CACHE_SCHEMA = "oh-my-mbb.font-atlas.v2"


@lru_cache(maxsize=1)
def discover_fonts() -> dict[str, str]:
    """Map lowercase font family name -> font file path (local filesystem)."""
    found: dict[str, str] = {}
    home = Path.home()
    dirs = list(_FONT_SEARCH_DIRS) + [
        str(home / "Library/Fonts"),
        str(home / ".local/share/fonts"),
    ]
    for directory in dirs:
        base = Path(directory)
        if not base.is_dir():
            continue
        for path in base.rglob("*"):
            suffix = path.suffix.lower()
            if suffix not in (".ttf", ".otf", ".ttc", ".ttcf"):
                continue
            try:
                if suffix == ".ttc":
                    coll = TTCollection(str(path), lazy=True)
                    names = [_family_name(f) for f in coll.fonts]
                else:
                    names = [_family_name(TTFont(str(path), lazy=True))]
            except Exception:
                continue
            for name in names:
                if name:
                    found.setdefault(name.lower(), str(path))
    return found


def resolve_font_path(name: str) -> str | None:
    """Resolve a font family name to a local path, tolerating stack suffixes."""
    fonts = discover_fonts()
    key = name.strip().lower()
    if key in fonts:
        return fonts[key]
    for family, path in fonts.items():
        if key in family or family in key:
            return path
    return None


def _open_font(
    path: str, preferred_family: str | None = None, *, bold: bool = False
) -> TTFont | None:
    try:
        if path.lower().endswith((".ttc", ".ttcf")):
            coll = TTCollection(path, lazy=True)
            target = (preferred_family or "").lower()
            candidates = [
                font for font in coll.fonts
                if not target or target in _family_name(font).lower()
            ] or list(coll.fonts)
            if bold:
                for font in candidates:
                    if "bold" in _family_name(font).lower():
                        return font
            return candidates[0] if candidates else None
        return TTFont(path, lazy=True)
    except Exception:
        return None


def _widths_upm(font: TTFont | None, codepoints: Iterable[int]) -> dict[int, float]:
    """Build a codepoint -> advance-width-in-1000-UPM table for one font."""
    if font is None:
        return {}
    try:
        cmap = font.getBestCmap() or {}
        metrics = font["hmtx"].metrics
        upm = font["head"].unitsPerEm or 1000
        scale = 1000.0 / float(upm)
    except Exception:
        return {}
    result: dict[int, float] = {}
    for cp in codepoints:
        glyph = cmap.get(cp)
        if glyph is None or glyph not in metrics:
            continue
        try:
            result[cp] = float(metrics[glyph][0]) * scale
        except Exception:
            continue
    return result


class FontAtlas:
    """Boot-time font discovery + 1000-UPM glyph advance-width cache."""

    def __init__(
        self,
        latin_font: str = "Arial",
        ea_font: str = "PingFang SC",
        *,
        cache_dir: str | Path | None = None,
        _skip_discovery: bool = False,
    ) -> None:
        self.latin_font = latin_font
        self.ea_font = ea_font
        self._cache_dir = Path(cache_dir) if cache_dir else None
        self._latin_widths: dict[tuple[bool, int], float] = {}
        self._ea_widths: dict[tuple[bool, int], float] = {}
        self._fast_widths: dict[bool, dict[str, float]] = {False: {}, True: {}}
        self._latin_font_obj: TTFont | None = None
        self._ea_font_obj: TTFont | None = None
        discovered_count = 0
        if not _skip_discovery:
            fonts = discover_fonts()
            discovered_count = len(fonts)

            latin_path = resolve_font_path(latin_font) or resolve_font_path("Helvetica")
            ea_path = (
                resolve_font_path(ea_font)
                or resolve_font_path("Hiragino Sans GB")
                or resolve_font_path("STHeiti")
            )
            self.latin_font_path = latin_path
            self.ea_font_path = ea_path
            self._latin_font_obj = _open_font(latin_path, latin_font) if latin_path else None
            self._ea_font_obj = _open_font(ea_path, ea_font) if ea_path else None

            for bold in (False, True):
                latin_obj = (
                    _open_font(latin_path, latin_font, bold=bold) if latin_path else None
                )
                ea_obj = _open_font(ea_path, ea_font, bold=bold) if ea_path else None
                for cp, width in _widths_upm(latin_obj, range(0x20, 0x7F)).items():
                    self._latin_widths[(bold, cp)] = width
                for cp, width in _widths_upm(
                    ea_obj, {ord(ch) for ch in _CJK_SAMPLE}
                ).items():
                    self._ea_widths[(bold, cp)] = width
                fast = self._fast_widths[bold]
                for (weight, cp), width in self._latin_widths.items():
                    if weight == bold:
                        fast[chr(cp)] = width
                for (weight, cp), width in self._ea_widths.items():
                    if weight == bold:
                        fast[chr(cp)] = width
        else:
            self.latin_font_path = None
            self.ea_font_path = None

        self.resolved_fonts: dict[str, Any] = {
            "latin": self.latin_font_path,
            "ea": self.ea_font_path,
            "discovered_count": discovered_count,
        }

    # -- measurement -------------------------------------------------------
    def _width_upm(self, ch: str, *, bold: bool = False) -> float:
        cp = ord(ch)
        cjk = is_cjk_char(ch)
        table = self._ea_widths if cjk else self._latin_widths
        key = (bool(bold), cp)
        width = table.get(key)
        if width is not None:
            return width
        # Lazy cmap + hmtx lookup for any symbol not in the warm table.
        font = self._ea_font_obj if cjk else self._latin_font_obj
        if font is not None:
            try:
                cmap = font.getBestCmap() or {}
                glyph = cmap.get(cp)
                if glyph is not None:
                    metric = font["hmtx"].metrics.get(glyph)
                    if metric is not None:
                        upm = font["head"].unitsPerEm or 1000
                        width = float(metric[0]) * 1000.0 / float(upm)
                        table[key] = width
                        self._fast_widths[bool(bold)][ch] = width
                        return width
            except Exception:
                pass
        fallback = 1000.0 if cjk else (278.0 if ch == " " else 556.0)
        table[key] = fallback
        self._fast_widths[bool(bold)][ch] = fallback
        return fallback

    def measure(self, text: str, size_pt: float = 10.0, *, bold: bool = False) -> float:
        """Measure text width in points using the warm 1000-UPM width tables."""
        if not text:
            return 0.0
        bold = bool(bold)
        widths = self._fast_widths[bold]
        try:
            total = sum(map(widths.__getitem__, text))
        except KeyError:
            total = 0.0
            for ch in text:
                width = widths.get(ch)
                if width is None:
                    width = self._width_upm(ch, bold=bold)
                total += width
        return total * size_pt / 1000.0

    def char_width_pt(self, ch: str, size_pt: float = 10.0, *, bold: bool = False) -> float:
        return self.measure(ch, size_pt, bold=bold)

    # -- dual-script tokenization -----------------------------------------
    def tokenize(
        self,
        text: str,
        *,
        size_pt: float = 10.0,
        color_hex: str = "#000000",
        bold: bool = False,
        latin_font: str | None = None,
        ea_font: str | None = None,
    ) -> list[Any]:
        """Split *text* into schema-valid ``DualScriptRun`` objects.

        Imported lazily to avoid a circular dependency with ``mbb_core.ir``.
        A CJK run is always emitted with ``italic=False`` (enforced again by
        ``DualScriptRun.__post_init__``).
        """
        from ..ir.nodes import DualScriptRun

        runs: list[Any] = []
        buf: list[str] = []
        current_script: str | None = None

        def flush() -> None:
            if not buf:
                return
            chunk = "".join(buf)
            runs.append(
                DualScriptRun(
                    text=chunk,
                    script=current_script or "LATIN_NUMERAL",  # type: ignore[arg-type]
                    latin_font=latin_font or self.latin_font,
                    ea_font=ea_font or self.ea_font,
                    size_pt=size_pt,
                    bold=bold,
                    italic=False,
                    color_hex=color_hex,
                )
            )
            buf.clear()

        for ch in text:
            script = "CJK" if is_cjk_char(ch) else "LATIN_NUMERAL"
            if current_script is None:
                current_script = script
            elif script != current_script:
                flush()
                current_script = script
            buf.append(ch)
        flush()
        return runs

    # -- cache -------------------------------------------------------------
    def save_cache(self, path: str | Path | None = None) -> Path:
        """Persist the warm width table to a local JSON sidecar."""
        import json

        target = Path(path) if path else (self._cache_dir / "font-atlas.json")
        if target.parent and not target.parent.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema": FONT_ATLAS_CACHE_SCHEMA,
            "latin_font": self.latin_font,
            "ea_font": self.ea_font,
            "latin_widths": [list(k) + [v] for k, v in self._latin_widths.items()],
            "ea_widths": [list(k) + [v] for k, v in self._ea_widths.items()],
            "fast_widths": {
                "0": self._fast_widths[False],
                "1": self._fast_widths[True],
            },
        }
        target.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return target

    @classmethod
    def from_cache(cls, path: str | Path) -> "FontAtlas":
        """Load a warm cache in O(1) without font discovery or rglob scans."""
        import json

        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        if payload.get("schema") != FONT_ATLAS_CACHE_SCHEMA:
            raise ValueError("Font atlas cache schema version mismatch")
        # _skip_discovery=True prevents discover_fonts()/rglob entirely.
        atlas = cls(payload["latin_font"], payload["ea_font"], _skip_discovery=True)
        for row in payload.get("latin_widths", []):
            bold, cp, width = row
            atlas._latin_widths[(bool(bold), int(cp))] = float(width)
        for row in payload.get("ea_widths", []):
            bold, cp, width = row
            atlas._ea_widths[(bool(bold), int(cp))] = float(width)
        fast = payload.get("fast_widths") or {}
        atlas._fast_widths[False] = dict(fast.get("0", {}))
        atlas._fast_widths[True] = dict(fast.get("1", {}))
        return atlas


_LATIN_WORD_RE = re.compile(r"[A-Za-z0-9$€¥%+.\-–/]+")


def _break_units(text: str) -> list[str]:
    """Atomic breakable units: whole Latin words and single CJK glyphs."""
    units: list[str] = []
    idx = 0
    while idx < len(text):
        match = _LATIN_WORD_RE.match(text, idx)
        if match:
            units.append(match.group(0))
            idx = match.end()
        else:
            units.append(text[idx])
            idx += 1
    return units


def wrap_kinsoku(
    text: str,
    *,
    atlas: FontAtlas | None = None,
    max_width_pt: float | None = None,
    max_chars: int | None = None,
    size_pt: float = 10.0,
) -> list[str]:
    """Greedy wrapper: whole Latin words + W3C ``clreq`` CJK kinsoku rules."""
    if not text:
        return []
    atlas = atlas or FontAtlas()
    if max_width_pt is None:
        limit = float(max_chars or 30) * size_pt
    else:
        limit = max_width_pt

    def width(unit: str) -> float:
        return atlas.measure(unit, size_pt) if max_width_pt is not None else \
            float(len(unit)) * size_pt

    lines: list[str] = []
    current: list[str] = []
    current_w = 0.0

    for unit in _break_units(text):
        unit_w = width(unit)
        head, tail = unit[0], unit[-1]
        is_word = len(unit) > 1 and not is_cjk_char(head)
        if current and current_w + unit_w > limit:
            if head in KINSOKU_NO_LINE_START:
                # Closing punctuation must never start a line: allow overflow.
                current.append(unit)
                current_w += unit_w
                continue
            if current[-1][-1] in KINSOKU_NO_LINE_END:
                carried = current.pop()
                lines.append("".join(current))
                current = [carried, unit]
                current_w = width(carried) + unit_w
                continue
            if is_word and unit_w <= limit:
                lines.append("".join(current))
                current, current_w = [unit], unit_w
                continue
            if is_word and unit_w > limit:
                # Fallback: only an over-long single word may break mid-word.
                for ch in unit:
                    cw = width(ch)
                    if current and current_w + cw > limit:
                        lines.append("".join(current))
                        current, current_w = [ch], cw
                    else:
                        current.append(ch)
                        current_w += cw
                continue
            lines.append("".join(current))
            current, current_w = [unit], unit_w
        elif unit.isspace() and not current:
            continue
        else:
            current.append(unit)
            current_w += unit_w

    if current:
        lines.append("".join(current))
    return lines


def count_line_start_violations(lines: Iterable[str]) -> int:
    """Count wrapped lines that illegally begin with closing punctuation."""
    return sum(1 for line in lines if line and line[0] in KINSOKU_NO_LINE_START)
