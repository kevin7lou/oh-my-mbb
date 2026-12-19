# Reportmbb · turn evidence into editable exhibits

Use for Step 4, revisions and replay. Work offline with `OFFICECLI_SKIP_UPDATE=1`. Read the [handoff contract](../SKILL.md), current evidence, selected storyline and verified exhibit slices. Resolve any `VERDICT_REVISED` before writing the deck.

## Emit SemanticSlideSpec

Write `04-slides.json` as `slide-compilation-plan` with an ordered `slides` array. The model owns semantics. `mbb_core` owns geometry, Scene-Graph IR, editable native charts and grouped DrawingML, SVG, offline HTML and notes. Never supply raw coordinates (`x`, `y`, `left`, `top`, `width`, `height`), hand-draw XML, flatten a slide into an image or patch the compiled binary.

- Keep `slide_id` stable. Set `role`, `spatial_grammar`, a judgment-led `action_title` of at most two lines and one to four `exhibits`. Supply `unit_line` with `metric_bold`, `unit` and `period` on analytical pages.
- Each exhibit needs `exhibit_id`, `kind`, `archetype_id` and a resolvable `data_ref`. Bind `focal_keys` to the proof. Choose `quantitative-chart` for measured data or `conceptual-framework` for relationships.
- Add `annotations` only for relevant targets. Use `lineX` or `lineY` for an event or threshold, `rangeX` or `rangeY` for a band, `connector_bridge` for a delta, `point_callout` for a finding and `span_bracket` for a group. Link numeric labels to evidence.
- Bind every numeric token including notes and time periods through `inline_entities`. Preserve raw precision and match formatted text to the ledger. For an explicitly illustrative draft, use `ILLUSTRATIVE` with the visible label `ILLUSTRATIVE — DATA NEEDED`. Never pass illustrations off as observations.
- Write `takeaways` as decision implications. B-05 forbids repeating plotted values or trivial complements. Include `provenance_footer`, grade caveats and `speaker_pitch_30s` with `script` and `transition`.
- If applicable set `status_sticker` to `DRAFT`, `PRELIMINARY`, `ILLUSTRATIVE`, `WORK IN PROGRESS`, `CONFIDENTIAL` or `INTERNAL`. Record synthetic data explicitly in the source line.

### Precision annotations

Use semantic targets supported by the solver's anchor map. Recompute the label and bind its source before compiling.

| `type` | Target and meaning |
|---|---|
| `sloped_cagr_arrow` | `from_key`, `to_key` and elapsed years. Annualize positive endpoint values as `(end/start)^(1/years) − 1`. Adjacent intervals may share a period anchor. |
| `total_diff_arrow` | `from_key` and `to_key` identify whole bars. Distinguish absolute change from change relative to the starting balance. |
| `level_diff_arrow` | Use matching `column:segment` keys for the same cumulative boundary. Express differences between percentage levels in pp. |
| `avg_value_pointer` | Set `axis` and numeric `value`. State the weighting in the unit line or source. The mark combines a reference line with an inward Ø pointer. |
| `axis_break` | Supply `axis`, an affected `key` for a broken bar, and `y_ratio`. Disclose the discontinuity on the slide. Check the intact marks and the broken-scale note at Gate 2. |

Example T8 entity for the [Buildmbb evidence example](02-buildmbb-playbook.md)

```json
{"entity_type":"ratio_value","raw_value":0.125,"formatted_text":"12.5%","assessment":"focal","evidence_id":"EV-003"}
```

## Choose a profile and spatial grammar

Set `brief.style_profile` and `aspect_ratio`. Use `mbb-economist-hybrid` by default for 16:9 reading decks, `mbb-classic` for 16:9 board decisions with direct labels, `economist-editorial` for editorial headlines and 16:9, 4:3 or 1:1 cards, and `monochrome-minimal` for 16:9 monochrome hierarchy with one optional focal accent.

Pass a requested `#RRGGBB` as `brand_seed_hex` (CLI `--brand-color` when supported). Use the Oklch engine's seven-stop scale, contrast-selected text (at least 4.5:1), muted context and distinct signed variance colors. Keep a single high-chroma focus. Use validated theme manifests and respect client master exclusion zones.

| `spatial_grammar` | Use |
|---|---|
| `full-exhibit` | One dominant comparison |
| `y-synced-table` | Companion metrics aligned with chart rows |
| `x-synced-strip` | Indicators aligned below periods |
| `small-multiples` | Comparable facets on consistent scales |
| `numbered-takeaway-rail` | Distinct implications linked to marked evidence |
| `co-aligned-commentary` | Main exhibit and commentary share a header baseline. Use the rail to explain a cause, uncertainty or decision. |
| `multi-chart-2x2` | Provide exactly four data-bound exhibits in reading order, each with a meaningful short heading and explicit units. |

## Route by question and data shape

Use the full registered name in `archetype_id`. Check the local registry and `knowledge/chart-archetypes/catalog.yaml` for constraints. A missing solver is a capability gap. Do not approximate it by inventing observations.

| ID | Quantitative solver | Selection and integrity check |
|---|---|---|
| A1 | `rank-bump-cards` | Rank trajectories over 3–5 periods. Preserve ties and entrants. |
| A2 | `bubble-4d-matrix` | Two continuous measures, positive size and maturity tier. Scale area to size. |
| A3 | `rounded-tile-heatmap` | Categorical cross-tab with reconciled marginal totals. |
| A4 | `grouped-hairline-lollipop` | Dense cohort comparisons against a declared group mean. |
| A5 | `stacked-alluvial-flow` | Mix changes across 2–4 periods. Reconcile shares and distinguish mix from observed transfers. |
| A6 | `nested-area-multiplier` | Large positive ratios. Use common area scaling and disclose any visibility clamp. |
| B1 | `waterfall-bridge` | Opening balance plus signed drivers equals closing balance. |
| B2 | `marimekko` | Segment width represents size and height represents within-segment share. |
| B3 | `dumbbell-gap` | Two paired observations per category on one scale. |
| B4 | `bar-table-combo` | Single-period ranking with row-aligned companion metrics. |
| B5 | `economist-line-band` | Time series of eight or more periods with marked forecast or event windows. |
| B6 | `cost-curve` | Sort unit costs, weight widths by volume and retain negative savings. |
| B7 | `diverging-bar` | Bidirectional responses around zero with explicit neutral treatment. |
| B8 | `quant-driver-tree` | Check every operator and child contribution against the root metric. |
| B1b | `segmented-waterfall` | Split start, signed movements, subtotals and end into named additive components. Verify each pillar and the overall bridge. |
| B2b | `unit-mekko` | Positive volume controls width, signed unit economics controls height. Keep the zero baseline and weighted mean. |
| B7b | `butterfly-tornado` | Put paired measures on opposite sides of the same entity row. Disclose both denominators and units. |
| B9 | `consulting-gantt` | Supply calendar bounds, dated tasks, owners, decision milestones and quarter-step status. Keep proposed dates distinct from actual progress. |

For a concept, load an applicable `knowledge/frameworks/` preset validated against `schemas/extension-manifest.schema.json`. Bind semantic slots, capacity and focal rule. Use the preset ID for the exhibit and the following topology in `framework_spec.topology_id`.

| ID | Topology | Use |
|---|---|---|
| F1 | `temple-house` | Strategy pillars, foundations and objective |
| F2 | `matrix-grid` | Two qualitative dimensions and a focal quadrant |
| F3 | `cyclic-flywheel` | Directed feedback loop with a closing link |
| F4 | `hub-and-network` | Platform, forces or ecosystem relationships |
| F5 | `stage-chain-chevron` | Ordered stages, swimlanes or gates |
| F6 | `cascade-tree` | Qualitative issue or objective decomposition |
| F7 | `comparison-scorecard` | Criteria-by-option comparisons with explicit rating basis |
| F8 | `structured-bento-canvas` | Multi-zone business model or executive overview |

## Compile and verify

Each exhibit names its input file with a relative `data_ref`. In a fresh run workspace, write each referenced value as UTF-8 JSON under that path. A framework input supplies its registered `preset_id` and the `content.slots` for this case. For example, `datasets["data/B2b.json"]` becomes `RUN/data/B2b.json`. Verify every reference resolves, then run `mbb compile --input PLAN --base-dir RUN --out-dir OUTPUT`. Recreate the slices from current evidence on replay. For each declared `render_variants` entry, compile with its `--profile`, `--aspect-ratio` and optional `--brand-color` into a separate output directory.

1. Validate the JSON envelope and cross-check slide IDs, data references, evidence bindings and requested profile. Use `mbb compile --help` and `mbb qa --help` to resolve actual local argument forms.
2. Invoke `mbb compile` on the workspace plan and data. Require shared IR for editable `deliverables/deck.pptx`, SVG and `deck.html`. Check output existence, notes and the quantitative workbook. Recompile only affected slide hashes after a patch.
3. Run `mbb qa` on this build. Require the [four-gate protocol](04-critic-and-sop-playbook.md) including independent PartnerCritic. An exit code or attractive preview alone cannot certify release. Report missing capabilities or unresolved findings and withhold final delivery until the current gate file passes.
4. Verify real `officecli view <deck.pptx> screenshot` page renders and contact sheet. Require `renderer == "officecli"`, editable native A4/B5 chart parts when requested, and zero text loss in both languages. On a bilingual reading deck, reconcile every takeaway with its visible slide text, including table and four-panel pages. Regression testing also checks the open lines, arrowheads, stepped skyline and wedge indicators in the vector outputs.
