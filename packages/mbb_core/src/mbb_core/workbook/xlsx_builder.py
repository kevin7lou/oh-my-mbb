"""Wall Street 5-Color Live-Formula <deck>-sources.xlsx Audit Workbook Builder.

Workbook conventions:
- Sheets: 00_Executive_Index, 01_Source_Registry, and S02_<Slug>..SNN_<Slug>
- 5-color semantic convention:
    * #0000FF (Blue): Hardcoded raw inputs
    * #000000 (Black): Same-sheet live Excel formulas
    * #008000 (Green): Cross-sheet formula links
    * #800000 (Maroon): External references / third-party citations
    * #FFF9C4 fill + #B45309 border: Key assumptions / Grade E estimates
    * #64748B (Muted Grey): Units, periods, notes & methodology metadata
- Clean Wall Street number formats, CJK-aware column auto-width (+4ch padding),
  fitToPage = 1 page wide x automatic tall (1x0), and XML cached formula value
  hydration so officecli validate & view issues report 0 errors.
"""

from __future__ import annotations

import datetime as dt
import io
import re
import unicodedata
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence
from xml.etree import ElementTree as ET

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

# Wall Street 5-Color Semantic Palette
COLOR_INPUT_BLUE = "0000FF"
COLOR_FORMULA_BLACK = "000000"
COLOR_CROSS_SHEET_GREEN = "008000"
COLOR_EXTERNAL_MAROON = "800000"
COLOR_META_GREY = "64748B"

FILL_ASSUMPTION_YELLOW = "FFF9C4"
BORDER_ASSUMPTION_AMBER = "B45309"

FILL_HEADER_NAVY = "1B365D"
COLOR_HEADER_WHITE = "FFFFFF"
FILL_SUBHEADER = "E2E8F0"
FILL_ZEBRA = "F8FAFC"
FILL_TOTAL = "F1F5F9"
BORDER_HAIRLINE = "CBD5E1"
BORDER_TOTAL = "1E293B"

# Clean Wall Street / MBB Number Formats
FMT_YEAR = "@"
FMT_INT = '#,##0;(#,##0);"-"'
FMT_DECIMAL = '#,##0.0;(#,##0.0);"-"'
FMT_PCT = "0.0%"
FMT_PP = '+0.0" pp";-0.0" pp";"0.0 pp"'
FMT_MULTIPLE = '0.0"x"'
FMT_BPS = '+#,##0" bps";-#,##0" bps";"0 bps"'

_FONT_FAMILY = "Calibri"
_INVALID_SHEET_CHARS_RE = re.compile(r"[:\\/?*\[\]]+")
_SPREADSHEET_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"


@dataclass
class AssumptionSpec:
    """Explicit Grade E / key assumption row styled with #FFF9C4 yellow fill."""

    name: str
    value: float | int
    unit: str
    basis: str
    number_format: str = FMT_DECIMAL
    evidence_id: str | None = None
    source_id: str = "TEAM_ESTIMATE"


@dataclass
class ExternalRefSpec:
    """External reference / benchmark row styled in #800000 maroon font."""

    label: str
    external_source: str
    value: float | int
    unit: str
    locator: str
    number_format: str = FMT_DECIMAL


@dataclass
class CrossSheetLinkSpec:
    """Cross-sheet reference row styled in #008000 green font."""

    label: str
    source_sheet: str
    source_cell: str
    cached_value: float | int | str
    unit: str
    number_format: str = FMT_DECIMAL
    note: str = ""


@dataclass
class DerivedColumnSpec:
    """Live Excel formula column computed per data row."""

    header: str
    kind: str  # yoy_growth | delta | cagr | share | ratio | sum_row | avg_row | assumption_scaled
    col_a: int  # 0-based index into input values
    col_b: int | None = None  # 0-based index into input values
    periods: int | None = None
    number_format: str = FMT_PCT
    assumption_index: int | None = None  # 0-based index into slide assumptions


@dataclass
class SlideTableRow:
    """One raw input row on a quantitative slide backing sheet."""

    label: str
    values: list[float | int | str]
    source_id: str = ""
    exact_locator: str = ""
    verbatim_excerpt: str = ""
    is_estimate: bool = False
    is_external_ref: bool = False


@dataclass
class SlideSheetSpec:
    """Specification for one SXX_<Slug> quantitative audit sheet."""

    slide_id: str
    slug: str
    headline_claim: str
    unit_line: str
    period: str
    input_headers: list[str]
    rows: list[SlideTableRow]
    input_formats: list[str] | None = None
    derived_columns: list[DerivedColumnSpec] = field(default_factory=list)
    include_total_row: bool = True
    include_average_row: bool = True
    assumptions: list[AssumptionSpec] = field(default_factory=list)
    external_refs: list[ExternalRefSpec] = field(default_factory=list)
    cross_sheet_links: list[CrossSheetLinkSpec] = field(default_factory=list)
    grade: str = "B"
    caveat: str = ""
    headline_metric_label: str = ""
    headline_metric_unit: str = ""
    headline_metric_format: str = FMT_DECIMAL


@dataclass
class WorkbookSpec:
    """Top-level specification for <deck>-sources.xlsx."""

    deck_title: str
    evidence_ledger: Mapping[str, Any]
    slides: list[SlideSheetSpec]
    prepared_date: str | None = None
    author: str = "oh-my-mbb Buildmbb"


def _sanitize_sheet_name(slide_id: str, slug: str) -> str:
    clean_slug = _INVALID_SHEET_CHARS_RE.sub("_", slug).strip().replace(" ", "_")
    raw = f"{slide_id}_{clean_slug}" if clean_slug else slide_id
    return raw[:31]


def _quote_sheet_ref(sheet_name: str) -> str:
    escaped = sheet_name.replace("'", "''")
    return f"'{escaped}'"


def _display_width(text: str) -> float:
    """Estimate rendered column width counting CJK wide characters as 2.0ch."""
    width = 0.0
    for ch in text:
        ea = unicodedata.east_asian_width(ch)
        width += 2.0 if ea in ("W", "F") else 1.0
    return width


def _configure_print_and_grid(ws: openpyxl.worksheet.worksheet.Worksheet, freeze_cell: str = "A5") -> None:
    ws.views.sheetView[0].showGridLines = True
    ws.freeze_panes = freeze_cell
    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE
    ws.page_setup.paperSize = ws.PAPERSIZE_LETTER
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0


def _autofit_columns(
    ws: openpyxl.worksheet.worksheet.Worksheet,
    cached_values: Mapping[tuple[str, str], Any],
    *,
    min_width: float = 10.0,
    max_width: float = 48.0,
    padding: float = 4.0,
) -> None:
    col_widths: dict[int, float] = {}
    for row in ws.iter_rows():
        for cell in row:
            if cell.value is None:
                continue
            val = cell.value
            if isinstance(val, str) and val.startswith("="):
                cached = cached_values.get((ws.title, cell.coordinate))
                text = f"{cached:,.2f}" if isinstance(cached, (int, float)) else str(cached or "123,456.7")
            elif isinstance(val, float):
                text = f"{val:,.2f}"
            elif isinstance(val, int):
                text = f"{val:,}"
            else:
                text = str(val)
            line_max = max((_display_width(ln) for ln in text.splitlines()), default=0.0)
            col_widths[cell.column] = max(col_widths.get(cell.column, min_width), line_max + padding)

    for col_idx, width in col_widths.items():
        letter = get_column_letter(col_idx)
        ws.column_dimensions[letter].width = min(max_width, max(min_width, round(width, 1)))


def _make_borders() -> dict[str, Border]:
    thin_grey = Side(border_style="thin", color=BORDER_HAIRLINE)
    thin_dark = Side(border_style="thin", color=BORDER_TOTAL)
    double_dark = Side(border_style="double", color=BORDER_TOTAL)
    amber = Side(border_style="thin", color=BORDER_ASSUMPTION_AMBER)
    return {
        "cell": Border(left=thin_grey, right=thin_grey, top=thin_grey, bottom=thin_grey),
        "header": Border(left=thin_grey, right=thin_grey, top=thin_dark, bottom=thin_dark),
        "total": Border(top=thin_dark, bottom=double_dark, left=thin_grey, right=thin_grey),
        "assumption": Border(left=amber, right=amber, top=amber, bottom=amber),
    }


def _evaluate_derived_value(
    dcol: DerivedColumnSpec,
    row_values: Sequence[float | int | str],
    col_totals: Mapping[int, float],
    assumption_values: Sequence[float],
) -> float:
    kind = dcol.kind.lower().strip()
    a = float(row_values[dcol.col_a])

    if kind == "yoy_growth":
        assert dcol.col_b is not None
        b = float(row_values[dcol.col_b])
        return (b - a) / abs(a) if a != 0 else 0.0
    if kind == "delta":
        assert dcol.col_b is not None
        b = float(row_values[dcol.col_b])
        return b - a
    if kind == "cagr":
        assert dcol.col_b is not None and dcol.periods
        b = float(row_values[dcol.col_b])
        return (b / a) ** (1.0 / dcol.periods) - 1.0 if a > 0 and b >= 0 else 0.0
    if kind == "share":
        tot = col_totals.get(dcol.col_a, 0.0)
        return a / tot if tot != 0 else 0.0
    if kind == "ratio":
        assert dcol.col_b is not None
        b = float(row_values[dcol.col_b])
        return a / b if b != 0 else 0.0
    if kind == "sum_row":
        end_idx = dcol.col_b if dcol.col_b is not None else len(row_values) - 1
        return sum(float(row_values[i]) for i in range(dcol.col_a, end_idx + 1))
    if kind == "avg_row":
        end_idx = dcol.col_b if dcol.col_b is not None else len(row_values) - 1
        vals = [float(row_values[i]) for i in range(dcol.col_a, end_idx + 1)]
        return sum(vals) / len(vals) if vals else 0.0
    if kind == "assumption_scaled":
        assert dcol.assumption_index is not None
        factor = assumption_values[dcol.assumption_index]
        return a * factor
    raise ValueError(f"Unsupported DerivedColumnSpec kind: '{dcol.kind}'")


def _build_derived_formula(
    dcol: DerivedColumnSpec,
    row_num: int,
    first_val_col: int,
    total_row_num: int,
    assumption_cell_map: Mapping[int, str],
) -> str:
    kind = dcol.kind.lower().strip()
    col_a_letter = get_column_letter(first_val_col + dcol.col_a)
    cell_a = f"{col_a_letter}{row_num}"

    if kind == "yoy_growth":
        assert dcol.col_b is not None
        col_b_letter = get_column_letter(first_val_col + dcol.col_b)
        cell_b = f"{col_b_letter}{row_num}"
        return f"=IF({cell_a}=0,0,({cell_b}-{cell_a})/ABS({cell_a}))"
    if kind == "delta":
        assert dcol.col_b is not None
        col_b_letter = get_column_letter(first_val_col + dcol.col_b)
        cell_b = f"{col_b_letter}{row_num}"
        return f"={cell_b}-{cell_a}"
    if kind == "cagr":
        assert dcol.col_b is not None and dcol.periods
        col_b_letter = get_column_letter(first_val_col + dcol.col_b)
        cell_b = f"{col_b_letter}{row_num}"
        return f"=IF({cell_a}<=0,0,({cell_b}/{cell_a})^(1/{dcol.periods})-1)"
    if kind == "share":
        return f"=IF(${col_a_letter}${total_row_num}=0,0,{cell_a}/${col_a_letter}${total_row_num})"
    if kind == "ratio":
        assert dcol.col_b is not None
        col_b_letter = get_column_letter(first_val_col + dcol.col_b)
        cell_b = f"{col_b_letter}{row_num}"
        return f"=IF({cell_b}=0,0,{cell_a}/{cell_b})"
    if kind == "sum_row":
        end_col_idx = first_val_col + (dcol.col_b if dcol.col_b is not None else dcol.col_a)
        end_letter = get_column_letter(end_col_idx)
        return f"=SUM({col_a_letter}{row_num}:{end_letter}{row_num})"
    if kind == "avg_row":
        end_col_idx = first_val_col + (dcol.col_b if dcol.col_b is not None else dcol.col_a)
        end_letter = get_column_letter(end_col_idx)
        return f"=AVERAGE({col_a_letter}{row_num}:{end_letter}{row_num})"
    if kind == "assumption_scaled":
        assert dcol.assumption_index is not None
        a_cell = assumption_cell_map[dcol.assumption_index]
        return f"={cell_a}*{a_cell}"
    raise ValueError(f"Unsupported DerivedColumnSpec kind: '{dcol.kind}'")


_CT_FONT_ORDER = {
    f"{{{_SPREADSHEET_NS}}}{tag}": idx
    for idx, tag in enumerate(
        (
            "b",
            "i",
            "strike",
            "condense",
            "extend",
            "outline",
            "shadow",
            "u",
            "vertAlign",
            "sz",
            "color",
            "name",
            "family",
            "charset",
            "scheme",
        )
    )
}


def _canonicalize_styles_xml(data: bytes) -> bytes:
    """Reorder <font> children in xl/styles.xml to strict ECMA-376 CT_Font XSD sequence."""
    root = ET.fromstring(data)
    modified = False
    for font_el in root.findall(f".//{{{_SPREADSHEET_NS}}}fonts/{{{_SPREADSHEET_NS}}}font"):
        children = list(font_el)
        ordered = sorted(children, key=lambda el: _CT_FONT_ORDER.get(el.tag, 999))
        if ordered != children:
            for ch in children:
                font_el.remove(ch)
            for ch in ordered:
                font_el.append(ch)
            modified = True
    return ET.tostring(root, encoding="utf-8", xml_declaration=True) if modified else data


def _hydrate_cached_formula_values(xlsx_path: Path, cached_values: Mapping[tuple[str, str], Any]) -> None:
    """Post-process saved .xlsx ZIP: inject cached <v> values and fix openpyxl styles.xml XSD order."""
    ET.register_namespace("", _SPREADSHEET_NS)
    ET.register_namespace("r", "http://schemas.openxmlformats.org/officeDocument/2006/relationships")

    with zipfile.ZipFile(xlsx_path, "r") as zin:
        wb_xml = ET.fromstring(zin.read("xl/workbook.xml"))
        rels_xml = ET.fromstring(zin.read("xl/_rels/workbook.xml.rels"))

        rel_target: dict[str, str] = {}
        for rel in rels_xml:
            rid = rel.attrib.get("Id")
            target = rel.attrib.get("Target", "")
            if rid:
                norm_target = target.lstrip("/")
                rel_target[rid] = norm_target if norm_target.startswith("xl/") else f"xl/{norm_target}"

        sheet_to_path: dict[str, str] = {}
        rel_ns = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
        for sh in wb_xml.findall(f".//{{{_SPREADSHEET_NS}}}sheet"):
            name = sh.attrib.get("name")
            rid = sh.attrib.get(rel_ns)
            if name and rid and rid in rel_target:
                sheet_to_path[name] = rel_target[rid]

        path_to_sheet = {v: k for k, v in sheet_to_path.items()}

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                data = zin.read(item.filename)
                if item.filename == "xl/styles.xml":
                    data = _canonicalize_styles_xml(data)
                elif item.filename in path_to_sheet and cached_values:
                    sheet_title = path_to_sheet[item.filename]
                    root = ET.fromstring(data)
                    modified = False
                    for c_elem in root.findall(f".//{{{_SPREADSHEET_NS}}}c"):
                        coord = c_elem.attrib.get("r")
                        if not coord or (sheet_title, coord) not in cached_values:
                            continue
                        f_elem = c_elem.find(f"{{{_SPREADSHEET_NS}}}f")
                        if f_elem is None:
                            continue
                        val = cached_values[(sheet_title, coord)]
                        v_elem = c_elem.find(f"{{{_SPREADSHEET_NS}}}v")
                        if v_elem is None:
                            v_elem = ET.SubElement(c_elem, f"{{{_SPREADSHEET_NS}}}v")
                        if isinstance(val, bool):
                            c_elem.attrib["t"] = "b"
                            v_elem.text = "1" if val else "0"
                        elif isinstance(val, (int, float)):
                            if "t" in c_elem.attrib:
                                del c_elem.attrib["t"]
                            v_elem.text = repr(round(float(val), 10)) if isinstance(val, float) else str(val)
                        else:
                            c_elem.attrib["t"] = "str"
                            v_elem.text = str(val)
                        modified = True
                    if modified:
                        data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
                zout.writestr(item, data)

    xlsx_path.write_bytes(buf.getvalue())


def build_sources_workbook(spec: WorkbookSpec, output_path: str | Path) -> dict[str, Any]:
    """Build a Wall Street 5-Color Live-Formula <deck>-sources.xlsx workbook."""
    out_path = Path(output_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    wb = openpyxl.Workbook()
    borders = _make_borders()
    cached_values: dict[tuple[str, str], Any] = {}

    font_title = Font(name=_FONT_FAMILY, size=14, bold=True, color=COLOR_HEADER_WHITE)
    font_subtitle = Font(name=_FONT_FAMILY, size=10, italic=False, color=COLOR_META_GREY)
    font_sec = Font(name=_FONT_FAMILY, size=11, bold=True, color=FILL_HEADER_NAVY)
    font_hdr = Font(name=_FONT_FAMILY, size=10, bold=True, color=COLOR_HEADER_WHITE)
    font_input = Font(name=_FONT_FAMILY, size=10, color=COLOR_INPUT_BLUE)
    font_formula = Font(name=_FONT_FAMILY, size=10, color=COLOR_FORMULA_BLACK)
    font_formula_bold = Font(name=_FONT_FAMILY, size=10, bold=True, color=COLOR_FORMULA_BLACK)
    font_cross = Font(name=_FONT_FAMILY, size=10, color=COLOR_CROSS_SHEET_GREEN)
    font_external = Font(name=_FONT_FAMILY, size=10, color=COLOR_EXTERNAL_MAROON)
    font_meta = Font(name=_FONT_FAMILY, size=9, color=COLOR_META_GREY)
    font_label = Font(name=_FONT_FAMILY, size=10, color=COLOR_FORMULA_BLACK)
    font_label_bold = Font(name=_FONT_FAMILY, size=10, bold=True, color=COLOR_FORMULA_BLACK)

    fill_navy = PatternFill("solid", fgColor=FILL_HEADER_NAVY)
    fill_sub = PatternFill("solid", fgColor=FILL_SUBHEADER)
    fill_zebra = PatternFill("solid", fgColor=FILL_ZEBRA)
    fill_total = PatternFill("solid", fgColor=FILL_TOTAL)
    fill_assumption = PatternFill("solid", fgColor=FILL_ASSUMPTION_YELLOW)

    align_left = Alignment(horizontal="left", vertical="center", wrap_text=False)
    align_right = Alignment(horizontal="right", vertical="center")
    align_center = Alignment(horizontal="center", vertical="center")

    prepared_date = spec.prepared_date or dt.date.today().isoformat()

    ws_index = wb.active
    ws_index.title = "00_Executive_Index"
    ws_sources = wb.create_sheet("01_Source_Registry")

    # ------------------------------------------------------------------
    # 1. Build 01_Source_Registry
    # ------------------------------------------------------------------
    evidence_body = spec.evidence_ledger.get("evidence", spec.evidence_ledger)
    sources_list = list(evidence_body.get("sources") or [])

    ws_sources["A1"] = f"{spec.deck_title} — Source Registry & Evidence Tiering (T1–T4)"
    ws_sources["A1"].font = font_title
    ws_sources["A1"].fill = fill_navy
    ws_sources.merge_cells("A1:I1")
    ws_sources.row_dimensions[1].height = 28

    ws_sources["A2"] = f"Prepared: {prepared_date} | Author: {spec.author} | Standard: MBB T1–T4 Source Bar"
    ws_sources["A2"].font = font_subtitle
    ws_sources.merge_cells("A2:I2")

    src_headers = [
        "Source ID",
        "Title",
        "Publisher",
        "Published Date",
        "Source Tier",
        "Kind",
        "Locator / URL",
        "SHA-256",
        "Verification Status",
    ]
    header_row_src = 4
    for c_idx, h_text in enumerate(src_headers, start=1):
        cell = ws_sources.cell(row=header_row_src, column=c_idx, value=h_text)
        cell.font = font_hdr
        cell.fill = fill_navy
        cell.alignment = align_center
        cell.border = borders["header"]
    ws_sources.row_dimensions[header_row_src].height = 22

    src_start_row = 5
    for idx, src in enumerate(sources_list):
        r_num = src_start_row + idx
        is_ext = str(src.get("locator_or_url", "")).lower().startswith(("http://", "https://"))
        row_vals = [
            str(src.get("source_id", "")),
            str(src.get("title", "")),
            str(src.get("publisher", "")),
            str(src.get("published_date", "")),
            str(src.get("tier", "T3")),
            str(src.get("kind", "document")),
            str(src.get("locator_or_url", "")),
            str(src.get("sha256", ""))[:16],
            "Verified" if src.get("tier") in ("T1", "T2", "USER_PRIMARY") else "Footnote Required",
        ]
        for c_idx, val in enumerate(row_vals, start=1):
            cell = ws_sources.cell(row=r_num, column=c_idx, value=val)
            if c_idx == 7 and is_ext:
                cell.font = font_external
            elif c_idx in (1, 4, 5):
                cell.font = font_input
            elif c_idx == 8:
                cell.font = font_meta
            else:
                cell.font = font_label
            if c_idx == 4:
                cell.number_format = FMT_YEAR
            cell.alignment = align_center if c_idx in (1, 4, 5, 6, 9) else align_left
            cell.border = borders["cell"]
            if idx % 2 == 1:
                cell.fill = fill_zebra

    src_end_row = src_start_row + max(len(sources_list) - 1, 0)
    src_tot_row = src_end_row + 1
    ws_sources.cell(row=src_tot_row, column=1, value="Total Sources").font = font_label_bold
    c_tot = ws_sources.cell(row=src_tot_row, column=2, value=f"=COUNTA(A{src_start_row}:A{src_end_row})")
    c_tot.font = font_formula_bold
    c_tot.number_format = FMT_INT
    c_tot.alignment = align_right
    cached_values[(ws_sources.title, c_tot.coordinate)] = len(sources_list)

    t1_count = sum(1 for s in sources_list if s.get("tier") == "T1")
    c_t1_lbl = ws_sources.cell(row=src_tot_row, column=4, value="T1 Count")
    c_t1_lbl.font = font_meta
    c_t1_lbl.alignment = align_right
    c_t1 = ws_sources.cell(row=src_tot_row, column=5, value=f'=COUNTIF(E{src_start_row}:E{src_end_row},"T1")')
    c_t1.font = font_formula_bold
    c_t1.number_format = FMT_INT
    c_t1.alignment = align_center
    cached_values[(ws_sources.title, c_t1.coordinate)] = t1_count

    for c_idx in range(1, 10):
        cell = ws_sources.cell(row=src_tot_row, column=c_idx)
        cell.border = borders["total"]
        cell.fill = fill_total

    _configure_print_and_grid(ws_sources, freeze_cell="A5")

    # ------------------------------------------------------------------
    # 2. Build Quantitative Slide Sheets (S02_<Slug> .. SNN_<Slug>)
    # ------------------------------------------------------------------
    slide_index_links: list[dict[str, Any]] = []
    formula_count = 2  # COUNTA + COUNTIF on Source Registry

    for slide in spec.slides:
        sheet_title = _sanitize_sheet_name(slide.slide_id, slide.slug)
        ws = wb.create_sheet(sheet_title)

        n_inputs = len(slide.input_headers)
        n_derived = len(slide.derived_columns)
        first_val_col = 2
        first_derived_col = first_val_col + n_inputs
        source_col = first_derived_col + n_derived
        locator_col = source_col + 1
        excerpt_col = locator_col + 1
        total_cols = excerpt_col
        last_col_letter = get_column_letter(total_cols)

        ws["A1"] = f"{slide.slide_id} | {slide.headline_claim}"
        ws["A1"].font = font_title
        ws["A1"].fill = fill_navy
        ws.merge_cells(f"A1:{last_col_letter}1")
        ws.row_dimensions[1].height = 26

        ws["A2"] = f"Unit: {slide.unit_line} | Period: {slide.period} | Confidence Grade: {slide.grade}"
        ws["A2"].font = font_subtitle
        ws.merge_cells(f"A2:{last_col_letter}2")

        cur_row = 4

        # Optional Key Assumptions block (#FFF9C4 Yellow Fill)
        assumption_cell_map: dict[int, str] = {}
        assumption_values: list[float] = []
        if slide.assumptions:
            ws.cell(row=cur_row, column=1, value="Key Assumptions (Grade E — Requires Executive Review)").font = font_sec
            cur_row += 1
            for c_i, hdr in enumerate(["Assumption", "Value", "Unit", "Basis / Rationale", "Source ID"], start=1):
                c = ws.cell(row=cur_row, column=c_i, value=hdr)
                c.font = font_label_bold
                c.fill = fill_sub
                c.border = borders["header"]
                c.alignment = align_center if c_i in (2, 3, 5) else align_left
            cur_row += 1
            for a_idx, asmp in enumerate(slide.assumptions):
                c_name = ws.cell(row=cur_row, column=1, value=asmp.name)
                c_val = ws.cell(row=cur_row, column=2, value=asmp.value)
                c_unit = ws.cell(row=cur_row, column=3, value=asmp.unit)
                c_basis = ws.cell(row=cur_row, column=4, value=asmp.basis)
                c_src = ws.cell(row=cur_row, column=5, value=asmp.source_id)

                c_name.font = font_label
                c_val.font = font_input
                c_val.number_format = asmp.number_format
                c_val.alignment = align_right
                c_unit.font = font_meta
                c_unit.alignment = align_center
                c_basis.font = font_meta
                c_src.font = font_meta
                c_src.alignment = align_center

                for c_cell in (c_name, c_val, c_unit, c_basis, c_src):
                    c_cell.fill = fill_assumption
                    c_cell.border = borders["assumption"]

                assumption_cell_map[a_idx] = f"$B${cur_row}"
                assumption_values.append(float(asmp.value))
                cur_row += 1
            cur_row += 1

        table_header_row = cur_row
        headers_all = (
            ["Segment / Line Item"]
            + list(slide.input_headers)
            + [d.header for d in slide.derived_columns]
            + ["Source ID", "Exact Locator", "Verbatim Excerpt"]
        )
        for c_i, h_text in enumerate(headers_all, start=1):
            c = ws.cell(row=table_header_row, column=c_i, value=h_text)
            c.font = font_hdr
            c.fill = fill_navy
            c.border = borders["header"]
            c.alignment = align_center if c_i > 1 else align_left
            if re.fullmatch(r"\d{4}", str(h_text).strip()):
                c.number_format = FMT_YEAR
        ws.row_dimensions[table_header_row].height = 22

        data_start_row = table_header_row + 1
        data_end_row = data_start_row + len(slide.rows) - 1
        total_row_num = data_end_row + 1
        avg_row_num = total_row_num + 1 if slide.include_total_row else data_end_row + 1

        col_totals: dict[int, float] = {}
        col_numeric_flags: dict[int, bool] = {}
        for col_offset in range(n_inputs):
            nums: list[float] = []
            is_num = True
            for r_obj in slide.rows:
                val = r_obj.values[col_offset]
                if isinstance(val, (int, float)) and not isinstance(val, bool):
                    nums.append(float(val))
                else:
                    is_num = False
            col_numeric_flags[col_offset] = is_num
            col_totals[col_offset] = sum(nums) if is_num else 0.0

        input_formats = slide.input_formats or [FMT_DECIMAL] * n_inputs

        for r_idx, row_obj in enumerate(slide.rows):
            r_num = data_start_row + r_idx
            c_lbl = ws.cell(row=r_num, column=1, value=row_obj.label)
            c_lbl.font = font_label
            c_lbl.alignment = align_left
            c_lbl.border = borders["assumption"] if row_obj.is_estimate else borders["cell"]
            if row_obj.is_estimate:
                c_lbl.fill = fill_assumption
            elif r_idx % 2 == 1:
                c_lbl.fill = fill_zebra

            for col_offset, raw_val in enumerate(row_obj.values):
                c_col = first_val_col + col_offset
                c_val = ws.cell(row=r_num, column=c_col, value=raw_val)
                c_val.font = font_external if row_obj.is_external_ref else font_input
                c_val.number_format = input_formats[col_offset] if col_offset < len(input_formats) else FMT_DECIMAL
                c_val.alignment = align_right if isinstance(raw_val, (int, float)) else align_center
                c_val.border = borders["assumption"] if row_obj.is_estimate else borders["cell"]
                if row_obj.is_estimate:
                    c_val.fill = fill_assumption
                elif r_idx % 2 == 1:
                    c_val.fill = fill_zebra

            for d_idx, dcol in enumerate(slide.derived_columns):
                c_col = first_derived_col + d_idx
                formula_str = _build_derived_formula(
                    dcol,
                    row_num=r_num,
                    first_val_col=first_val_col,
                    total_row_num=total_row_num,
                    assumption_cell_map=assumption_cell_map,
                )
                cached_val = _evaluate_derived_value(dcol, row_obj.values, col_totals, assumption_values)
                c_form = ws.cell(row=r_num, column=c_col, value=formula_str)
                c_form.font = font_formula
                c_form.number_format = dcol.number_format
                c_form.alignment = align_right
                c_form.border = borders["cell"]
                if r_idx % 2 == 1:
                    c_form.fill = fill_zebra
                cached_values[(sheet_title, c_form.coordinate)] = cached_val
                formula_count += 1

            for c_i, txt, is_ext_col in (
                (source_col, row_obj.source_id, row_obj.is_external_ref),
                (locator_col, row_obj.exact_locator, False),
                (excerpt_col, row_obj.verbatim_excerpt, False),
            ):
                c_meta = ws.cell(row=r_num, column=c_i, value=txt)
                c_meta.font = font_external if is_ext_col else font_meta
                c_meta.alignment = align_center if c_i == source_col else align_left
                c_meta.border = borders["cell"]
                if r_idx % 2 == 1:
                    c_meta.fill = fill_zebra

        headline_ref_cell: str | None = None
        headline_cached_val: Any = None
        if slide.include_total_row and slide.rows:
            ws.cell(row=total_row_num, column=1, value="Total").font = font_label_bold
            ws.cell(row=total_row_num, column=1).border = borders["total"]
            ws.cell(row=total_row_num, column=1).fill = fill_total

            for col_offset in range(n_inputs):
                c_col = first_val_col + col_offset
                col_ltr = get_column_letter(c_col)
                c_tot = ws.cell(row=total_row_num, column=c_col)
                if col_numeric_flags[col_offset]:
                    c_tot.value = f"=SUM({col_ltr}{data_start_row}:{col_ltr}{data_end_row})"
                    c_tot.font = font_formula_bold
                    c_tot.number_format = input_formats[col_offset] if col_offset < len(input_formats) else FMT_DECIMAL
                    c_tot.alignment = align_right
                    cached_values[(sheet_title, c_tot.coordinate)] = col_totals[col_offset]
                    formula_count += 1
                    headline_ref_cell = c_tot.coordinate
                    headline_cached_val = col_totals[col_offset]
                else:
                    c_tot.value = ""
                c_tot.border = borders["total"]
                c_tot.fill = fill_total

            for d_idx, dcol in enumerate(slide.derived_columns):
                c_col = first_derived_col + d_idx
                col_ltr = get_column_letter(c_col)
                c_dtot = ws.cell(row=total_row_num, column=c_col)
                if dcol.kind in ("share", "sum_row", "delta"):
                    c_dtot.value = f"=SUM({col_ltr}{data_start_row}:{col_ltr}{data_end_row})"
                    tot_d = sum(
                        float(cached_values[(sheet_title, f"{col_ltr}{r}")])
                        for r in range(data_start_row, data_end_row + 1)
                    )
                elif dcol.kind in ("yoy_growth", "cagr", "ratio"):
                    c_dtot.value = _build_derived_formula(
                        dcol,
                        row_num=total_row_num,
                        first_val_col=first_val_col,
                        total_row_num=total_row_num,
                        assumption_cell_map=assumption_cell_map,
                    )
                    total_row_vals = [col_totals[i] for i in range(n_inputs)]
                    tot_d = _evaluate_derived_value(dcol, total_row_vals, col_totals, assumption_values)
                else:
                    c_dtot.value = f"=AVERAGE({col_ltr}{data_start_row}:{col_ltr}{data_end_row})"
                    vals_d = [
                        float(cached_values[(sheet_title, f"{col_ltr}{r}")])
                        for r in range(data_start_row, data_end_row + 1)
                    ]
                    tot_d = sum(vals_d) / len(vals_d) if vals_d else 0.0
                c_dtot.font = font_formula_bold
                c_dtot.number_format = dcol.number_format
                c_dtot.alignment = align_right
                c_dtot.border = borders["total"]
                c_dtot.fill = fill_total
                cached_values[(sheet_title, c_dtot.coordinate)] = tot_d
                formula_count += 1

            for c_i in range(source_col, total_cols + 1):
                c_pad = ws.cell(row=total_row_num, column=c_i, value="")
                c_pad.border = borders["total"]
                c_pad.fill = fill_total

        next_row = total_row_num + 1 if slide.include_total_row else data_end_row + 1
        if slide.include_average_row and slide.rows:
            ws.cell(row=avg_row_num, column=1, value="Average").font = font_meta
            ws.cell(row=avg_row_num, column=1).border = borders["cell"]
            for col_offset in range(n_inputs):
                c_col = first_val_col + col_offset
                col_ltr = get_column_letter(c_col)
                c_avg = ws.cell(row=avg_row_num, column=c_col)
                if col_numeric_flags[col_offset]:
                    c_avg.value = f"=AVERAGE({col_ltr}{data_start_row}:{col_ltr}{data_end_row})"
                    c_avg.font = font_formula
                    c_avg.number_format = input_formats[col_offset] if col_offset < len(input_formats) else FMT_DECIMAL
                    c_avg.alignment = align_right
                    cached_values[(sheet_title, c_avg.coordinate)] = col_totals[col_offset] / len(slide.rows)
                    formula_count += 1
                c_avg.border = borders["cell"]
            for d_idx, dcol in enumerate(slide.derived_columns):
                c_col = first_derived_col + d_idx
                col_ltr = get_column_letter(c_col)
                c_davg = ws.cell(row=avg_row_num, column=c_col)
                c_davg.value = f"=AVERAGE({col_ltr}{data_start_row}:{col_ltr}{data_end_row})"
                vals_d = [
                    float(cached_values[(sheet_title, f"{col_ltr}{r}")])
                    for r in range(data_start_row, data_end_row + 1)
                ]
                cached_values[(sheet_title, c_davg.coordinate)] = sum(vals_d) / len(vals_d) if vals_d else 0.0
                c_davg.font = font_formula
                c_davg.number_format = dcol.number_format
                c_davg.alignment = align_right
                c_davg.border = borders["cell"]
                formula_count += 1
            for c_i in range(source_col, total_cols + 1):
                ws.cell(row=avg_row_num, column=c_i, value="").border = borders["cell"]
            next_row = avg_row_num + 1

        if slide.cross_sheet_links:
            next_row += 1
            ws.cell(row=next_row, column=1, value="Cross-Sheet Links (Green #008000)").font = font_sec
            next_row += 1
            for c_i, hdr in enumerate(["Link Item", "Linked Value", "Unit", "Reference Sheet", "Note"], start=1):
                c = ws.cell(row=next_row, column=c_i, value=hdr)
                c.font = font_label_bold
                c.fill = fill_sub
                c.border = borders["header"]
            next_row += 1
            for link in slide.cross_sheet_links:
                ws.cell(row=next_row, column=1, value=link.label).font = font_label
                c_lnk = ws.cell(
                    row=next_row,
                    column=2,
                    value=f"={_quote_sheet_ref(link.source_sheet)}!{link.source_cell}",
                )
                c_lnk.font = font_cross
                c_lnk.number_format = link.number_format
                c_lnk.alignment = align_right
                cached_values[(sheet_title, c_lnk.coordinate)] = link.cached_value
                formula_count += 1

                ws.cell(row=next_row, column=3, value=link.unit).font = font_meta
                ws.cell(row=next_row, column=4, value=link.source_sheet).font = font_meta
                ws.cell(row=next_row, column=5, value=link.note).font = font_meta
                for c_i in range(1, 6):
                    ws.cell(row=next_row, column=c_i).border = borders["cell"]
                next_row += 1

        if slide.external_refs:
            next_row += 1
            ws.cell(row=next_row, column=1, value="External Reference Benchmarks (Maroon #800000)").font = font_sec
            next_row += 1
            for c_i, hdr in enumerate(["Benchmark", "Value", "Unit", "External Source", "Locator"], start=1):
                c = ws.cell(row=next_row, column=c_i, value=hdr)
                c.font = font_label_bold
                c.fill = fill_sub
                c.border = borders["header"]
            next_row += 1
            for ext_ref in slide.external_refs:
                ws.cell(row=next_row, column=1, value=ext_ref.label).font = font_label
                c_ext = ws.cell(row=next_row, column=2, value=ext_ref.value)
                c_ext.font = font_external
                c_ext.number_format = ext_ref.number_format
                c_ext.alignment = align_right
                ws.cell(row=next_row, column=3, value=ext_ref.unit).font = font_meta
                c_esrc = ws.cell(row=next_row, column=4, value=ext_ref.external_source)
                c_esrc.font = font_external
                ws.cell(row=next_row, column=5, value=ext_ref.locator).font = font_meta
                for c_i in range(1, 6):
                    ws.cell(row=next_row, column=c_i).border = borders["cell"]
                next_row += 1

        _configure_print_and_grid(ws, freeze_cell=f"A{data_start_row}")

        slide_index_links.append(
            {
                "slide_id": slide.slide_id,
                "sheet_title": sheet_title,
                "headline_claim": slide.headline_claim,
                "metric_label": slide.headline_metric_label or (slide.input_headers[-1] if slide.input_headers else ""),
                "ref_cell": headline_ref_cell or "B5",
                "cached_value": headline_cached_val if headline_cached_val is not None else 0.0,
                "unit": slide.headline_metric_unit or slide.unit_line,
                "number_format": slide.headline_metric_format,
                "grade": slide.grade,
                "caveat": slide.caveat or ("None" if slide.grade in ("A", "B") else "Review footnote"),
            }
        )

    # ------------------------------------------------------------------
    # 3. Build 00_Executive_Index (with Cross-Sheet Green #008000 Links)
    # ------------------------------------------------------------------
    ws_index["A1"] = f"{spec.deck_title} — Executive Audit Index"
    ws_index["A1"].font = font_title
    ws_index["A1"].fill = fill_navy
    ws_index.merge_cells("A1:H1")
    ws_index.row_dimensions[1].height = 28

    ws_index["A2"] = f"Prepared: {prepared_date} | Author: {spec.author} | Wall Street 5-Color Live-Formula Workbook"
    ws_index["A2"].font = font_subtitle
    ws_index.merge_cells("A2:H2")

    legend_entries = [
        (1, "Blue (#0000FF): Hardcoded Input", font_input, None, borders["cell"]),
        (2, "Black (#000000): Same-Sheet Formula", font_formula, None, borders["cell"]),
        (3, "Green (#008000): Cross-Sheet Link", font_cross, None, borders["cell"]),
        (4, "Maroon (#800000): External Ref", font_external, None, borders["cell"]),
        (5, "Yellow (#FFF9C4): Key Assumption", font_input, fill_assumption, borders["assumption"]),
        (6, "Grey (#64748B): Unit / Note", font_meta, None, borders["cell"]),
    ]
    for col_i, text, fnt, fl, brd in legend_entries:
        c = ws_index.cell(row=4, column=col_i, value=text)
        c.font = fnt
        if fl:
            c.fill = fl
        c.border = brd
        c.alignment = align_center
    ws_index.row_dimensions[4].height = 20

    idx_headers = [
        "Slide ID",
        "Backing Sheet",
        "Headline Claim",
        "Key Metric",
        "Live Value (Cross-Sheet)",
        "Unit",
        "Confidence Grade",
        "Open Caveats",
    ]
    idx_header_row = 6
    for c_i, h_text in enumerate(idx_headers, start=1):
        c = ws_index.cell(row=idx_header_row, column=c_i, value=h_text)
        c.font = font_hdr
        c.fill = fill_navy
        c.border = borders["header"]
        c.alignment = align_center if c_i in (1, 5, 6, 7) else align_left
    ws_index.row_dimensions[idx_header_row].height = 22

    idx_start_row = 7
    for s_idx, item in enumerate(slide_index_links):
        r_num = idx_start_row + s_idx
        ws_index.cell(row=r_num, column=1, value=item["slide_id"]).font = font_label_bold
        ws_index.cell(row=r_num, column=1).alignment = align_center
        ws_index.cell(row=r_num, column=2, value=item["sheet_title"]).font = font_meta
        ws_index.cell(row=r_num, column=3, value=item["headline_claim"]).font = font_label
        ws_index.cell(row=r_num, column=4, value=item["metric_label"]).font = font_label

        c_live = ws_index.cell(
            row=r_num,
            column=5,
            value=f"={_quote_sheet_ref(item['sheet_title'])}!{item['ref_cell']}",
        )
        c_live.font = font_cross
        c_live.number_format = item["number_format"]
        c_live.alignment = align_right
        cached_values[(ws_index.title, c_live.coordinate)] = item["cached_value"]
        formula_count += 1

        ws_index.cell(row=r_num, column=6, value=item["unit"]).font = font_meta
        ws_index.cell(row=r_num, column=6).alignment = align_center

        c_grade = ws_index.cell(row=r_num, column=7, value=item["grade"])
        c_grade.font = font_label_bold
        c_grade.alignment = align_center
        if item["grade"] == "E":
            c_grade.fill = fill_assumption
            c_grade.border = borders["assumption"]

        ws_index.cell(row=r_num, column=8, value=item["caveat"]).font = font_meta

        for c_i in range(1, 9):
            cell = ws_index.cell(row=r_num, column=c_i)
            if not (c_i == 7 and item["grade"] == "E"):
                cell.border = borders["cell"]
                if s_idx % 2 == 1:
                    cell.fill = fill_zebra

    idx_end_row = idx_start_row + max(len(slide_index_links) - 1, 0)
    idx_tot_row = idx_end_row + 1
    ws_index.cell(row=idx_tot_row, column=1, value="Summary").font = font_label_bold
    ws_index.cell(row=idx_tot_row, column=2, value="Slides Indexed").font = font_meta
    c_cnt = ws_index.cell(row=idx_tot_row, column=3, value=f"=COUNTA(A{idx_start_row}:A{idx_end_row})")
    c_cnt.font = font_formula_bold
    c_cnt.number_format = FMT_INT
    c_cnt.alignment = align_right
    cached_values[(ws_index.title, c_cnt.coordinate)] = len(slide_index_links)
    formula_count += 1

    ws_index.cell(row=idx_tot_row, column=4, value="Total Sources (Cross-Sheet)").font = font_meta
    c_src_link = ws_index.cell(row=idx_tot_row, column=5, value=f"='01_Source_Registry'!B{src_tot_row}")
    c_src_link.font = font_cross
    c_src_link.number_format = FMT_INT
    c_src_link.alignment = align_right
    cached_values[(ws_index.title, c_src_link.coordinate)] = len(sources_list)
    formula_count += 1

    grade_ab = sum(1 for item in slide_index_links if item["grade"] in ("A", "B"))
    ws_index.cell(row=idx_tot_row, column=6, value="Grade A/B").font = font_meta
    c_ab = ws_index.cell(
        row=idx_tot_row,
        column=7,
        value=f'=COUNTIF(G{idx_start_row}:G{idx_end_row},"A")+COUNTIF(G{idx_start_row}:G{idx_end_row},"B")',
    )
    c_ab.font = font_formula_bold
    c_ab.number_format = FMT_INT
    c_ab.alignment = align_center
    cached_values[(ws_index.title, c_ab.coordinate)] = grade_ab
    formula_count += 1

    for c_i in range(1, 9):
        c_cell = ws_index.cell(row=idx_tot_row, column=c_i)
        c_cell.border = borders["total"]
        c_cell.fill = fill_total

    _configure_print_and_grid(ws_index, freeze_cell="A7")

    for ws in wb.worksheets:
        _autofit_columns(ws, cached_values)

    sheet_names = [ws.title for ws in wb.worksheets]
    wb.save(out_path)
    wb.close()

    _hydrate_cached_formula_values(out_path, cached_values)

    return {
        "output_path": str(out_path.resolve()),
        "sheet_names": sheet_names,
        "formula_count": formula_count,
        "cached_values_hydrated": len(cached_values),
    }
