# Buildmbb · profile, compute and audit

Use the [shared contract](../SKILL.md) for Step 3 and replay. Work locally with `OFFICECLI_SKIP_UPDATE=1`. Check the local `mbb etl --help`, available source adapters, fonts and resident officecli. Never install packages or contact a data provider during a run.

## Zero-context profiling

1. Supply the profiler with authorized read-only sources. Inspect XLSX hidden sheets, merged headers, formats and cached formulas, CSV/TSV delimiters and encoding, Parquet types, SQLite/DuckDB keys and PDF/DOCX table locators. Mark extraction gaps.
2. Return `data-catalog.json` with table grain, column types, counts, distinct keys, null ratios, date spans, units, currencies and outlier quartiles. Keep full raw tables outside the reasoning context.
3. Match the catalog against `fetch_spec` and `screening_spec`. Check actual period coverage, duplicate keys, join cardinality and percent-versus-fraction storage. Block dependent calculations for ambiguous units or required fields that are missing. Never convert unknowns to zero.

## Deterministic ETL

Invoke `mbb etl` for the workspace, contracts and input paths using its documented arguments. Have `mbb_core` materialize the replayable DuckDB SQL or Polars pipeline under `etl/` and normalized `data/exhibit-*.json` slices. Keep the generated entrypoint and its hash. Agents pass declarative JSON only.

- Pin input hashes, parameters, date boundaries and precision. Apply exclusions in the specified order. Resolve ranking ties with a stable key. Record pre/post row counts, dropped reasons and unmatched records.
- Reconcile totals before and after joins to catch fan-out. Trace every slice through source file, sheet/page, cell range or SQL and formula lineage. Include units, denominator scope and period.
- Recompute from raw inputs independently of displayed results. Test ratios against zero denominators, weighted means against weight sums, CAGR against elapsed intervals and waterfall end against start plus signed changes. Compare using the stated rounding tolerance. Block on disagreement.
- If a valid calculation contradicts the story, emit `VERDICT_REVISED` with affected slide IDs and evidence. Return it to Mindmbb. Preserve the data and rerun dependent claims before compilation.

## T1–T4 Source Bar and confidence

For v2 comparison marks, supply stable period, segment and task keys. Verify CAGR against elapsed years, total changes against both balances, segment-level changes against the same stack boundary and weighted means against the sum of weights. Preserve both sides of zero for a unit Mekko. Give every axis break a specific range or bar and a visible scale note. For SOP replay, recompute sign and rank on like-for-like windows and keep the prior evidence values available for the verdict diff.

Register each source once in `02-evidence.json` under `evidence.sources` with `source_id`, `title`, `tier`, `kind`, publisher, date, locator and SHA-256 where available. Use the core verifier's classification. As a working hierarchy, prioritize T1 original official records, T2 other accountable primary publications, T3 traceable secondary analysis and T4 unverified leads. Use `USER_PRIMARY` for user originals. A stored URL is provenance only. Never fetch it during the offline run.

Grade the individual claim separately. Use `A` for corroborated T1/T2 primary evidence, `B` for a verified single primary or user source, `C` for secondary or unverified evidence with a mandatory caveat footnote and `E` for explicit estimates with a visible basis formula. Keep disagreements and failed checks in `caveat_or_conflict`. Never promote a lead by repetition.

Each `evidence.items` entry needs a unique `EV-` ID with three to five digits, metric, value, unit, period, source ID and grade. Retain `exact_locator` and authorized `verbatim_excerpt` for inputs. Record `formula_excel` and `derived_from` IDs for calculations. Check that references resolve, are acyclic and preserve precision. For example, the following is a derived item with two upstream rows in the same workbook sheet.

```json
{
  "evidence_id": "EV-003",
  "metric": "Revenue growth",
  "value": 0.125,
  "unit": "fraction",
  "period": "FY26 vs FY25",
  "source_id": "sales",
  "exact_locator": "S02_Growth!C7",
  "formula_excel": "=C6/C5-1",
  "derived_from": ["EV-001", "EV-002"],
  "grade": "B"
}
```

## Live five-color audit workbook

Use the core workbook builder for `deliverables/<deck>-sources.xlsx` on quantitative reports. Build `00_Executive_Index` for claims, slides, grades and caveats, `01_Source_Registry` for source metadata and verification, and one `S02_<Slug>` … `SNN_<Slug>` sheet per quantitative slide with chart cell references.

| Cell role | Required treatment |
|---|---|
| Raw input | Blue font `#0000FF` with adjacent source ID, locator and authorized excerpt |
| Same-sheet calculation | Black font `#000000` with a live Excel formula |
| Cross-sheet reference | Green font `#008000` with a live link |
| Grade E assumption | Yellow fill `#FFF9C4` and border `#B45309` with the basis |
| Unit, period or methodology | Muted grey font `#64748B` |

Keep years as text and currency in headers. Show zero as a dash, distinguish relative percent changes from percentage-point differences and format multiples explicitly. Fit to one page wide with automatic height and four extra characters for CJK columns.

Run `OFFICECLI_SKIP_UPDATE=1 officecli view <deck>-sources.xlsx issues --json` on the actual file. Block on broken references, division by zero, value errors, formula evaluation failures or clipped displays. Hand off the verified ledger hash, data references, workbook path and open caveats.
