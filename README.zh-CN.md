<div align="center">

# ![oh-my-mbb](docs/assets/oh-my-mbb.webp)

**让策略报告里的数字有据可查，图表在 PowerPoint 里可编辑。**

[![18 种图表](docs/assets/badges/charts.svg)](knowledge/chart-archetypes/catalog.yaml) [![30 个框架](docs/assets/badges/frameworks.svg)](knowledge/frameworks/index.json) [![5 个智能体技能](docs/assets/badges/skills.svg)](#智能体技能)

[English](README.md) · 简体中文 · [最新版本](https://github.com/kevin7lou/oh-my-mbb/releases/latest) · [MIT](LICENSE)

[快速开始](#快速开始) · [示例](examples/channel-mix/plan.json) · [贡献者](#贡献者)

</div>

把每页的结论、图表类型和数据文件交给 `mbb`，它会计算布局、放置标注，同时生成可编辑的 PowerPoint、离线 HTML 和逐页 SVG。你可以直接在本地运行命令，也可以用五个智能体技能来梳理思路、制作图表和复核报告。

[![收入结构变化图，直销收入占比在三个财年间从 20% 增至 50%。](examples/channel-mix/mix.svg)](examples/channel-mix/mix.json)

*图表来自[渠道收入示例](examples/channel-mix)。点击图片可查看底层数据。所有数字均为虚构。*

## 快速开始

准备好 **Python 3.11+** 和 [uv](https://docs.astral.sh/uv/)，在仓库根目录运行以下命令。首次运行会安装依赖。示例无需 API 密钥，也无需安装 PowerPoint。

```sh
uv run --project packages/mbb_core --locked mbb compile examples/channel-mix/plan.json -o build/demo
uv run --project packages/mbb_core --locked mbb qa gate1 examples/channel-mix/plan.json --evidence examples/channel-mix/evidence.json
```

用浏览器打开 **`build/demo/deck.html`** 查看报告，或在 PowerPoint 里编辑 **`build/demo/deck.pptx`**。两页矢量图位于 `build/demo/svg/`。

### 增长来自哪里？

2025 财年，收入增加了 2,000 万美元。拆开来看，直销多卖了 3,000 万美元，另外三个渠道合计少卖了 1,000 万美元。

[![瀑布图，期初收入为 1 亿美元，直销增加 3,000 万美元，其他三个渠道分别减少 200 万、500 万和 300 万美元，期末为 1.2 亿美元。](examples/channel-mix/bridge.svg)](examples/channel-mix/bridge.json)

要核对这笔 3,000 万美元的增量，可以从[页面标题](examples/channel-mix/plan.json)找到证据编号 `EV-003`，再从[证据表](examples/channel-mix/evidence.json)追到[数据行](examples/channel-mix/bridge.json)。上面的质检命令会核对证据关联，并复算已声明的公式。试着复制一份页面计划，把公式里的 `claimed` 从 `120` 改成 `121`，再对副本跑一次质检，就能看到它如何报错。

## 工作原理

[![技术架构图，展示智能体技能、按需数据处理、页面编译器、共享页面模型、PowerPoint 与 SVG/HTML 输出以及质量检查。](docs/assets/architecture.zh-CN.svg)](docs/assets/architecture.zh-CN.svg)

*点击图片可查看原始 SVG。虚线表示独立于编译流程执行的数据准备与质量检查。*

| 任务 | 你可以控制的内容 | 入口 |
| --- | --- | --- |
| 界定决策 | 业务问题、听众、待验证的假设和页面顺序 | [项目数据结构](schemas/engagement-state.schema.json) |
| 准备数据 | 来源表、数据转换和公式复算 | [数据处理](packages/mbb_core/src/mbb_core/etl) · [Excel 工作簿](packages/mbb_core/src/mbb_core/workbook) |
| 组织单页 | 图表类型、数据引用、标注和版式 | [18 种图表](knowledge/chart-archetypes/catalog.yaml) · [30 个框架预设](knowledge/frameworks/index.json) |
| 输出报告 | PPTX、SVG 和 HTML 共用一套布局 | [编译器](packages/mbb_core/src/mbb_core/compiler.py) · [四种视觉风格](packages/mbb_core/src/mbb_core/tokens/profiles.py) |
| 定期复盘 | 保存经确认的报告流程，换期重跑 | [SOP 指南](skills/mbb-sop/SKILL.md) |

PowerPoint 中的文字和形状可以编辑，部分图表还支持 PowerPoint 原生图表。Excel 工作簿需要单独生成。检查实际渲染效果需要另行安装 [OfficeCLI](https://github.com/iOfficeAI/OfficeCLI)。最终结论和表达仍需审阅者把关。

## 智能体技能

命令行工具可单独运行。使用支持技能的智能体时，可以按任务选择入口。

| 技能 | 示例请求 |
| --- | --- |
| [`/mbb`](skills/mbb/SKILL.md) | 下季度预算该投向哪些渠道？请做一份经营复盘报告。 |
| [`/mbb-story`](skills/mbb-story/SKILL.md) | 先列出论证思路，标出还缺证据的判断。 |
| [`/mbb-exhibit`](skills/mbb-exhibit/SKILL.md) | 用一张图解释各个渠道对收入变化的贡献。 |
| [`/mbb-sop`](skills/mbb-sop/SKILL.md) | 沿用上季度确认的流程，换入新数据，标出趋势反转的指标。 |
| [`/mbb-distill`](skills/mbb-distill/SKILL.md) | 分析一页我有权使用的图表，用虚构数据验证能否复用这个结构。 |

运行 `python3 scripts/install_skills.py --dry-run --targets codex` 预览安装计划。去掉 `--dry-run` 后才会创建本地符号链接。安装目标也可以设为 `claude` 或 `antigravity`。

## 贡献者

项目由 [@kevin7lou](https://github.com/kevin7lou) 维护。感谢以下 AI 工具提供协助。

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

<sub>图标来自 [Lobe Icons](https://github.com/lobehub/lobe-icons) · [MIT 许可](https://github.com/lobehub/lobe-icons/blob/c71762f85b4eb965f369de91a1063cd5cebbd623/LICENSE)</sub>

[![Powered by dsh](https://img.shields.io/badge/powered_by-dsh-4D6BFE?style=flat-square&logo=deepseek&logoColor=white)](https://github.com/deepseek-ai/deepseek-harness)

欢迎参与改进。反馈渲染问题时，请附上能复现问题的最小页面计划、虚构数据和预期效果。请勿提交客户材料、访问凭据或私人工作区。

## 许可协议

本项目的原创代码和文档采用 [MIT 许可证](LICENSE)。相关项目的署名和许可信息见[第三方声明](THIRD_PARTY_NOTICES.md)。
