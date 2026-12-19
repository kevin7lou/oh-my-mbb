# Mindmbb · frame the decision and test the argument

Use for intake, SOP translation, story-only work and revised verdicts. Apply the [engagement envelopes](../SKILL.md) in the current workspace. Consult `schemas/engagement-state.schema.json` for exact field names.

## 1. Decision brief and SCQA

Capture `decision_owner`, `decision_question`, `entry_mode`, audience, horizon and any requested style in `01-brief.json`. Keep political or personal constraints in `private/stakeholder_context.json`. Exclude them from public artifacts, workbook, notes and critic inputs.

Write `scqa` as four linked statements.

- `situation` establishes the shared baseline and period.
- `complication` names the change that makes delay costly. Mark unverified premises.
- `question` states a decision the owner can take within the horizon.
- `answer` gives the provisional choice and the condition that would reverse it.

Put the falsifiable claim in `day1_hypothesis`. Decompose it into mutually exclusive branches covering plausible alternatives. Give each branch a test, counterexample and required data. Drop tests that cannot change the choice. Retrieve at most two relevant `knowledge/methods/` cards by triggers and decision jobs, respecting their anti-scenarios.

## 2. Translate an SOP into four independent facets

Read supplied documents and historical decks as evidence about a process. Distinguish stated requirements from patterns seen once. Preserve source locators, exclusions, negations, units, windows and inclusive bounds. Record unresolved business definitions as open questions before dependent calculations.

In `sop-contract.draft.json` set `sop.sop_id` to a lowercase slug, `version` to a string and `parameters` to replaceable inputs such as `period` and `target_entity`. Always include the four objects below.

| Object | Preserve | Test |
|---|---|---|
| `fetch_spec` | Tables, fields, grain, keys, currency, time zone, numerator and denominator | Can the same raw records reproduce the metric? |
| `screening_spec` | Filter order, cohort membership, nulls, ranking ties, anomaly thresholds and grouping | For “exclude n < 30”, reject 29 and retain 30. |
| `visual_paradigm` | Ordered analytical questions, comparison dimensions, chart bindings, profile and brand | Does a changed series count fit the chosen solver? |
| `writing_paradigm` | Audience, action-title form, unit conventions, prohibited terms and spoken cadence | Does the sentence still work on a trend reversal? |

Give Buildmbb the dependencies in execution order. Identify which sources feed each filter, metric and exhibit. Keep volatile data out of reusable rules.

## 3. Choose the argument and build a Ghost Deck

Compare two or three `candidate_storylines_considered` with `id`, `angle`, `pros` and `rejection_or_selection_reason`. Make each involve a different choice or causal explanation. Compare them on the same decision criteria.

Choose `pattern_id` by job. Use `close-the-gap` for a performance gap, `rumelt-kernel` for diagnosis and coordinated action, `investment-pitch` for allocating capital, `houston-problem` for root causes, `action-jackson` for execution, `option-tradeoff` for alternatives or `editorial-briefing` for explaining a development.

Write `governing_thought` and ordered `sections` with unique `section_id`, `title` and `exec_summary_claim`. The action titles alone should form a persuasive chain. Link each `ghost_slides` item to a section. Declare Audience-State Transfer (AST) from the audience's initial belief to the new understanding or decision. Merge or cut pages with identical before and after states.

For a bilingual reading deck, give each title one claim in Chinese and English. Choose each exhibit's unit, comparison window and decision before selecting its grammar. Use `co-aligned-commentary` for an exhibit with an interpretation alongside it, or `multi-chart-2x2` when four distinct views jointly test the question. In a recurring report, record which measured sign or rank would reverse the title and the action it supports.

Example of one provisional ghost slide inside `03-storyline.json`

```json
{
  "slide_id": "s03",
  "section_id": "economics",
  "hypothesis_code": "H2",
  "action_title": "Test whether repeat orders can fund the next rollout",
  "ast_before": "Gross sales appear sufficient to justify expansion.",
  "ast_after": "The rollout depends on repeat-order contribution after incentives.",
  "dummy_exhibit_archetype": "waterfall-bridge",
  "required_data_query": "Bridge repeat sales to contribution by cohort. Reject self-funding if contribution falls below rollout cost.",
  "hypothesis_status": "pending"
}
```

## 4. Commit the plan or revise the verdict

Validate and hash the brief, storyline and applicable SOP draft. Return the title chain, rejected alternatives and decisive unknowns. For `mbb-story` stop here. For `mbb-full` with at least four slides, wait for Checkpoint 1 approval before heavy ETL.

On `VERDICT_REVISED` compare the evidence with the original test. Set `hypothesis_status` to `confirmed`, `revised` or `refuted` as warranted, leaving unresolved claims `pending`. Revise affected titles, AST, section claims and governing thought before handing off new hashes. Keep the contrary evidence visible.
