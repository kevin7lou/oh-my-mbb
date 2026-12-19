---
name: mbb-sop
description: Ingest an analyst SOP, crystallize approved corrections, replay a recurring report on new data, inspect versions or roll back. Use for /mbb-sop, SOP 固化, 换期重跑 and 版本回退.
---

# SOP management

Apply the [shared contract](../mbb/SKILL.md) and [crystallization and replay rules](../mbb/references/04-critic-and-sop-playbook.md). Work offline with `OFFICECLI_SKIP_UPDATE=1`.
The examples below are skill requests. Map them to local `mbb_core` operations using `mbb sop --help`. Do not assume identical shell flags.

| Request | Action |
|---|---|
| `/mbb-sop ingest process.docx` | Use [Mindmbb](../mbb/references/01-mindmbb-playbook.md) to translate the local document into a four-tuple draft. Preserve ambiguities. Keep it a candidate until verified. |
| `/mbb-sop crystallize monthly-qbr` | Compare approved artifacts and tuning events. Parameterize entity and period, validate the JSON manifest, test and snapshot through `mbb sop`. |
| `/mbb-sop versions monthly-qbr` | Read the local registry. Return active version, parent, scope, status, hash and changes. Leave it unchanged. |
| `/mbb-sop run monthly-qbr --data next.xlsx` | Invoke `mbb sop replay` with the verified version and new source in a fresh `mbb-sop-replay` workspace. Rerun Steps 3–4 without checkpoints. |
| `/mbb-sop rollback monthly-qbr v1.0` | Verify the requested snapshot and fixture, restore its active binding transactionally and report the old and restored hashes. Preserve intervening versions. |

Use declarative JSON handoffs only. Replay runs [Buildmbb](../mbb/references/02-buildmbb-playbook.md) and [Reportmbb](../mbb/references/03-reportmbb-playbook.md) through `mbb etl`, `mbb compile` and `mbb qa`. Recompute conclusions even when the old title sounds plausible.

For recurring business reviews, carry the accepted plan's `fetch_spec` and `metric_bindings` into the SOP contract. The query compares the latest period with the same fiscal interval one year earlier, so annual and quarterly inputs both have a like-for-like comparator. Require a paired row and populated metrics. Rebuild chart slices for the available periods and refresh date ranges, signed annotation labels and comparative prose before compiling the replay.

On a comparable-period sign or rank reversal, record `VERDICT_REVISED`, rebind evidence, both action-title languages, changed data slices and annotation anchors. Preserve the chosen grammar and update any phase-dependent `status_sticker`. Verify the replay's own workbook, PPTX, HTML and real officecli Gate 3 screenshots with `renderer == "officecli"`.

On input drift, missing tools or a failed gate, return a blocked run with the affected field or artifact. Never publish stale results or mutate the active SOP during replay. Release only after independent Gate 4 and a current passing `qa/final-gate.json`. Treat subsequent corrections as Step 8 feedback.
