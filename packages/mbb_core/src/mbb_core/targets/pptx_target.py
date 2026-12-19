"""Scene-Graph IR -> fully editable OOXML PPTX emitter.

Non-chart nodes are emitted as hand-built DrawingML ``<p:sp>`` / ``<p:grpSp>``
elements (no ``<p:style>``, no connectors, no raster bitmaps).  Native chart
slots are emitted through python-pptx so PowerPoint retains "Edit Data".
"""

from __future__ import annotations

import math
from dataclasses import replace
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape, quoteattr

from pptx import Presentation
from pptx.chart.data import CategoryChartData, XyChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE
from pptx.oxml import parse_xml
from pptx.oxml.ns import nsdecls, qn
from pptx.util import Pt

from ..ir.nodes import (
    Canvas,
    DualScriptRun,
    FramePt,
    NativeChartPayload,
    Paragraph,
    PathCommand,
    SceneDeck,
    SceneNode,
    SceneSlide,
)
from ..tokens.font_atlas import is_cjk_char

__all__ = ["PptxEmitter", "compile_pptx", "emit_pptx"]

_CHART_KINDS: dict[str, XL_CHART_TYPE] = {
    "bar_clustered": XL_CHART_TYPE.BAR_CLUSTERED,
    "column_clustered": XL_CHART_TYPE.COLUMN_CLUSTERED,
    "column_stacked_100": XL_CHART_TYPE.COLUMN_STACKED_100,
    "line": XL_CHART_TYPE.LINE,
    "xy_scatter": XL_CHART_TYPE.XY_SCATTER,
}

_NS = nsdecls("a", "p", "r")


def _emu(pt_value: float) -> int:
    return int(round(float(pt_value) * 12700.0))


def _with_ns(xml: str) -> str:
    """Inject namespace declarations onto a fragment's root element."""
    idx = xml.find(">")
    return xml[:idx] + " " + _NS.strip() + xml[idx:]


def _rgb(hex_color: str | None) -> str:
    return (hex_color or "#000000").lstrip("#").upper()


def _fill_xml(hex_color: str | None, opacity: float) -> str:
    if not hex_color:
        return "<a:noFill/>"
    alpha = ""
    if opacity < 0.999:
        alpha = f"<a:alpha val={quoteattr(str(int(round(opacity * 100000))))}/>"
    return (
        f"<a:solidFill><a:srgbClr val={quoteattr(_rgb(hex_color))}>{alpha}"
        "</a:srgbClr></a:solidFill>"
    )


def _line_xml(node: SceneNode) -> str:
    if not node.stroke_hex or node.stroke_width_pt <= 0:
        return "<a:ln><a:noFill/></a:ln>"
    dash = {"solid": "", "dashed": '<a:prstDash val="dash"/>',
            "dotted": '<a:prstDash val="sysDot"/>'}[node.stroke_dash]
    # ECMA-376 child order: fill -> dash -> join -> headEnd -> tailEnd.
    parts = [
        f"<a:ln w={quoteattr(str(_emu(node.stroke_width_pt)))}>",
        _fill_xml(node.stroke_hex, 1.0),
        dash,
        "<a:round/>",
    ]
    if getattr(node, "arrow_start", "none") != "none":
        kind = "triangle" if node.arrow_start == "triangle" else "arrow"
        parts.append(f'<a:headEnd type={quoteattr(kind)} w="med" len="med"/>')
    if node.arrow_end != "none":
        kind = "triangle" if node.arrow_end == "triangle" else "arrow"
        parts.append(f'<a:tailEnd type={quoteattr(kind)} w="med" len="med"/>')
    parts.append("</a:ln>")
    return "".join(parts)


def _geometry_xml(node: SceneNode) -> str:
    frame = node.frame
    w, h = max(1.0, frame.w), max(1.0, frame.h)
    if node.path_commands:
        return _cust_geom_xml(node.path_commands, w, h)
    if node.kind == "round_tile":
        adj = node.ooxml_round_adj if node.ooxml_round_adj is not None else 5500
        return (
            '<a:prstGeom prst="roundRect"><a:avLst>'
            f'<a:gd name="adj" fmla={quoteattr("val " + str(adj))}/>'
            "</a:avLst></a:prstGeom>"
        )
    if node.kind == "oval":
        return '<a:prstGeom prst="ellipse"><a:avLst/></a:prstGeom>'
    if node.kind == "block_arc":
        params = node.arc_params or {}
        start = int(round(float(params.get("start_deg", 0.0)) * 60000))
        end = int(round(float(params.get("end_deg", 360.0)) * 60000))
        inner = int(round(float(params.get("inner_ratio", 0.6)) * 100000))
        return (
            '<a:prstGeom prst="blockArc"><a:avLst>'
            f'<a:gd name="adj1" fmla={quoteattr("val " + str(start))}/>'
            f'<a:gd name="adj2" fmla={quoteattr("val " + str(end))}/>'
            f'<a:gd name="adj3" fmla={quoteattr("val " + str(inner))}/>'
            "</a:avLst></a:prstGeom>"
        )
    return '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom>'


def _cust_geom_xml(commands: list[PathCommand], w: float, h: float) -> str:
    parts = [
        "<a:custGeom><a:avLst/><a:gdLst/><a:ahLst/><a:cxnLst/>",
        f'<a:rect l="0" t="0" r={quoteattr(str(_emu(w)))} b={quoteattr(str(_emu(h)))}/>',
        "<a:pathLst>"
        f'<a:path w={quoteattr(str(_emu(w)))} h={quoteattr(str(_emu(h)))}>',
    ]
    for command in commands:
        pts = command.pts
        coords = "".join(
            f"<a:pt x={quoteattr(str(_emu(pts[i])))} y={quoteattr(str(_emu(pts[i + 1])))}/>"
            for i in range(0, len(pts) - 1, 2)
        )
        if command.cmd == "M":
            parts.append(f"<a:moveTo>{coords}</a:moveTo>")
        elif command.cmd == "L":
            parts.append(f"<a:lnTo>{coords}</a:lnTo>")
        elif command.cmd == "C":
            parts.append(f"<a:cubicBezTo>{coords}</a:cubicBezTo>")
        elif command.cmd == "Z":
            parts.append("<a:close/>")
    parts.append("</a:path></a:pathLst></a:custGeom>")
    return "".join(parts)


def _run_xml(run: DualScriptRun) -> str:
    lang = "zh-CN" if run.script == "CJK" else "en-US"
    bold = "1" if run.bold else "0"
    spc_attr = ""
    if run.tracking_em:
        spc_attr = f" spc={quoteattr(str(int(round(run.tracking_em * run.size_pt * 100))))}"
    # Explicit i="0" on every run: the CJK faux-italic fuse.
    rpr = (
        f'<a:rPr lang={quoteattr(lang)} sz={quoteattr(str(int(round(run.size_pt * 100))))} '
        f'b={quoteattr(bold)} i="0"{spc_attr} dirty="0">'
        + _fill_xml(run.color_hex, 1.0)
        + f'<a:latin typeface={quoteattr(run.latin_font)}/>'
        + f'<a:ea typeface={quoteattr(run.ea_font)}/>'
        + f'<a:cs typeface={quoteattr(run.latin_font)}/>'
        + "</a:rPr>"
    )
    lines = run.text.split("\n")
    pieces: list[str] = []
    for idx, line in enumerate(lines):
        if idx:
            pieces.append("<a:br/>")
        pieces.append(f"<a:r>{rpr}<a:t>{escape(line)}</a:t></a:r>")
    return "".join(pieces)


def _paragraph_xml(paragraph: Paragraph) -> str:
    algn = {"LEFT": "l", "CENTER": "ctr", "RIGHT": "r"}[paragraph.align]
    ppr = (
        f'<a:pPr algn={quoteattr(algn)}>'
        f'<a:lnSpc><a:spcPct val={quoteattr(str(int(round(paragraph.leading_mult * 100000))))}/></a:lnSpc>'
        f'<a:spcBef><a:spcPts val={quoteattr(str(int(round(paragraph.space_before_pt * 100))))}/></a:spcBef>'
        "</a:pPr>"
    )
    runs = "".join(_run_xml(run) for run in paragraph.runs)
    return f"<a:p>{ppr}{runs}</a:p>"


def _txbody_xml(node: SceneNode) -> str:
    if not node.paragraphs:
        return ""
    paragraphs = "".join(_paragraph_xml(p) for p in node.paragraphs)
    anchor = {"TOP": "t", "MIDDLE": "ctr", "BOTTOM": "b"}[node.valign]
    wrap = "square" if node.word_wrap else "none"
    return (
        f'<p:txBody><a:bodyPr wrap={quoteattr(wrap)} anchor={quoteattr(anchor)} '
        'lIns="0" tIns="0" rIns="0" bIns="0"><a:noAutofit/></a:bodyPr>'
        f"<a:lstStyle/>{paragraphs}</p:txBody>"
    )


def _rot_attr(node: SceneNode) -> str:
    deg = float(getattr(node, "rotation_deg", 0.0) or 0.0)
    return f' rot="{int(round(deg * 60000))}"' if abs(deg) > 1e-9 else ""


def _sp_xml(node: SceneNode, shape_id: int) -> str:
    frame = node.frame
    sp_pr = (
        f"<p:spPr><a:xfrm{_rot_attr(node)}><a:off x={quoteattr(str(_emu(frame.x)))} "
        f'y={quoteattr(str(_emu(frame.y)))}/><a:ext cx={quoteattr(str(_emu(frame.w)))} '
        f"cy={quoteattr(str(_emu(frame.h)))}/></a:xfrm>"
        + _geometry_xml(node)
        + _fill_xml(node.fill_hex, node.fill_opacity)
        + _line_xml(node)
        + "</p:spPr>"
    )
    return (
        "<p:sp><p:nvSpPr>"
        f'<p:cNvPr id={quoteattr(str(shape_id))} name={quoteattr(node.name)}/>'
        "<p:cNvSpPr/><p:nvPr/></p:nvSpPr>"
        + sp_pr
        + _txbody_xml(node)
        + "</p:sp>"
    )


def _grp_sp_xml(node: SceneNode, shape_id: int, child_id_start: int) -> tuple[str, int]:
    frame = node.frame
    children_xml: list[str] = []
    next_id = child_id_start
    for child in node.children or []:
        if child.kind == "group":
            xml, next_id = _grp_sp_xml(child, next_id, next_id + 1)
        else:
            xml = _sp_xml(child, next_id)
            next_id += 1
        children_xml.append(xml)
    x, y, w, h = frame.x, frame.y, frame.w, frame.h
    xfrm = (
        f"<a:xfrm{_rot_attr(node)}>"
        f'<a:off x={quoteattr(str(_emu(x)))} y={quoteattr(str(_emu(y)))}/>'
        f'<a:ext cx={quoteattr(str(_emu(w)))} cy={quoteattr(str(_emu(h)))}/>'
        f'<a:chOff x={quoteattr(str(_emu(x)))} y={quoteattr(str(_emu(y)))}/>'
        f'<a:chExt cx={quoteattr(str(_emu(w)))} cy={quoteattr(str(_emu(h)))}/>'
        "</a:xfrm>"
    )
    return (
        "<p:grpSp><p:nvGrpSpPr>"
        f'<p:cNvPr id={quoteattr(str(shape_id))} name={quoteattr(node.name)}/>'
        "<p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>"
        f"<p:grpSpPr>{xfrm}</p:grpSpPr>{''.join(children_xml)}</p:grpSp>",
        next_id,
    )


def _add_native_chart(slide: Any, node: SceneNode) -> None:
    payload: NativeChartPayload = node.native_chart  # type: ignore[assignment]
    kind = payload.chart_kind
    frame = node.frame
    if kind == "xy_scatter":
        data = XyChartData()
        for series in payload.series:
            xy = data.add_series(series.name)
            for idx, value in enumerate(series.values):
                xy.add_data_point(float(idx + 1), 0.0 if value is None else float(value))
    else:
        data = CategoryChartData()
        data.categories = list(payload.categories)
        for series in payload.series:
            data.add_series(
                series.name,
                tuple(0.0 if v is None else float(v) for v in series.values),
            )
    graphic_frame = slide.shapes.add_chart(
        _CHART_KINDS[kind], Pt(frame.x), Pt(frame.y), Pt(frame.w), Pt(frame.h), data
    )
    cnv_pr = graphic_frame._element.find(".//{http://schemas.openxmlformats.org/presentationml/2006/main}cNvPr")
    if cnv_pr is not None:
        cnv_pr.set("name", node.name)
    chart = graphic_frame.chart
    for series, chart_series in zip(payload.series, chart.plots[0].series):
        try:
            chart_series.format.fill.solid()
            chart_series.format.fill.fore_color.rgb = RGBColor.from_string(_rgb(series.color_hex))
        except (AttributeError, ValueError):
            pass
    # Cleanroom chart chrome: no legend, no border, no gridlines.
    try:
        chart.has_legend = False
    except Exception:
        pass
    try:
        chart.format.fill.background()
        chart.format.line.fill.background()
    except Exception:
        pass
    for axis in (getattr(chart, "category_axis", None), getattr(chart, "value_axis", None)):
        if axis is None:
            continue
        try:
            axis.has_major_gridlines = False
            axis.format.line.fill.background()
        except Exception:
            pass


def _hoist_charts(
    node: SceneNode, dx: float = 0.0, dy: float = 0.0
) -> tuple[SceneNode | None, list[tuple[SceneNode, float, float]]]:
    """Recursively lift ``native_chart_slot`` out of ``<p:grpSp>`` subtrees.

    OpenXML XSD forbids graphicFrame inside group shapes; chart slots therefore
    become top-level graphicFrames offset by the accumulated parent frame.
    """
    if node.kind == "native_chart_slot":
        frame = node.frame
        lifted = replace(
            node,
            frame=FramePt(frame.x + dx, frame.y + dy, frame.w, frame.h),
        )
        return None, [(lifted, dx, dy)]
    if not node.children:
        return node, []
    kept: list[SceneNode] = []
    charts: list[tuple[SceneNode, float, float]] = []
    child_dx = dx + node.frame.x
    child_dy = dy + node.frame.y
    for child in node.children:
        clean, nested = _hoist_charts(child, child_dx, child_dy)
        if clean is not None:
            kept.append(clean)
        charts.extend(nested)
    return (replace(node, children=kept or None), charts)


def _blank_slide(prs: Presentation) -> Any:
    layouts = prs.slide_layouts
    if not layouts:
        raise RuntimeError("Template exposes no slide layouts")
    for layout in layouts:
        if "blank" in layout.name.lower():
            return prs.slides.add_slide(layout)
    # Real client .potx templates may expose fewer than 7 layouts.
    return prs.slides.add_slide(layouts[len(layouts) - 1])


def _max_shape_id(slide: Any) -> int:
    ids = [
        int(el.get("id")) for el in slide.shapes._spTree.iter()
        if el.tag.endswith("}cNvPr") and (el.get("id") or "").isdigit()
    ]
    return max(ids, default=1)


class PptxEmitter:
    """Compile a :class:`SceneDeck` into an editable PPTX on local disk."""

    def __init__(self, deck: SceneDeck) -> None:
        deck.validate()
        self.deck = deck

    def emit(
        self,
        output_path: str | Path,
        *,
        template_path: str | Path | None = None,
        sanitize: bool = True,
    ) -> Path:
        canvas: Canvas = self.deck.canvas
        if template_path is not None:
            from .master_adapter import load_template_master

            source = Path(template_path).expanduser().resolve()
            destination = Path(output_path).resolve()
            if destination == source or (destination.exists() and destination.samefile(source)):
                raise ValueError("Choose a different output file to preserve the input template.")
            prs = load_template_master(source)
        else:
            prs = Presentation()
        prs.slide_width = _emu(canvas.width_pt)
        prs.slide_height = _emu(canvas.height_pt)

        custom_template = template_path is not None
        for slide in self.deck.slides:
            self._emit_slide(prs, slide, custom_template=custom_template)

        target = Path(output_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        prs.save(str(target))

        if sanitize:
            from .ooxml_clean import sanitize_pptx
            sanitize_pptx(target)
        return target

    def _emit_slide(
        self, prs: Presentation, slide: SceneSlide, *, custom_template: bool = False
    ) -> None:
        pptx_slide = _blank_slide(prs)
        bg = slide.background_hex or self.deck.canvas.ground_hex
        pptx_slide.background.fill.solid()
        pptx_slide.background.fill.fore_color.rgb = RGBColor.from_string(_rgb(bg))

        if not custom_template:
            # no client master -> strip every ghost placeholder and
            # suppress master shapes (the 11/22/16 date / centred page number).
            pptx_slide._element.set("showMasterSp", "0")
            sp_tree = pptx_slide.shapes._spTree
            for ph in list(sp_tree.iter(qn("p:ph"))):
                parent = ph.getparent()
                while parent is not None and parent is not sp_tree:
                    if parent.tag in (qn("p:sp"), qn("p:graphicFrame"), qn("p:pic")):
                        parent.getparent().remove(parent)
                        break
                    parent = parent.getparent()

        next_id = _max_shape_id(pptx_slide) + 1
        for node in slide.nodes:
            if node.kind == "native_chart_slot":
                _add_native_chart(pptx_slide, node)
                next_id += 1
                continue
            if node.kind == "group":
                cleaned, charts = _hoist_charts(node)
                if cleaned is not None:
                    xml, next_id = _grp_sp_xml(cleaned, next_id, next_id + 1)
                    pptx_slide.shapes._spTree.append(parse_xml(_with_ns(xml)))
                for chart_node, _ox, _oy in charts:
                    _add_native_chart(pptx_slide, chart_node)
                    next_id += 1
                continue
            xml = _sp_xml(node, next_id)
            next_id += 1
            pptx_slide.shapes._spTree.append(parse_xml(_with_ns(xml)))

        if slide.speaker_notes:
            pptx_slide.notes_slide.notes_text_frame.text = slide.speaker_notes


def compile_pptx(
    deck: SceneDeck,
    output_path: str | Path,
    *,
    template_path: str | Path | None = None,
    sanitize: bool = True,
) -> Path:
    return PptxEmitter(deck).emit(
        output_path, template_path=template_path, sanitize=sanitize
    )


emit_pptx = compile_pptx
