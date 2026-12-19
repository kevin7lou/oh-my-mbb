"""Nuclear post-save OOXML cleanroom sanitizer (100% local ZIP rewrite).

Sanitization rules:

1. Purge ``<p:style>`` from generated shapes.
2. Purge theme/effect shadows and 3D nodes.
3. Unprefixed ``[Content_Types].xml`` default namespace.
4. Dual-script run binding + CJK anti-italic fuse (``i="0"``).
5. Zero ``<p:cxnSp>`` connectors; deterministic chart axis IDs.

Apache-2.0 attribution: the cleanroom sanitization *concept* follows
likaku/Mck-ppt-design-skill (Copyright (C) 2024-2026 Kaku Li); this
implementation is original clean-room code with no copied source.
"""

from __future__ import annotations

import os
import re
import shutil
import zipfile
from pathlib import Path
from typing import Any

from lxml import etree

from ..tokens.font_atlas import is_cjk_char

__all__ = ["sanitize_pptx", "verify_pptx", "CleanroomReport"]

_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
_NS = {"a": _A, "p": _P}

_STYLE_RE = re.compile(rb"<p:style\b.*?</p:style>", re.DOTALL)
_CXN_SP_RE = re.compile(rb"<p:cxnSp\b.*?</p:cxnSp>", re.DOTALL)
_EFFECT_BLOCK_RE = re.compile(
    rb"<a:(?:effectLst|effectDag)\b.*?</a:(?:effectLst|effectDag)>", re.DOTALL
)
_EFFECT_SELF_RE = re.compile(
    rb"<a:(?:outerShdw|innerShdw|scene3d|sp3d|glow|reflection|softEdge)\b[^>]*/>"
)
_AXIS_RE = re.compile(rb'(<c:(?:axId|crossAx)\s+val=")(-?\d+)(")', re.DOTALL)
_NS_PREFIX_RE = re.compile(rb"(</?)(?:ns\d+):")

_CJK_ITALIC_FAIL = 'i="1"'


class CleanroomReport(dict):
    """Plain dict with convenient pass/fail helpers."""

    @property
    def clean(self) -> bool:
        return (
            self.get("p_style", 0) == 0
            and self.get("p_cxnSp", 0) == 0
            and self.get("cjk_italic", 0) == 0
            and not self.get("content_types_prefixed", False)
        )


def _count(pattern: bytes, data: bytes) -> int:
    return len(re.findall(pattern, data))


def _fix_runs(xml_data: bytes) -> tuple[bytes, int]:
    """Force i="0", bind latin/ea faces, and count illegal CJK italics."""
    try:
        root = etree.fromstring(xml_data)
    except etree.XMLSyntaxError:
        return xml_data, 0
    bad = 0
    changed = False
    for run in root.iter(f"{{{_A}}}r"):
        text = "".join(t.text or "" for t in run.findall(f"{{{_A}}}t"))
        is_cjk = any(is_cjk_char(ch) for ch in text)
        rpr = run.find(f"{{{_A}}}rPr")
        if rpr is None:
            rpr = etree.Element(f"{{{_A}}}rPr")
            run.insert(0, rpr)
            changed = True
        if is_cjk:
            if rpr.get("i") == "1":
                bad += 1
            if rpr.get("i") != "0":
                rpr.set("i", "0")
                changed = True
        if rpr.find(f"{{{_A}}}latin") is None:
            latin = etree.Element(f"{{{_A}}}latin")
            latin.set("typeface", "Arial")
            _insert_before_cs(rpr, latin)
            changed = True
        if rpr.find(f"{{{_A}}}ea") is None:
            ea = etree.Element(f"{{{_A}}}ea")
            ea.set("typeface", "PingFang SC")
            _insert_before_cs(rpr, ea)
            changed = True
    if not changed:
        return xml_data, bad
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True), bad


def _insert_before_cs(rpr: etree._Element, child: etree._Element) -> None:
    cs = rpr.find(f"{{{_A}}}cs")
    if cs is not None:
        cs.addprevious(child)
    else:
        rpr.append(child)


def _fix_chart_axis_ids(xml_data: bytes, mapping: dict[bytes, bytes]) -> bytes:
    def replace(match: re.Match[bytes]) -> bytes:
        value = match.group(2)
        if value.startswith(b"-"):
            if value not in mapping:
                mapping[value] = str(100000001 + len(mapping)).encode("ascii")
            value = mapping[value]
        return match.group(1) + value + match.group(3)

    return _AXIS_RE.sub(replace, xml_data)


def _fix_content_types(xml_data: bytes) -> tuple[bytes, bool]:
    if not _NS_PREFIX_RE.search(xml_data):
        return xml_data, False
    fixed = _NS_PREFIX_RE.sub(rb"\1", xml_data)
    if b'xmlns="http://schemas.openxmlformats.org/package/2006/content-types"' not in fixed:
        fixed = fixed.replace(
            b"<Types ",
            b'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types" ',
            1,
        )
    return fixed, True


def _suppress_master_shapes(xml_data: bytes) -> tuple[bytes, bool]:
    """Set ``showMasterSp="0"`` on slides that carry no placeholders.

    This kills the ghost master date/page number on default-template decks
    while leaving genuine client-master inheritance untouched.
    """
    try:
        root = etree.fromstring(xml_data)
    except etree.XMLSyntaxError:
        return xml_data, False
    if root.tag != f"{{{_P}}}sld":
        return xml_data, False
    placeholders = root.findall(f".//{{{_P}}}ph")
    if placeholders:
        return xml_data, False
    if root.get("showMasterSp") == "0":
        return xml_data, False
    root.set("showMasterSp", "0")
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True), True


def _clean_theme(xml_data: bytes) -> bytes:
    """Strip 3D/shadow nodes while keeping every effectStyle schema-valid."""
    try:
        root = etree.fromstring(xml_data)
    except etree.XMLSyntaxError:
        return _EFFECT_SELF_RE.sub(b"", xml_data)
    forbidden = {
        f"{{{_A}}}{tag}"
        for tag in ("scene3d", "sp3d", "outerShdw", "innerShdw", "glow",
                    "reflection", "softEdge", "blur", "fillOverlay")
    }
    effect_tags = {f"{{{_A}}}effectLst", f"{{{_A}}}effectDag"}
    for effect_style in root.iter(f"{{{_A}}}effectStyle"):
        for child in list(effect_style):
            if child.tag in forbidden:
                effect_style.remove(child)
            elif child.tag in effect_tags:
                # Keep an empty effectLst so effectStyle stays schema-valid.
                for grandchild in list(child):
                    child.remove(grandchild)
                if child.tag != f"{{{_A}}}effectLst":
                    effect_style.remove(child)
        if len(effect_style) == 0:
            etree.SubElement(effect_style, f"{{{_A}}}effectLst")
    for element in list(root.iter()):
        if element.tag in forbidden and element.getparent() is not None:
            element.getparent().remove(element)
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def _scan_part(name: str, data: bytes, mapping: dict[bytes, bytes]) -> tuple[bytes, dict[str, int]]:
    stats: dict[str, int] = {}
    original = data
    data = _STYLE_RE.sub(b"", data)
    stats["p_style"] = _count(rb"<p:style\b", original)
    stats["p_cxnSp"] = _count(rb"<p:cxnSp\b", original)
    # Client masters/layouts may carry connector shapes; the cleanroom emits
    # zero p:cxnSp everywhere, including inherited template parts.
    data = _CXN_SP_RE.sub(b"", data)

    if name.startswith("ppt/theme/"):
        original_effects = _count(rb"<a:(?:outerShdw|innerShdw|scene3d|sp3d)\b", data)
        data = _clean_theme(data)
        stats["theme_effects"] = original_effects
    if name.startswith("ppt/slides/slide") and name.endswith(".xml"):
        data, bad = _fix_runs(data)
        stats["cjk_italic"] = bad
        data, suppressed = _suppress_master_shapes(data)
        stats["master_shapes_suppressed"] = int(suppressed)
    if name.startswith("ppt/charts/chart") and name.endswith(".xml"):
        data = _fix_chart_axis_ids(data, mapping)
    if name == "[Content_Types].xml":
        data, prefixed = _fix_content_types(data)
        stats["content_types_prefixed"] = int(prefixed)
    return data, stats


def verify_pptx(path: str | Path) -> CleanroomReport:
    """Read-only hygiene verification of an existing PPTX."""
    report = CleanroomReport(
        p_style=0, p_cxnSp=0, cjk_italic=0,
        content_types_prefixed=False, chart_axis_ids_fixed=0, parts=0,
    )
    with zipfile.ZipFile(str(path)) as archive:
        for name in archive.namelist():
            if not name.endswith(".xml"):
                continue
            report["parts"] += 1
            data = archive.read(name)
            report["p_style"] += _count(rb"<p:style\b", data)
            report["p_cxnSp"] += _count(rb"<p:cxnSp\b", data)
            if name.startswith("ppt/slides/slide") and name.endswith(".xml"):
                try:
                    root = etree.fromstring(data)
                except etree.XMLSyntaxError:
                    continue
                for run in root.iter(f"{{{_A}}}r"):
                    text = "".join(t.text or "" for t in run.findall(f"{{{_A}}}t"))
                    rpr = run.find(f"{{{_A}}}rPr")
                    if rpr is not None and rpr.get("i") == "1" and any(is_cjk_char(c) for c in text):
                        report["cjk_italic"] += 1
            if name == "[Content_Types].xml":
                report["content_types_prefixed"] = bool(_NS_PREFIX_RE.search(data))
            if name.startswith("ppt/charts/chart") and name.endswith(".xml"):
                report["chart_axis_ids_fixed"] += _count(rb'<c:(?:axId|crossAx)\s+val="-', data)
    return report


def sanitize_pptx(
    path: str | Path,
    *,
    output_path: str | Path | None = None,
    verify: bool = True,
) -> CleanroomReport:
    """Rewrite *path* in place (or to *output_path*) enforcing all five laws."""
    source = Path(path)
    target = Path(output_path) if output_path else source
    tmp = target.with_suffix(target.suffix + ".sanitizing")
    report = CleanroomReport(
        p_style=0, p_cxnSp=0, cjk_italic=0,
        content_types_prefixed=False, chart_axis_ids_fixed=0,
        master_shapes_suppressed=0, parts=0,
    )
    axis_mapping: dict[bytes, bytes] = {}

    with zipfile.ZipFile(str(source), "r") as zin, zipfile.ZipFile(
        str(tmp), "w", zipfile.ZIP_DEFLATED
    ) as zout:
        for info in zin.infolist():
            data = zin.read(info.filename)
            if info.filename.endswith(".xml"):
                report["parts"] += 1
                data, stats = _scan_part(info.filename, data, axis_mapping)
                for key in ("p_style", "p_cxnSp", "cjk_italic"):
                    report[key] += stats.get(key, 0)
                report["content_types_prefixed"] |= bool(
                    stats.get("content_types_prefixed", 0)
                )
                report["master_shapes_suppressed"] += stats.get(
                    "master_shapes_suppressed", 0
                )
            zout.writestr(info, data)

    if tmp != source:
        target.parent.mkdir(parents=True, exist_ok=True)
    os.replace(str(tmp), str(target))
    report["chart_axis_ids_fixed"] = len(axis_mapping)
    if verify:
        final = verify_pptx(target)
        for key in ("p_style", "p_cxnSp", "cjk_italic"):
            report[key] = final[key]
        report["content_types_prefixed"] = final["content_types_prefixed"]
        if not report.clean:
            raise RuntimeError(f"OOXML sanitizer failed to produce clean output: {dict(report)}")
    return report
