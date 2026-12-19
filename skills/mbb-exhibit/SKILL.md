---
name: mbb-exhibit
description: Compile a ready table, chart, diagram or framework into one to three editable slides or a square editorial card. Use for /mbb-exhibit, 单图快出, 框架图 and 1:1 图卡.
---

# Single exhibit

Follow the [shared contract](../mbb/SKILL.md) from the resolved skill directory. Run Step 4 directly, offline with `OFFICECLI_SKIP_UPDATE=1`. No planning or approval checkpoints.

1. Set `brief.entry_mode` to `mbb-exhibit`. Capture the comparison, audience, units, period and desired output. Reuse validated inputs where available.
2. For supplied numbers, register sources and T8 evidence in `02-evidence.json`. Check sums, units and denominators using [Buildmbb](../mbb/references/02-buildmbb-playbook.md). If joins or new calculations are needed, first run `mbb etl` for the affected data. Never invent observations to fit a solver.
3. For a framework, bind named nodes and relationships to a local preset, check its capacity and supply a JSON `data_ref`. For a chart, choose by data shape. For example, paired gaps use `dumbbell-gap` and a reconciled bridge uses `waterfall-bridge`.
4. Follow [Reportmbb](../mbb/references/03-reportmbb-playbook.md) to emit declarative `04-slides.json`. Give each slide one finding and one focal comparison. Use `economist-editorial` for a square card.
   Choose `segmented-waterfall` for a component bridge, `unit-mekko` for signed unit economics, `butterfly-tornado` for paired measures or `consulting-gantt` for dated decisions. Bind comparison arrows, Ø references and scale-break notes to measured keys. Use `co-aligned-commentary` for a decision rail or `multi-chart-2x2` for four complementary panels. Declare the applicable `status_sticker`.
5. Invoke `mbb_core` through `mbb compile` and `mbb qa` with the local CLI's documented arguments. Require [isolated Gate 4](../mbb/references/04-critic-and-sop-playbook.md) even for one page. Never substitute a custom renderer.
   Gate 3 must rasterize the delivered PPTX with real `officecli view <deck.pptx> screenshot`. Confirm `renderer == "officecli"` before review.

Return requested editable/vector outputs, quantitative provenance and the current `qa/final-gate.json` only on a four-gate pass. If blocked, identify the missing input or failed check and keep renders provisional.
