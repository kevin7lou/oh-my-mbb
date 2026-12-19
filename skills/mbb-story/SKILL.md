---
name: mbb-story
description: Brainstorm a decision question, SCQA, hypothesis tree, competing storylines and a Ghost Deck before data or rendering. Use for /mbb-story, 故事线, 假设树 or 逻辑空稿.
---

# Storyline only

Use [Mindmbb](../mbb/references/01-mindmbb-playbook.md) and the [shared JSON contract](../mbb/SKILL.md). Work offline in the engagement workspace. Stop after Steps 1–2.

1. Record the decision owner, choice, horizon and proposed answer in `01-brief.json` with `entry_mode` set to `mbb-story`. Keep sensitive stakeholder details private.
2. Extract any supplied SOP into `sop-contract.draft.json`. Preserve exact conditions, unresolved definitions and evidence gaps.
3. Compare two or three genuinely different arguments. Pick one on decision relevance, falsifiability and available evidence. Explain what would change the choice.
4. In `03-storyline.json` link sections and slides to hypotheses. Give each page a provisional action title, AST before and after, exhibit intent, data query and disconfirming test. Remove pages with no change in audience understanding.
5. Validate and hash the declarative JSON using `mbb_core.contracts`. Return the title chain, strongest alternative, outstanding tests and artifact paths. Keep untested claims `pending`.

Do not start ETL, compilation, or a review of nonexistent slides. If the user later requests a full deck, pass the validated plan to `/mbb` and apply Checkpoint 1 there.
