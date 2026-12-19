---
name: mbb
description: Run an evidence-backed strategy engagement from a business brief or analyst SOP through an editable consulting deck, audit workbook and review. Use for /mbb, 战略咨询, 经营分析报告 or a full Ghost Deck to delivery workflow.
---

# oh-my-mbb

Resolve this file's symlinks. The parent of `skills/` is the project root.
Use a separate `workspaces/<slug>/` per engagement. Keep inputs read-only and execution offline.
Set `OFFICECLI_SKIP_UPDATE=1`. Read `THIRD_PARTY_NOTICES.md` before accessing local inputs.

## Route the request

| Intent | Skill | `brief.entry_mode` | Boundary |
|---|---|---|---|
| Decision or full report | `/mbb` | `mbb-full` | Steps 1–5, offer 6 after sign-off |
| One to three ready exhibits | [mbb-exhibit](../mbb-exhibit/SKILL.md) | `mbb-exhibit` | Step 4, no checkpoints |
| Brainstorm the argument | [mbb-story](../mbb-story/SKILL.md) | `mbb-story` | Steps 1–2 only |
| Reuse an approved process | [mbb-sop](../mbb-sop/SKILL.md) | `mbb-sop-replay` | Steps 7–8, also supports ingestion and rollback |

For reference analysis use [mbb-distill](../mbb-distill/SKILL.md) separately. It creates a recipe, never a fifth entry mode.

## Handoff contract

Agents exchange **declarative JSON only**. Use `mbb_core.contracts.validate(obj, "engagement-state")`
and `merkle_sha256(obj)` for each handoff. Check the receiving hash, kind, payload and cross-file IDs.
Follow `schemas/engagement-state.schema.json`. Set `schema_version` to `oh-my-mbb.engagement.v1`.

| Workspace file | `artifact_kind` | Payload key |
|---|---|---|
| `01-brief.json` | `decision-brief` | `brief` |
| `02-evidence.json` | `evidence-ledger` | `evidence` |
| `03-storyline.json` | `storyline-ghost-deck` | `storyline` |
| `04-slides.json` | `slide-compilation-plan` | `slides` |
| `sop-contract.draft.json` | `sop-contract` | `sop` |
| `qa/critique.json` | `critique-report` | `critique` |

Use the local `mbb_core` CLI. Check `mbb --help` and the active subcommand's `--help` for workspace and input arguments.
If a required command or gate is unavailable, return the last validated artifact and the blocker.
Never hand-code coordinates, author one-off presentation scripts, rasterize a deck or suppress QA failures.

## Triad and eight-step SOP flywheel

Load only the active Tier-1 playbook. Retrieve at most two relevant knowledge cards per stage.

1. **Intake.** Capture the decision, audience, horizon, SOP and local inputs. Isolate sensitive context in `private/stakeholder_context.json`.
2. **[Mindmbb](references/01-mindmbb-playbook.md).** Produce the brief, SOP four-tuple and SCQA Ghost Deck.
   At Checkpoint 1 obtain approval of the logic before heavy work on full decks of four or more slides.
3. **[Buildmbb](references/02-buildmbb-playbook.md).** Run `mbb etl`, verify evidence and build the live workbook.
   Route `VERDICT_REVISED` to Mindmbb before compilation.
4. **[Reportmbb](references/03-reportmbb-playbook.md).** Compile `04-slides.json` directly through `mbb compile` and run `mbb qa`.
   Select from seven spatial grammars, including `co-aligned-commentary` and `multi-chart-2x2`. Declare any `status_sticker` in the slide spec.
   For a component bridge, signed unit economics, paired measures or dated tasks, use B1b `segmented-waterfall`, B2b `unit-mekko`, B7b `butterfly-tornado` or B9 `consulting-gantt`.
   Bind `sloped_cagr_arrow`, `total_diff_arrow`, `level_diff_arrow`, `avg_value_pointer` and `axis_break` to the relevant data or scale. The playbook defines their anchors. Keep all layout geometry in the compiler.
   Gate 3 requires real `officecli view <deck.pptx> screenshot` renders and `renderer == "officecli"` in the current QA report.
   Use a fresh, isolated [PartnerCritic](references/04-critic-and-sop-playbook.md) for Gate 4. Allow at most two repair rounds.
   Release only when all four gates pass and current `qa/final-gate.json` has `passed == true`.
5. **Co-tune.** Log before, feedback and diff in `tuning-log.jsonl`. Rebuild affected dependencies and repeat QA.
   Checkpoint 2 is human sign-off on the current revision. Offer SOP reuse.
6. **Crystallize on request.** Reportmbb and Buildmbb use `mbb sop` to snapshot approved deltas and replay fixtures.
7. **Replay.** Use `mbb sop replay` with comparable periods. Recompute sign and rank, issue `VERDICT_REVISED` on reversal, update both languages and rerun all four gates.
8. **Review.** Scope feedback, version verified rules and retain the prior snapshot for rollback. See the [SOP playbook](references/04-critic-and-sop-playbook.md).
