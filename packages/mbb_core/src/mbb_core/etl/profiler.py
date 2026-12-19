"""Zero-context multi-format data & document profiler for Buildmbb.

Profiles CSV/TSV, XLSX, Parquet, DuckDB, PDF, and DOCX files locally without
loading raw tables or full prose into LLM context. Emits a compact JSON-serializable
schema, row-count, null-rate, numeric-quartile, and unit/currency summary catalog.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import re
from pathlib import Path
from typing import Any, Sequence

import duckdb
import openpyxl
import polars as pl
from docx import Document as DocxDocument
from pypdf import PdfReader

CATALOG_SCHEMA_VERSION = "oh-my-mbb.catalog.v1"

_CURRENCY_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?:\bRMB\b|\bCNY\b|¥|￥|人民币|亿元|万元|元)", re.IGNORECASE), "CNY"),
    (re.compile(r"(?:\bUSD\b|\$|美元)", re.IGNORECASE), "USD"),
    (re.compile(r"(?:\bEUR\b|€|欧元)", re.IGNORECASE), "EUR"),
    (re.compile(r"(?:\bGBP\b|£|英镑)", re.IGNORECASE), "GBP"),
    (re.compile(r"(?:\bJPY\b|日元)", re.IGNORECASE), "JPY"),
    (re.compile(r"(?:\bHKD\b|港币|港元)", re.IGNORECASE), "HKD"),
]

_UNIT_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?:\bbps\b|基点)", re.IGNORECASE), "bps"),
    (re.compile(r"(?:\bpp\b|percentage\s*points?|百分点)", re.IGNORECASE), "pp"),
    (re.compile(r"(?:%|\bpct\b|\bpercent\b|\brate\b|\bshare\b|\bmargin\b|占比|率|毛利)", re.IGNORECASE), "%"),
    (re.compile(r"(?:\bmultiple\b|\btimes\b|\d+x\b|\(x\)|倍数|倍)", re.IGNORECASE), "x"),
    (re.compile(r"(?:亿元)", re.IGNORECASE), "100M CNY"),
    (re.compile(r"(?:万元)", re.IGNORECASE), "10K CNY"),
    (re.compile(r"(?:\bBn\b|\bBillion\b|\(\$B\)|\(¥B\)|十亿)", re.IGNORECASE), "B"),
    (re.compile(r"(?:\bMn\b|\bMillion\b|\(\$M\)|\(¥M\)|\bM\b|百万)", re.IGNORECASE), "M"),
    (re.compile(r"(?:\bK\b|\bThousand\b|\(\$K\)|千)", re.IGNORECASE), "K"),
]

_YEAR_COL_PATTERN = re.compile(r"(?:^year$|_year$|^fy$|^yr$|年份|年度)", re.IGNORECASE)
_NUMERIC_LINE_PATTERN = re.compile(r"(?:\d[\d,]*\.?\d*\s*(?:%|pp|bps|x|亿|万|\$|¥)?\s+){2,}\d")


def compute_file_sha256(path: Path) -> str:
    """Compute deterministic SHA-256 hex digest of a local file."""
    hasher = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def _detect_currency(text: str, number_format: str | None = None) -> str | None:
    combined = f"{text.replace('_', ' ')} {number_format or ''}"
    for pattern, code in _CURRENCY_PATTERNS:
        if pattern.search(combined):
            return code
    return None


def _detect_unit(text: str, number_format: str | None = None) -> str | None:
    if number_format:
        if "%" in number_format:
            return "%"
        if '"pp"' in number_format:
            return "pp"
        if '"bps"' in number_format:
            return "bps"
        if '"x"' in number_format:
            return "x"
    normalized = text.replace("_", " ")
    for pattern, unit in _UNIT_PATTERNS:
        if pattern.search(normalized):
            return unit
    return None


def _detect_all_currencies(text: str) -> set[str]:
    normalized = text.replace("_", " ")
    return {code for pattern, code in _CURRENCY_PATTERNS if pattern.search(normalized)}


def _detect_all_units(text: str) -> set[str]:
    normalized = text.replace("_", " ")
    return {unit for pattern, unit in _UNIT_PATTERNS if pattern.search(normalized)}


def _truncate(value: Any, max_len: int = 80) -> str:
    text = str(value).strip().replace("\n", " ")
    if len(text) <= max_len:
        return text
    return text[: max_len - 1] + "…"


def _is_numeric_dtype(dtype: pl.DataType) -> bool:
    return dtype in (
        pl.Int8,
        pl.Int16,
        pl.Int32,
        pl.Int64,
        pl.UInt8,
        pl.UInt16,
        pl.UInt32,
        pl.UInt64,
        pl.Float32,
        pl.Float64,
        pl.Decimal,
    )


def _is_temporal_dtype(dtype: pl.DataType) -> bool:
    return dtype in (pl.Date, pl.Datetime, pl.Time) or isinstance(dtype, pl.Datetime)


def _safe_float(val: Any) -> float | None:
    if val is None:
        return None
    try:
        fval = float(val)
        if fval != fval:  # NaN check
            return None
        return round(fval, 6)
    except (TypeError, ValueError):
        return None


def profile_dataframe(
    df: pl.DataFrame,
    table_name: str,
    *,
    number_formats: dict[str, str] | None = None,
    max_sample_values: int = 3,
) -> dict[str, Any]:
    """Profile a Polars DataFrame into a compact schema/stats/unit dictionary."""
    row_count = df.height
    col_count = df.width
    number_formats = number_formats or {}
    columns_out: list[dict[str, Any]] = []
    detected_units: set[str] = set()
    detected_currencies: set[str] = set()

    for col_name in df.columns:
        series = df[col_name]
        dtype = series.dtype
        null_count = int(series.null_count())
        null_rate = round(null_count / row_count, 6) if row_count > 0 else 0.0
        non_null = series.drop_nulls()
        distinct_count = int(non_null.n_unique())

        num_fmt = number_formats.get(col_name)
        unit = _detect_unit(col_name, num_fmt)
        currency = _detect_currency(col_name, num_fmt)
        if unit:
            detected_units.add(unit)
        if currency:
            detected_currencies.add(currency)

        col_info: dict[str, Any] = {
            "name": col_name,
            "dtype": str(dtype),
            "null_count": null_count,
            "null_rate": null_rate,
            "distinct_count": distinct_count,
            "detected_unit": unit,
            "detected_currency": currency,
        }
        if num_fmt:
            col_info["excel_number_format"] = num_fmt

        if _is_numeric_dtype(dtype) and non_null.len() > 0:
            float_s = non_null.cast(pl.Float64)
            q25 = _safe_float(float_s.quantile(0.25))
            q50 = _safe_float(float_s.quantile(0.50))
            q75 = _safe_float(float_s.quantile(0.75))
            outlier_count = 0
            if q25 is not None and q75 is not None:
                iqr = q75 - q25
                if iqr > 0:
                    lo = q25 - 1.5 * iqr
                    hi = q75 + 1.5 * iqr
                    outlier_count = int(((float_s < lo) | (float_s > hi)).sum())

            col_info["numeric_stats"] = {
                "min": _safe_float(float_s.min()),
                "q25": q25,
                "median": q50,
                "q75": q75,
                "max": _safe_float(float_s.max()),
                "mean": _safe_float(float_s.mean()),
                "std": _safe_float(float_s.std()),
                "outlier_count_iqr": outlier_count,
            }
            if _YEAR_COL_PATTERN.search(col_name):
                col_info["date_span"] = {
                    "min": str(non_null.min()),
                    "max": str(non_null.max()),
                }
        elif _is_temporal_dtype(dtype) and non_null.len() > 0:
            col_info["date_span"] = {
                "min": str(non_null.min()),
                "max": str(non_null.max()),
            }

        samples = [_truncate(v) for v in non_null.unique(maintain_order=True).head(max_sample_values).to_list()]
        col_info["sample_values"] = samples
        columns_out.append(col_info)

    return {
        "table_name": table_name,
        "row_count": row_count,
        "col_count": col_count,
        "detected_units": sorted(detected_units),
        "detected_currencies": sorted(detected_currencies),
        "columns": columns_out,
    }


def _profile_csv_or_tsv(path: Path, separator: str) -> dict[str, Any]:
    df = pl.read_csv(path, separator=separator, try_parse_dates=True, ignore_errors=False)
    return {
        "tables": [profile_dataframe(df, path.stem)],
    }


def _profile_parquet(path: Path) -> dict[str, Any]:
    df = pl.read_parquet(path)
    return {
        "tables": [profile_dataframe(df, path.stem)],
    }


def _detect_header_row(rows: list[tuple[Any, ...]], max_scan: int = 10) -> int:
    """Find the most likely header row index in an Excel sheet (handles title banners)."""
    best_idx = 0
    best_score = -1.0
    for idx, row in enumerate(rows[:max_scan]):
        non_empty = [c for c in row if c is not None and str(c).strip() != ""]
        if not non_empty:
            continue
        str_count = sum(1 for c in non_empty if isinstance(c, str))
        score = len(non_empty) + 0.5 * str_count
        if score > best_score:
            best_score = score
            best_idx = idx
    return best_idx


def _profile_xlsx(path: Path) -> dict[str, Any]:
    wb = openpyxl.load_workbook(path, data_only=True, read_only=False)
    tables: list[dict[str, Any]] = []
    sheet_meta: list[dict[str, Any]] = []

    try:
        for ws in wb.worksheets:
            merged_count = len(ws.merged_cells.ranges)
            sheet_state = ws.sheet_state
            raw_rows = list(ws.iter_rows(values_only=True))

            sheet_meta.append(
                {
                    "sheet_name": ws.title,
                    "state": sheet_state,
                    "merged_cell_ranges": merged_count,
                    "raw_row_count": len(raw_rows),
                    "raw_col_count": ws.max_column or 0,
                }
            )

            non_empty_rows = [r for r in raw_rows if any(c is not None and str(c).strip() != "" for c in r)]
            if not non_empty_rows:
                tables.append(
                    {
                        "table_name": ws.title,
                        "row_count": 0,
                        "col_count": 0,
                        "detected_units": [],
                        "detected_currencies": [],
                        "columns": [],
                        "sheet_state": sheet_state,
                        "merged_cell_ranges": merged_count,
                    }
                )
                continue

            header_idx = _detect_header_row(raw_rows)
            raw_headers = raw_rows[header_idx]
            headers: list[str] = []
            seen: dict[str, int] = {}
            for col_i, h in enumerate(raw_headers):
                base = str(h).strip() if h is not None and str(h).strip() else f"col_{col_i + 1}"
                if base in seen:
                    seen[base] += 1
                    headers.append(f"{base}_{seen[base]}")
                else:
                    seen[base] = 0
                    headers.append(base)

            # Inspect Excel number format from first non-null data cell per column
            num_formats: dict[str, str] = {}
            for col_i, col_name in enumerate(headers):
                for row_i in range(header_idx + 2, min(ws.max_row + 1, header_idx + 25)):
                    cell = ws.cell(row=row_i, column=col_i + 1)
                    if cell.value is not None and cell.number_format and cell.number_format != "General":
                        num_formats[col_name] = cell.number_format
                        break

            data_rows = [
                r
                for r in raw_rows[header_idx + 1 :]
                if any(c is not None and str(c).strip() != "" for c in r)
            ]

            col_dict: dict[str, list[Any]] = {h: [] for h in headers}
            for r in data_rows:
                for col_i, h in enumerate(headers):
                    val = r[col_i] if col_i < len(r) else None
                    col_dict[h].append(val)

            if data_rows:
                series_list: list[pl.Series] = []
                for h, vals in col_dict.items():
                    try:
                        series_list.append(pl.Series(name=h, values=vals))
                    except Exception:
                        series_list.append(pl.Series(name=h, values=[None if v is None else str(v) for v in vals]))
                df = pl.DataFrame(series_list)
            else:
                df = pl.DataFrame({h: pl.Series(name=h, values=[], dtype=pl.Utf8) for h in headers})

            tbl_profile = profile_dataframe(df, ws.title, number_formats=num_formats)
            tbl_profile["sheet_state"] = sheet_state
            tbl_profile["header_row_index"] = header_idx + 1
            tbl_profile["merged_cell_ranges"] = merged_count
            tables.append(tbl_profile)
    finally:
        wb.close()

    return {
        "sheets": sheet_meta,
        "tables": tables,
    }


def _duckdb_query_to_polars(con: duckdb.DuckDBPyConnection, sql: str) -> pl.DataFrame:
    """Convert a DuckDB query result into a Polars DataFrame without requiring pyarrow."""
    cursor = con.execute(sql)
    cols = [desc[0] for desc in (cursor.description or [])]
    rows = cursor.fetchall()
    if not cols:
        return pl.DataFrame()
    if not rows:
        return pl.DataFrame({c: pl.Series(name=c, values=[], dtype=pl.Utf8) for c in cols})
    return pl.DataFrame(rows, schema=cols, orient="row")


def _profile_duckdb(path: Path) -> dict[str, Any]:
    con = duckdb.connect(str(path), read_only=True)
    tables: list[dict[str, Any]] = []
    try:
        rows = con.execute(
            """
            SELECT table_schema, table_name, table_type
            FROM information_schema.tables
            WHERE table_schema NOT IN ('information_schema', 'pg_catalog')
            ORDER BY table_schema, table_name
            """
        ).fetchall()
        for schema_name, table_name, table_type in rows:
            qualified = f'"{schema_name}"."{table_name}"'
            df = _duckdb_query_to_polars(con, f"SELECT * FROM {qualified}")
            t_prof = profile_dataframe(df, f"{schema_name}.{table_name}" if schema_name != "main" else table_name)
            t_prof["table_type"] = table_type
            tables.append(t_prof)
    finally:
        con.close()
    return {"tables": tables}


def _profile_pdf(path: Path, max_snippets: int = 5) -> dict[str, Any]:
    reader = PdfReader(str(path))
    page_count = len(reader.pages)
    total_chars = 0
    table_like_pages: list[int] = []
    detected_units: set[str] = set()
    detected_currencies: set[str] = set()
    snippets: list[str] = []

    for idx, page in enumerate(reader.pages, start=1):
        text = page.extract_text() or ""
        total_chars += len(text)
        detected_units.update(_detect_all_units(text))
        detected_currencies.update(_detect_all_currencies(text))

        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        if any(_NUMERIC_LINE_PATTERN.search(ln) for ln in lines):
            table_like_pages.append(idx)
        for ln in lines:
            if len(snippets) >= max_snippets:
                break
            if len(ln) >= 6:
                snippets.append(_truncate(ln, 120))

    meta_raw = reader.metadata or {}
    meta = {
        "title": str(meta_raw.get("/Title", "")) if meta_raw.get("/Title") else None,
        "author": str(meta_raw.get("/Author", "")) if meta_raw.get("/Author") else None,
    }
    return {
        "document_summary": {
            "page_count": page_count,
            "char_count": total_chars,
            "table_like_pages": table_like_pages,
            "detected_units": sorted(detected_units),
            "detected_currencies": sorted(detected_currencies),
            "metadata": meta,
            "compact_snippets": snippets,
        }
    }


def _profile_docx(path: Path, max_headings: int = 12) -> dict[str, Any]:
    doc = DocxDocument(str(path))
    paragraphs = [p for p in doc.paragraphs if p.text.strip()]
    char_count = sum(len(p.text) for p in paragraphs)

    headings: list[dict[str, Any]] = []
    detected_units: set[str] = set()
    detected_currencies: set[str] = set()

    for p in paragraphs:
        txt = p.text.strip()
        detected_units.update(_detect_all_units(txt))
        detected_currencies.update(_detect_all_currencies(txt))
        style_name = p.style.name if p.style else ""
        if style_name.startswith("Heading") and len(headings) < max_headings:
            headings.append({"style": style_name, "text": _truncate(txt, 120)})

    table_summaries: list[dict[str, Any]] = []
    for t_idx, table in enumerate(doc.tables, start=1):
        row_count = len(table.rows)
        col_count = len(table.columns) if row_count > 0 else 0
        headers = [_truncate(cell.text, 60) for cell in table.rows[0].cells] if row_count > 0 else []
        header_text = " ".join(headers)
        u = _detect_unit(header_text)
        c = _detect_currency(header_text)
        if u:
            detected_units.add(u)
        if c:
            detected_currencies.add(c)
        table_summaries.append(
            {
                "table_index": t_idx,
                "row_count": max(0, row_count - 1),
                "col_count": col_count,
                "headers": headers,
            }
        )

    return {
        "document_summary": {
            "paragraph_count": len(paragraphs),
            "char_count": char_count,
            "heading_outline": headings,
            "table_count": len(doc.tables),
            "table_summaries": table_summaries,
            "detected_units": sorted(detected_units),
            "detected_currencies": sorted(detected_currencies),
        }
    }


def profile_file(file_path: str | Path) -> dict[str, Any]:
    """Profile a single local file into a compact zero-context JSON dictionary."""
    path = Path(file_path).resolve()
    if not path.exists() or not path.is_file():
        raise FileNotFoundError(f"Source file not found: {path}")

    ext = path.suffix.lower().lstrip(".")
    format_map = {
        "csv": "csv",
        "tsv": "tsv",
        "xlsx": "xlsx",
        "xlsm": "xlsx",
        "parquet": "parquet",
        "pq": "parquet",
        "duckdb": "duckdb",
        "ddb": "duckdb",
        "pdf": "pdf",
        "docx": "docx",
    }
    if ext not in format_map:
        raise ValueError(f"Unsupported file format '.{ext}' for profiler: {path.name}")

    fmt = format_map[ext]
    base: dict[str, Any] = {
        "file_path": str(path),
        "file_name": path.name,
        "file_format": fmt,
        "size_bytes": path.stat().st_size,
        "sha256": compute_file_sha256(path),
        "profiled_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
    }

    if fmt == "csv":
        base.update(_profile_csv_or_tsv(path, separator=","))
    elif fmt == "tsv":
        base.update(_profile_csv_or_tsv(path, separator="\t"))
    elif fmt == "parquet":
        base.update(_profile_parquet(path))
    elif fmt == "xlsx":
        base.update(_profile_xlsx(path))
    elif fmt == "duckdb":
        base.update(_profile_duckdb(path))
    elif fmt == "pdf":
        base.update(_profile_pdf(path))
    elif fmt == "docx":
        base.update(_profile_docx(path))

    return base


def profile_sources(paths: Sequence[str | Path]) -> dict[str, Any]:
    """Profile multiple local files into a compact data-catalog.json structure."""
    profiles = [profile_file(p) for p in paths]
    return {
        "schema_version": CATALOG_SCHEMA_VERSION,
        "file_count": len(profiles),
        "total_size_bytes": sum(p["size_bytes"] for p in profiles),
        "files": profiles,
    }
