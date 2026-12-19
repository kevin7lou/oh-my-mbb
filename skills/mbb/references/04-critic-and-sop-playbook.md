# PartnerCritic and SOP operations

The orchestrator reads this playbook. Transmit only the neutral Gate 4 rubric, response contract and permitted inputs to a new judge. Keep the tuning history and SOP instructions outside the judge's context.

## Step 4 · four conjunctive gates

Run `mbb qa` locally with `OFFICECLI_SKIP_UPDATE=1`. Tie results to the exact build. A changed plan, data slice, profile or output invalidates affected verdicts.

1. **Evidence and copy.** Require T8 links or visibly marked illustrations, independent recomputation within stated rounding tolerance, correct units, a judgment-led title of at most two lines, no prompt leakage and no B-05 repetition of chart values or trivial remainders.
2. **Geometry.** Check FontAtlas clipping, collisions, bilingual runs, peer font sizes, the 20×20 occupancy grid and all 25 style checks. Require zero baselines for bars, area-proportional marks and Lie Factor within [0.98, 1.02]. Never whitelist a defect.
3. **Binary.** Run `OFFICECLI_SKIP_UPDATE=1 officecli view <deck.pptx> screenshot` on the compiled PPTX for individual pages and the four-column contact sheet. Require current evidence of `renderer == "officecli"`, validation, zero issues and complete text survival in presentation order. A failed screenshot blocks Golden acceptance. A Pillow fallback in diagnostic CI cannot satisfy this gate.
4. **Independent review.** Use the protocol below only after Gates 1–3 succeed. If local isolated vision review is unavailable, mark review blocked. Never let an author self-certify, infer a pass or substitute mechanical lints.

### Blank-context PartnerCritic rubric

For each cycle start a fresh, unanchored local visual judge with no inherited thread or workspace browsing. Its only case inputs are the actual 200 dpi slide PNGs, their PNG contact sheet and `02-evidence.json`. Exclude authoring chat, prompts, brief, storyline, specs, QA logs, prior critiques, desired answer and tuning history. Give slide IDs by image filename.

Inspect each slide and the whole set. Score each key `PASS` or `FAIL`. Every dimension must pass independently.

| `dimension_verdicts` key | Question |
|---|---|
| `glance_focal_3s` | Within three seconds, does one focal mark establish the title's claim? |
| `figure_ground_restraint` | Do context and totals recede enough for the proof to stand out? |
| `spatial_co_alignment` | Do tables, strips, badges and leaders align with the intended marks? |
| `bilingual_typography` | Are numerals, CJK and Latin readable, with balanced breaks and clear hierarchy? |
| `so_what_non_redundant` | Do sidebars explain drivers or choices beyond the chart and its obvious arithmetic? |
| `deck_rhythm` | Does the contact sheet show a coherent identity and appropriate variation? On a single page check its overall balance. |

Return a `critique-report` JSON envelope with `schema_version` set to `oh-my-mbb.engagement.v1`. Its `critique` contains `isolated_blank_context: true` only for actual isolation, `cycle` (1–3), boolean `passed`, all six `dimension_verdicts` and `findings`. A failure requires a specific finding with `slide_id`, `signal`, `owner`, `defect` and `prescribed_fix`. Use an empty findings array only for a clean pass.

### Orchestrator after each review

Validate `qa/critique.json` using `mbb_core.contracts` and check the six verdicts against the boolean. Route `CRITIQUE_REVISE_COPY` to Mindmbb for reasoning or Buildmbb for evidence, `VERDICT_REVISED` to Mindmbb after recomputation and `CRITIQUE_REVISE_LAYOUT` to Reportmbb. Fix the underlying error and rebuild dirty slides, refresh the contact sheet, rerun Gates 1–3 and obtain fresh Gate 4 review.

Allow the initial assessment plus at most two repair rounds. If cycle 3 still fails, stop and report outstanding findings. Release only when `qa/final-gate.json` exists for this revision, `passed == true` and all four gates agree. Never hand-edit the verdict.

## Step 5 · capture the correction

Append `before`, verbatim `user_feedback` and `after_diff` with affected slide IDs and artifact hashes to `tuning-log.jsonl`. Route metric or cohort corrections through ETL before revising prose. For `quieter`, `denser`, `distill`, `sharper-title` or `restyle`, change the smallest relevant semantic scope. Rerun QA. Capture human sign-off at Checkpoint 2 separately from machine approval.

## Step 6 · crystallize approved deltas

1. On request compare the original draft, tuning log and accepted final. Separate invariant rules from `{{period}}`, `{{target_entity}}`, paths, current values and conclusions. Assign each delta to `fetch_spec`, `screening_spec`, `visual_paradigm` or `writing_paradigm`. Preserve comparison operators, exclusions and order of operations.
2. Default to `sop:<id>`. Widen to `domain:<industry>` only with support. Require a verbatim user quote for `global-user-taste` entries in `~/.mbb-local/taste-ledger.jsonl`. Keep one-off changes `candidate`. Promote on explicit sign-off or corroboration across at least two runs. Mark displaced rules `superseded` without altering earlier snapshots.
3. Invoke `mbb sop` with the locally supported operation. Validate `oh-my-mbb.extension.v1`, `extension_kind` of `crystallized-sop-skill`, ID, title and version against `schemas/extension-manifest.schema.json`. In `crystallized_sop_spec` verify `epistemic_status`, `scope`, `etl_entrypoint`, `screening_rules_path`, `slide_template_path`, writing rules and parent version.
4. Have the core stage the atomic skill, deterministic pipeline, rules, semantic template and regression fixtures. Test threshold boundaries and a reversed trend. Verify file hashes and referenced paths before activating an immutable content-addressed version in `knowledge/sops/<id>/<version>/`. Keep the old active version intact on failure.

## Step 7 · zero-touch SOP replay

Resolve the verified version and hash once. Use a fresh workspace with `entry_mode` set to `mbb-sop-replay`. Bind the new source, entity and period. Check required fields, units and cohort coverage before running `mbb etl`. Fail closed on drift with an actionable discrepancy and no interactive checkpoint.

Run `mbb sop replay`. Regenerate the evidence ledger, workbook, anomalies and comparisons from the incoming CSV. Compare the revenue-growth sign, gross-margin movement and segment revenue ranks with the prior decision. For a reversal, retain the old and new figures and emit `VERDICT_REVISED` with its slide and evidence IDs. Verify the new T8 values, both language versions of the title, and the allocation decision against the result. Rebind affected exhibits and annotations. Run `mbb compile`, `mbb qa` and fresh isolated Gate 4. Record the version, input hashes, PPTX, workbook, HTML and final gate.

## Step 8 · feedback and rollback

Treat post-run corrections as new scoped deltas. Test the proposed child version against the prior fixture and new case. Switch the active binding transactionally only after successful verification. On `/mbb-sop rollback <id> <version>` use `mbb sop` to verify snapshot integrity, restore the selected version, rerun its fixture and confirm the active hash. Preserve later snapshots and unrelated preference scopes.
