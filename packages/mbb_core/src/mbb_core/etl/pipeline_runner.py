"""Deterministic Python/DuckDB/Polars ETL & screening runner for Buildmbb.

Executes SOP fetch_spec and screening_spec rules 100% locally in < 200 ms on
representative datasets, returning normalized tables, anomaly flags, and
deterministic SHA-256 provenance hashes. Also emits standalone replay scripts
for Step 7 Zero-Touch SOP Replay.
"""

from __future__ import annotations

import hashlib
import json
import re
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

import duckdb
import openpyxl
import polars as pl

from .profiler import compute_file_sha256

_SAFE_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_DISALLOWED_SQL_RE = re.compile(
    r"\b(?:COPY|ATTACH|DETACH|INSTALL|LOAD|EXPORT|IMPORT|PRAGMA|CALL|CREATE\s+SECRET)\b",
    re.IGNORECASE,
)


def _duckdb_to_polars(con: duckdb.DuckDBPyConnection, sql: str) -> pl.DataFrame:
    """Execute a DuckDB SELECT query and return a Polars DataFrame without pyarrow."""
    cursor = con.execute(sql)
    cols = [desc[0] for desc in (cursor.description or [])]
    rows = cursor.fetchall()
    if not cols:
        return pl.DataFrame()
    if not rows:
        return pl.DataFrame({c: pl.Series(name=c, values=[], dtype=pl.Utf8) for c in cols})
    return pl.DataFrame(rows, schema=cols, orient="row")


def _register_polars_in_duckdb(
    con: duckdb.DuckDBPyConnection,
    alias: str,
    df: pl.DataFrame,
    scratch_dir: Path,
) -> None:
    """Register a Polars DataFrame as a DuckDB view using fast local Parquet IPC (zero pyarrow)."""
    _validate_identifier(alias)
    pq_path = scratch_dir / f"{alias}.parquet"
    df.write_parquet(pq_path)
    escaped = str(pq_path).replace("'", "''")
    con.execute(f'CREATE OR REPLACE VIEW "{alias}" AS SELECT * FROM read_parquet(\'{escaped}\')')


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _validate_identifier(name: str) -> str:
    if not _SAFE_IDENT_RE.match(name):
        raise ValueError(f"Unsafe identifier '{name}'; must match ^[A-Za-z_][A-Za-z0-9_]*$.")
    return name


def _normalize_value(val: Any) -> Any:
    if val is None:
        return None
    if isinstance(val, float):
        if val != val:  # NaN
            return None
        return round(val, 8)
    if isinstance(val, (int, str, bool)):
        return val
    return str(val)


def _load_xlsx_as_polars(path: Path, sheet_name: str | None = None) -> pl.DataFrame:
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    try:
        ws = wb[sheet_name] if sheet_name else wb.worksheets[0]
        rows = list(ws.iter_rows(values_only=True))
    finally:
        wb.close()

    non_empty = [r for r in rows if any(c is not None and str(c).strip() != "" for c in r)]
    if not non_empty:
        return pl.DataFrame()

    raw_headers = non_empty[0]
    headers = [
        str(h).strip() if h is not None and str(h).strip() else f"col_{idx + 1}"
        for idx, h in enumerate(raw_headers)
    ]
    data_rows = non_empty[1:]
    if not data_rows:
        return pl.DataFrame({h: pl.Series(name=h, values=[], dtype=pl.Utf8) for h in headers})

    cols: dict[str, list[Any]] = {h: [] for h in headers}
    for row in data_rows:
        for idx, h in enumerate(headers):
            cols[h].append(row[idx] if idx < len(row) else None)

    series_list: list[pl.Series] = []
    for h, vals in cols.items():
        try:
            series_list.append(pl.Series(name=h, values=vals))
        except Exception:
            series_list.append(pl.Series(name=h, values=[None if v is None else str(v) for v in vals]))
    return pl.DataFrame(series_list)


def _load_source_dataframe(spec: Any) -> tuple[pl.DataFrame, str]:
    """Load a source spec into a Polars DataFrame and compute its deterministic SHA-256."""
    if isinstance(spec, pl.DataFrame):
        digest = _sha256_text(_canonical_json(spec.to_dicts()))
        return spec, digest

    if isinstance(spec, list):
        df = pl.DataFrame(spec) if spec else pl.DataFrame()
        digest = _sha256_text(_canonical_json(spec))
        return df, digest

    sheet_name: str | None = None
    duckdb_table: str | None = None
    if isinstance(spec, dict):
        path = Path(spec["path"]).resolve()
        sheet_name = spec.get("sheet")
        duckdb_table = spec.get("table")
    elif isinstance(spec, tuple) and len(spec) == 2:
        path = Path(spec[0]).resolve()
        sheet_name = spec[1]
        duckdb_table = spec[1]
    else:
        path = Path(spec).resolve()

    if not path.exists():
        raise FileNotFoundError(f"ETL source not found: {path}")

    file_hash = compute_file_sha256(path)
    ext = path.suffix.lower().lstrip(".")
    if ext == "csv":
        df = pl.read_csv(path, try_parse_dates=True)
    elif ext == "tsv":
        df = pl.read_csv(path, separator="\t", try_parse_dates=True)
    elif ext in ("parquet", "pq"):
        df = pl.read_parquet(path)
    elif ext in ("xlsx", "xlsm"):
        df = _load_xlsx_as_polars(path, sheet_name=sheet_name)
    elif ext in ("duckdb", "ddb"):
        con = duckdb.connect(str(path), read_only=True)
        try:
            if duckdb_table is None:
                first = con.execute(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = 'main' ORDER BY table_name LIMIT 1"
                ).fetchone()
                if not first:
                    raise ValueError(f"No tables found in DuckDB database: {path}")
                duckdb_table = str(first[0])
            _validate_identifier(duckdb_table)
            df = _duckdb_to_polars(con, f'SELECT * FROM "{duckdb_table}"')
        finally:
            con.close()
    else:
        raise ValueError(f"Unsupported ETL source format '.{ext}': {path.name}")

    return df, file_hash


def _build_filter_expr(rule: Mapping[str, Any]) -> pl.Expr:
    col_name = str(rule["column"])
    op = str(rule["op"]).lower().strip()
    val = rule.get("value")
    col = pl.col(col_name)

    if op in ("==", "eq", "="):
        return col == val
    if op in ("!=", "ne", "<>"):
        return col != val
    if op in (">", "gt"):
        return col > val
    if op in (">=", "gte"):
        return col >= val
    if op in ("<", "lt"):
        return col < val
    if op in ("<=", "lte"):
        return col <= val
    if op == "in":
        return col.is_in(list(val))
    if op == "not_in":
        return ~col.is_in(list(val))
    if op == "is_not_null":
        return col.is_not_null()
    if op == "is_null":
        return col.is_null()
    if op == "contains":
        return col.cast(pl.Utf8).str.contains(str(val), literal=True)
    if op == "not_contains":
        return ~col.cast(pl.Utf8).str.contains(str(val), literal=True)
    raise ValueError(f"Unsupported screening operator: {op}")


def _apply_fetch_spec(
    con: duckdb.DuckDBPyConnection,
    loaded: Mapping[str, pl.DataFrame],
    fetch_spec: Mapping[str, Any],
    scratch_dir: Path,
) -> pl.DataFrame:
    if "sql" in fetch_spec and fetch_spec["sql"]:
        sql = str(fetch_spec["sql"]).strip()
        if _DISALLOWED_SQL_RE.search(sql):
            raise ValueError("Disallowed SQL statement in fetch_spec; only read-only SELECT queries are permitted.")
        return _duckdb_to_polars(con, sql)

    source_alias = fetch_spec.get("source")
    if not source_alias:
        if len(loaded) == 1:
            source_alias = next(iter(loaded.keys()))
        else:
            raise ValueError("fetch_spec must specify 'source' alias or 'sql' when multiple sources are provided.")
    if source_alias not in loaded:
        raise KeyError(f"Unknown source alias '{source_alias}' in fetch_spec.")

    df = loaded[source_alias]

    if fetch_spec.get("rename"):
        df = df.rename(dict(fetch_spec["rename"]))

    if fetch_spec.get("unit_scale"):
        scale_exprs = [
            (pl.col(col_name).cast(pl.Float64) * float(factor)).alias(col_name)
            for col_name, factor in fetch_spec["unit_scale"].items()
            if col_name in df.columns
        ]
        if scale_exprs:
            df = df.with_columns(scale_exprs)

    if fetch_spec.get("computed_columns"):
        _register_polars_in_duckdb(con, "__mbb_stage_fetch", df, scratch_dir)
        extra_selects = ", ".join(
            f'({expr}) AS "{_validate_identifier(col_name)}"'
            for col_name, expr in fetch_spec["computed_columns"].items()
        )
        df = _duckdb_to_polars(con, f"SELECT *, {extra_selects} FROM __mbb_stage_fetch")

    if fetch_spec.get("group_by"):
        group_cols = list(fetch_spec["group_by"])
        aggs_spec = fetch_spec.get("aggregations") or {}
        agg_exprs: list[pl.Expr] = []
        for out_col, spec in aggs_spec.items():
            src_col = spec["col"]
            agg_fn = str(spec["agg"]).lower()
            c = pl.col(src_col)
            if agg_fn == "sum":
                agg_exprs.append(c.sum().alias(out_col))
            elif agg_fn in ("mean", "avg"):
                agg_exprs.append(c.mean().alias(out_col))
            elif agg_fn == "min":
                agg_exprs.append(c.min().alias(out_col))
            elif agg_fn == "max":
                agg_exprs.append(c.max().alias(out_col))
            elif agg_fn == "median":
                agg_exprs.append(c.median().alias(out_col))
            elif agg_fn == "count":
                agg_exprs.append(c.count().alias(out_col))
            else:
                raise ValueError(f"Unsupported aggregation function: {agg_fn}")
        df = df.group_by(group_cols, maintain_order=True).agg(agg_exprs)

    if fetch_spec.get("select"):
        df = df.select(list(fetch_spec["select"]))

    if fetch_spec.get("sort_by"):
        sort_cols: list[str] = []
        descending: list[bool] = []
        for item in fetch_spec["sort_by"]:
            if isinstance(item, str):
                sort_cols.append(item)
                descending.append(False)
            elif isinstance(item, (list, tuple)) and len(item) == 2:
                sort_cols.append(str(item[0]))
                descending.append(str(item[1]).lower() in ("desc", "descending", "true"))
            elif isinstance(item, Mapping):
                sort_cols.append(str(item["column"]))
                descending.append(str(item.get("direction", "asc")).lower() == "desc")
        if sort_cols:
            df = df.sort(sort_cols, descending=descending)

    if fetch_spec.get("limit"):
        df = df.head(int(fetch_spec["limit"]))

    return df


def _apply_screening_spec(
    df: pl.DataFrame,
    screening_spec: Mapping[str, Any] | None,
) -> tuple[pl.DataFrame, int, list[dict[str, Any]]]:
    if not screening_spec:
        return df, 0, []

    initial_rows = df.height

    # 1. Include filters
    for rule in screening_spec.get("include_filters") or []:
        df = df.filter(_build_filter_expr(rule))

    # 2. Exclude filters (e.g., strip one-off subsidies or test SKUs)
    for rule in screening_spec.get("exclude_filters") or []:
        df = df.filter(~_build_filter_expr(rule).fill_null(False))

    # 3. Minimum sample size cohort filter (e.g., n >= 30)
    min_sample = screening_spec.get("min_sample_size")
    if min_sample:
        col_name = str(min_sample["column"])
        threshold = min_sample["threshold"]
        df = df.filter(pl.col(col_name) >= threshold)

    # 4. Top-K with optional "Other" bucket
    top_k_cfg = screening_spec.get("top_k_with_other")
    if top_k_cfg and df.height > int(top_k_cfg["k"]):
        group_col = str(top_k_cfg["group_col"])
        value_col = str(top_k_cfg["value_col"])
        k = int(top_k_cfg["k"])
        other_label = str(top_k_cfg.get("other_label", "Other"))
        max_other_share = top_k_cfg.get("max_other_share")

        tie_breakers = [c for c in df.columns if c != value_col]
        df_sorted = df.sort(
            [value_col, *tie_breakers],
            descending=[True, *([False] * len(tie_breakers))],
        )
        top_df = df_sorted.head(k)
        tail_df = df_sorted.tail(df_sorted.height - k)

        total_val = float(df_sorted[value_col].cast(pl.Float64).sum() or 0.0)
        tail_val = float(tail_df[value_col].cast(pl.Float64).sum() or 0.0)
        other_share = (tail_val / total_val) if total_val != 0 else 0.0

        bucket_other = True
        if max_other_share is not None and other_share > float(max_other_share):
            bucket_other = False

        if bucket_other:
            other_row: dict[str, Any] = {}
            for col_name in df.columns:
                if col_name == group_col:
                    other_row[col_name] = other_label
                elif df[col_name].dtype.is_numeric():
                    other_row[col_name] = tail_df[col_name].sum()
                else:
                    other_row[col_name] = None
            other_df = pl.DataFrame([other_row], schema=df.schema)
            df = pl.concat([top_df, other_df], how="vertical")
        else:
            df = df_sorted

    screened_out_count = max(0, initial_rows - df.height)

    # 5. Anomaly detection rules (materiality triggers)
    anomalies: list[dict[str, Any]] = []
    anomaly_rules = screening_spec.get("anomaly_rules") or []
    if anomaly_rules and df.height > 0:
        rows_dicts = df.to_dicts()
        for rule in anomaly_rules:
            r_name = str(rule["name"])
            col_name = str(rule["column"])
            op = str(rule["op"]).strip()
            threshold = float(rule["threshold"])
            use_abs = bool(rule.get("abs_value", False))
            for row_idx, row in enumerate(rows_dicts):
                raw_v = row.get(col_name)
                if raw_v is None:
                    continue
                try:
                    num_v = float(raw_v)
                except (TypeError, ValueError):
                    continue
                cmp_v = abs(num_v) if use_abs else num_v
                triggered = (
                    (op == ">=" and cmp_v >= threshold)
                    or (op == ">" and cmp_v > threshold)
                    or (op == "<=" and cmp_v <= threshold)
                    or (op == "<" and cmp_v < threshold)
                )
                if triggered:
                    anomalies.append(
                        {
                            "rule_name": r_name,
                            "row_index": row_idx,
                            "column": col_name,
                            "value": round(num_v, 6),
                            "threshold": threshold,
                            "direction": "positive" if num_v >= 0 else "negative",
                            "row_key": _normalize_value(row.get(df.columns[0])),
                        }
                    )

    return df, screened_out_count, anomalies


@dataclass
class PipelineResult:
    """Structured deterministic output from Buildmbb ETL pipeline execution."""

    columns: list[str]
    rows: list[dict[str, Any]]
    row_count: int
    screened_out_count: int
    anomalies: list[dict[str, Any]]
    input_hashes: dict[str, str]
    spec_sha256: str
    output_sha256: str
    provenance_sha256: str
    elapsed_ms: float
    engine: str = "duckdb+polars"
    dataframe: pl.DataFrame = field(repr=False, default_factory=pl.DataFrame)

    def to_dict(self) -> dict[str, Any]:
        return {
            "columns": self.columns,
            "rows": self.rows,
            "row_count": self.row_count,
            "screened_out_count": self.screened_out_count,
            "anomalies": self.anomalies,
            "provenance": {
                "engine": self.engine,
                "input_hashes": self.input_hashes,
                "spec_sha256": self.spec_sha256,
                "output_sha256": self.output_sha256,
                "provenance_sha256": self.provenance_sha256,
                "elapsed_ms": self.elapsed_ms,
            },
        }


def run_pipeline(
    sources: Mapping[str, Any],
    fetch_spec: Mapping[str, Any],
    screening_spec: Mapping[str, Any] | None = None,
) -> PipelineResult:
    """Execute deterministic local DuckDB/Polars fetch & screening rules."""
    t0 = time.perf_counter()

    loaded: dict[str, pl.DataFrame] = {}
    input_hashes: dict[str, str] = {}
    direct_parquet_paths: dict[str, Path] = {}
    for alias, src_spec in sources.items():
        _validate_identifier(alias)
        if isinstance(src_spec, (str, Path)) and Path(src_spec).suffix.lower() in (".parquet", ".pq"):
            pq_p = Path(src_spec).resolve()
            if not pq_p.exists():
                raise FileNotFoundError(f"ETL source not found: {pq_p}")
            input_hashes[alias] = compute_file_sha256(pq_p)
            direct_parquet_paths[alias] = pq_p
            if "sql" not in fetch_spec or not fetch_spec["sql"]:
                loaded[alias] = pl.read_parquet(pq_p)
        else:
            df, digest = _load_source_dataframe(src_spec)
            loaded[alias] = df
            input_hashes[alias] = digest

    with tempfile.TemporaryDirectory(prefix="mbb_etl_") as tmp_dir:
        scratch_dir = Path(tmp_dir)
        con = duckdb.connect(":memory:")
        try:
            for alias, pq_p in direct_parquet_paths.items():
                escaped = str(pq_p).replace("'", "''")
                con.execute(f'CREATE OR REPLACE VIEW "{alias}" AS SELECT * FROM read_parquet(\'{escaped}\')')
            for alias, df in loaded.items():
                if alias not in direct_parquet_paths:
                    _register_polars_in_duckdb(con, alias, df, scratch_dir)
            fetched_df = _apply_fetch_spec(con, loaded, fetch_spec, scratch_dir)
        finally:
            con.close()

    screened_df, screened_out_count, anomalies = _apply_screening_spec(fetched_df, screening_spec)

    normalized_rows = [
        {k: _normalize_value(v) for k, v in row.items()}
        for row in screened_df.to_dicts()
    ]

    spec_sha256 = _sha256_text(
        _canonical_json({"fetch_spec": dict(fetch_spec), "screening_spec": dict(screening_spec or {})})
    )
    output_sha256 = _sha256_text(_canonical_json({"columns": screened_df.columns, "rows": normalized_rows}))
    provenance_sha256 = _sha256_text(
        _canonical_json(
            {
                "input_hashes": input_hashes,
                "spec_sha256": spec_sha256,
                "output_sha256": output_sha256,
            }
        )
    )

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)

    return PipelineResult(
        columns=list(screened_df.columns),
        rows=normalized_rows,
        row_count=len(normalized_rows),
        screened_out_count=screened_out_count,
        anomalies=anomalies,
        input_hashes=input_hashes,
        spec_sha256=spec_sha256,
        output_sha256=output_sha256,
        provenance_sha256=provenance_sha256,
        elapsed_ms=elapsed_ms,
        dataframe=screened_df,
    )


def emit_replay_script(
    output_path: str | Path,
    sources: Mapping[str, str | Path],
    fetch_spec: Mapping[str, Any],
    screening_spec: Mapping[str, Any] | None = None,
) -> Path:
    """Emit a standalone deterministic Python replay script for Step 7 Zero-Touch Replay."""
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)

    sources_json = json.dumps({k: str(v) for k, v in sources.items()}, indent=2, ensure_ascii=False)
    fetch_json = json.dumps(dict(fetch_spec), indent=2, ensure_ascii=False)
    screening_json = json.dumps(dict(screening_spec or {}), indent=2, ensure_ascii=False)

    script = f'''#!/usr/bin/env python3
"""Auto-generated deterministic Buildmbb ETL replay script (oh-my-mbb)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from mbb_core.etl.pipeline_runner import run_pipeline

DEFAULT_SOURCES = {sources_json}
FETCH_SPEC = {fetch_json}
SCREENING_SPEC = {screening_json}


def main() -> None:
    parser = argparse.ArgumentParser(description="Deterministic oh-my-mbb ETL replay")
    parser.add_argument("--sources-json", type=str, default=None, help="Optional JSON override mapping alias->path")
    parser.add_argument("--out", type=str, required=True, help="Output JSON path")
    args = parser.parse_args()

    sources = json.loads(args.sources_json) if args.sources_json else DEFAULT_SOURCES
    result = run_pipeline(sources, FETCH_SPEC, SCREENING_SPEC)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
'''
    target.write_text(script, encoding="utf-8")
    return target
