"""Dual-target emitters: editable PPTX + cleanroom, vector SVG + offline HTML."""

from .master_adapter import (
    MasterAdapter,
)
from .ooxml_clean import CleanroomReport, sanitize_pptx, verify_pptx
from .pptx_target import PptxEmitter, compile_pptx, emit_pptx
from .svg_html_target import (
    SvgHtmlEmitter,
    compile_html,
    compile_svg,
    count_external_refs,
    render_slide_svg,
)

__all__ = [
    "PptxEmitter",
    "compile_pptx",
    "emit_pptx",
    "sanitize_pptx",
    "verify_pptx",
    "CleanroomReport",
    "MasterAdapter",
    "SvgHtmlEmitter",
    "render_slide_svg",
    "compile_svg",
    "compile_html",
    "count_external_refs",
]
