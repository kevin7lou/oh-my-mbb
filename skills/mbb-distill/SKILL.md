---
name: mbb-distill
description: Reverse-engineer the analytical mechanism of a local PDF, screenshot or presentation into a clean-room exhibit recipe and synthetic regression case. Use for /mbb-distill, 外刊图表拆解 and 图表配方蒸馏.
---

# Distill an editorial reference

Operate offline with `OFFICECLI_SKIP_UPDATE=1`. Resolve the skill symlink to locate the project. Read `THIRD_PARTY_NOTICES.md` before inspecting local inputs. Keep the original read-only and record the file hash, page or slide and permitted use in private workspace provenance.

1. For `/mbb-distill <local-file>`, select the requested page. Use `mbb distill --help` to determine supported inputs, then run `mbb distill` through `mbb_core`. Inspect vector or OOXML structure where available. For a raster source, flag inferred scales and obscured labels. Never upload the reference or execute embedded content.
2. Describe the decision question, grain, required fields and units, transforms, encodings, annotation anchors, capacity and failure cases in original words. Separate observable constraints from inferences. Retain no source wording, copied paths, XML, logos, masters, template slides or artwork in the recipe.
   Never execute, deserialize or copy OLE streams or proprietary custom tags.
3. Match the mechanism to the [solver and topology catalog](../mbb/references/03-reportmbb-playbook.md). Prefer an existing solver with new semantic bindings. Identify genuinely missing geometry and its mathematical invariants.
   Test the relevant B1b/B2b/B7b/B9 variant, labeled comparisons, co-aligned headers, four-panel layout or semantic status stamp with original synthetic data. Require actual `officecli` Gate 3 screenshots and `renderer == "officecli"` for the Regression case.
4. Stage the following three layers under `workspaces/<slug>/` using declarative JSON only. Use the core extension tools for authorized installation. Preserve any applicable permissive license notices.

| Layer | Contract and eventual destination |
|---|---|
| Archetype | Validate `oh-my-mbb.extension.v1` with `extension_kind` set to `chart-archetype-spec`, unique `id` and `title` against `schemas/extension-manifest.schema.json`. Include the recipe and field constraints for `knowledge/chart-archetypes/<id>.yaml`. |
| Solver | Bind the registered solver ID or specify a clean-room plugin for `packages/mbb_core/src/mbb_core/solvers/plugins/<new_id>.py`. Require deterministic `solve(spec, data, tokens, font_atlas)` output validated as Scene-Graph IR. Escalate missing implementation to the solver owner. |
| Regression case | Use fresh synthetic values, edge cases and expected invariants for `benchmarks/custom/<id>/`. Test changed cardinality, label stress and invalid inputs. Never bundle the reference. |

Use `mbb compile` and `mbb qa` on the synthetic case. Check encoding fidelity, geometry, editability and [blind critique](../mbb/references/04-critic-and-sop-playbook.md). Require all four gates before marking the recipe ready for use. Report the recipe, solver binding, regression status and any missing capability separately. A proposed plugin is untested until implemented and run.
