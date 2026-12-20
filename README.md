<div align="center">

# ![oh-my-mbb](docs/assets/oh-my-mbb.webp)

**Build editable strategy decks from data you can trace.**

[![18 chart types](docs/assets/badges/charts.svg)](knowledge/chart-archetypes/catalog.yaml) [![30 frameworks](docs/assets/badges/frameworks.svg)](knowledge/frameworks/index.json) [![5 agent skills](docs/assets/badges/skills.svg)](#agent-skills)

English · [简体中文](README.zh-CN.md) · [Releases](https://github.com/kevin7lou/oh-my-mbb/releases/latest) · [MIT](LICENSE)

[Quick start](#quick-start) · [Example](examples/channel-mix/plan.json) · [Contributors](#contributors)

</div>

Give `mbb` a slide plan and a set of data files. It lays out the charts, places the labels, and produces an editable PowerPoint deck, an offline HTML presentation, and one SVG per slide. Run it locally from the command line or use the five agent skills to plan and review a report.

[![An alluvial chart shows direct sales rising from 20% to 50% of revenue over three fiscal years.](examples/channel-mix/mix.svg)](examples/channel-mix/mix.json)

*From the [channel mix example](examples/channel-mix). Select the chart to inspect its data. All figures are synthetic.*

## Quick start

Use **Python 3.11+** and [uv](https://docs.astral.sh/uv/). From the repository root, run the following commands. The first run installs dependencies. The example needs no API key or PowerPoint installation.

```sh
uv run --project packages/mbb_core --locked mbb compile examples/channel-mix/plan.json -o build/demo
uv run --project packages/mbb_core --locked mbb qa gate1 examples/channel-mix/plan.json --evidence examples/channel-mix/evidence.json
```

Open **`build/demo/deck.html`** in a browser or edit **`build/demo/deck.pptx`** in PowerPoint. The two vector files are in `build/demo/svg/`.

### Where did the growth come from?

Revenue rose by $20 million in FY25. Direct sales brought in an extra $30 million. The other three channels lost $10 million between them.

[![Waterfall showing 100 million in starting sales, a gain of 30 million and declines of 2, 5 and 3 million, ending at 120 million.](examples/channel-mix/bridge.svg)](examples/channel-mix/bridge.json)

Follow the [$30 million claim](examples/channel-mix/plan.json) to `EV-003` in the [evidence ledger](examples/channel-mix/evidence.json), then to the [underlying row](examples/channel-mix/bridge.json). The QA command checks the evidence links and verifies the declared arithmetic. As a quick test, change the formula’s `claimed` total from `120` to `121` in a copy of the plan and rerun the check.

## How it works

[![Architecture diagram showing agent skills, optional data processing, the slide compiler, shared scene graph, PowerPoint and SVG/HTML outputs, and quality checks.](docs/assets/architecture.en.svg)](docs/assets/architecture.en.svg)

*Select the diagram to open the full-size SVG. Dashed arrows indicate data preparation and checks that run separately from compilation.*

| Task | What you control | Where to start |
| --- | --- | --- |
| Frame the decision | Question, audience, working hypothesis, and slide sequence | [Engagement schema](schemas/engagement-state.schema.json) |
| Prepare the data | Source tables, transformations, and formula checks | [Data pipeline](packages/mbb_core/src/mbb_core/etl) · [Excel workbooks](packages/mbb_core/src/mbb_core/workbook) |
| Compose a slide | Chart type, data reference, annotations, and layout | [18 chart types](knowledge/chart-archetypes/catalog.yaml) · [30 framework presets](knowledge/frameworks/index.json) |
| Publish a deck | One shared layout for PPTX, SVG, and HTML | [Compiler](packages/mbb_core/src/mbb_core/compiler.py) · [Four style profiles](packages/mbb_core/src/mbb_core/tokens/profiles.py) |
| Repeat a review | Version a reporting procedure and replay it on a new period | [SOP guide](skills/mbb-sop/SKILL.md) |

PowerPoint output uses editable text and shapes. Supported chart types can also use native PowerPoint charts. Workbook generation is a separate step. For rendered-slide checks, install [OfficeCLI](https://github.com/iOfficeAI/OfficeCLI) separately. The final editorial review belongs to the reviewer.

## Agent skills

The CLI works on its own. In a compatible agent, pick the skill that matches the task.

| Skill | Example request |
| --- | --- |
| [`/mbb`](skills/mbb/SKILL.md) | Which sales channels should receive next quarter’s budget? Build the review deck. |
| [`/mbb-story`](skills/mbb-story/SKILL.md) | Outline the argument and flag claims that still need evidence. |
| [`/mbb-exhibit`](skills/mbb-exhibit/SKILL.md) | Show how each channel contributed to the change in revenue. |
| [`/mbb-sop`](skills/mbb-sop/SKILL.md) | Rerun the approved review on the new quarter and flag any reversed trends. |
| [`/mbb-distill`](skills/mbb-distill/SKILL.md) | Describe the chart structure of a slide I own and test it with synthetic data. |

Preview the installer with `python3 scripts/install_skills.py --dry-run --targets codex`. Remove `--dry-run` to create local symlinks. The installer also accepts `claude` and `antigravity`.

## Contributors

Maintained by [@kevin7lou](https://github.com/kevin7lou) with help from these AI tools.

<table>
  <tr>
    <td align="center" width="100"><a href="https://antigravity.google/"><img src="https://raw.githubusercontent.com/lobehub/lobe-icons/c71762f85b4eb965f369de91a1063cd5cebbd623/packages/static-png/light/antigravity-color.png" width="40" height="40" alt=""><br><strong>Antigravity</strong></a></td>
    <td align="center" width="100"><a href="https://gemini.google.com/"><img src="https://raw.githubusercontent.com/lobehub/lobe-icons/c71762f85b4eb965f369de91a1063cd5cebbd623/packages/static-png/light/gemini-color.png" width="40" height="40" alt=""><br><strong>Gemini</strong></a></td>
    <td align="center" width="100"><a href="https://www.deepseek.com/"><img src="https://raw.githubusercontent.com/lobehub/lobe-icons/c71762f85b4eb965f369de91a1063cd5cebbd623/packages/static-png/light/deepseek-color.png" width="40" height="40" alt=""><br><strong>DeepSeek</strong></a></td>
    <td align="center" width="100"><a href="https://chatgpt.com/"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/lobehub/lobe-icons/c71762f85b4eb965f369de91a1063cd5cebbd623/packages/static-png/dark/openai.png"><img src="https://raw.githubusercontent.com/lobehub/lobe-icons/c71762f85b4eb965f369de91a1063cd5cebbd623/packages/static-png/light/openai.png" width="40" height="40" alt=""></picture><br><strong>ChatGPT</strong></a></td>
    <td align="center" width="100"><a href="https://www.workbuddy.ai/"><img src="https://raw.githubusercontent.com/lobehub/lobe-icons/c71762f85b4eb965f369de91a1063cd5cebbd623/packages/static-png/light/workbuddy-color.png" width="40" height="40" alt=""><br><strong>WorkBuddy</strong></a></td>
    <td align="center" width="100"><a href="https://opencode.ai/"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/lobehub/lobe-icons/c71762f85b4eb965f369de91a1063cd5cebbd623/packages/static-png/dark/opencode.png"><img src="https://raw.githubusercontent.com/lobehub/lobe-icons/c71762f85b4eb965f369de91a1063cd5cebbd623/packages/static-png/light/opencode.png" width="40" height="40" alt=""></picture><br><strong>OpenCode</strong></a></td>
  </tr>
</table>

<sub>Icons by [Lobe Icons](https://github.com/lobehub/lobe-icons) · [MIT](https://github.com/lobehub/lobe-icons/blob/c71762f85b4eb965f369de91a1063cd5cebbd623/LICENSE)</sub>

[![Powered by dsh](https://img.shields.io/badge/powered_by-dsh-4D6BFE?style=flat-square&logo=deepseek&logoColor=white)](https://github.com/deepseek-ai/deepseek-harness)

Contributions are welcome. For a rendering issue, include a minimal plan, synthetic data, and the output you expected. Keep client files, credentials, and private workspaces out of submissions.

## License

The original code and documentation are available under the [MIT License](LICENSE). See [third-party notices](THIRD_PARTY_NOTICES.md) for acknowledgments and separate terms.
