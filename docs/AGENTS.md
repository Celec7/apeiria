# 文档维护

根 [`AGENTS.md`](../AGENTS.md) 是工程契约；本文件只规定文档与决策记录的写法。

## 权威与分层

| 文档 | 读者 | 内容 |
| --- | --- | --- |
| [`README.md`](../README.md) | 操作者 | 快速开始与入口 |
| [`docs/README.md`](README.md) | 所有读者 | 读者路径、文档地图、界面地图 |
| [`docs/architecture/`](architecture/README.md) | 维护者 | 当前结构、owner、边界、落点 |
| [`docs/guides/operations.md`](guides/operations.md) | 运维者、扩展作者 | 任务步骤、确认、故障与回滚 |
| `docs/agents/notes/implemented/` | 维护者 | 已确认的设计意图与验证结果 |
| `docs/agents/notes/archived/` | 维护者 | 已冻结的历史决策快照 |
| `docs/agents/notes/proposed/` | 讨论者 | 待实现提案 |
| `docs/agents/notes/rejected/` | 维护者 | 已否决方案及理由 |
| `docs/agents/notes/local/` | 本地工作 | 未提交计划与调研 |
| 子项目 README | 对应开发者 | 局部命令与结构 |

行为事实以 HEAD 源码、迁移和 schema 为准；设计意图以已确认需求和 implemented ADR 为准。正式文档是二者的投影；冲突视为缺陷，同一提交修正代码或 ADR。

## 写作原则

1. 一个事实只有一个权威位置。其他文档链接，不复制。
2. 写不变量、输入输出、恢复与安全边界；不手工维护完整文件树和参数表。
3. 只描述当前 HEAD，不写“最近”“现在”“旧版”等变更日记。
4. 删除优先。没有独立读者或独立更新触发器的页面直接删除，不保留空壳页和转发页。
5. 命令可复制执行；相对链接可解析；引用路径必须存在。
6. 中文叙述，英文标识符；统一使用 owner、capability、extension、adapter、FQID 等术语。
7. 同一信息只出现一次；标题下直接写内容，不写解释性副标题或功能介绍。
8. 流程、状态和依赖用 Mermaid；数据比较用表格；路径与命令用代码块。
9. 只写事实、约束与操作，不写营销文案、设计理由或读者教育。
10. 文档与代码同提交；行为或公共契约变化同步更新对应文档和 ADR。

## 指南

- 面向运维者的指南先写适用场景和完成结果，再写步骤。
- 一步一个动作；使用真实 UI 标签和 `区域 → 页面`，不造同义词。
- 必须有确认成功、常见问题和回滚。
- 默认无截图；文字无法表达时才用示意图，且不把截图当作事实源。
- 完整字段和参数链接到 schema 或 `--help`，不手抄。
- 开发者指南可以使用最小示例、接口和验证，但不写内部实现史。
- 界面地图只维护在 `docs/README.md`，并由 `scripts/check_docs.py` 对照 `webui/src/app/navigation.ts`。

## ADR

- `proposed/`：讨论中的正式提案；保留开放问题、风险与验收条件。
- `implemented/`：已交付的现行权威决策。文件名 `YYYY-MM-DD-<domain>-<topic>.md`，一篇只写一个有独立变化原因的决策。
- 每篇 `implemented/` 必含 `## Problem`、`## Decision`、`## Alternatives considered`、`## Consequences`、`## Verification`、`## Conditions to reconsider`。
- ADR 只写决策因果、备选、负保证和重评条件；当前结构、文件树、端点清单、schema、迁移步骤和单个测试文件名归架构文档、源码、指南或 `tests/README.md`。
- `archived/`：需要长期保留的历史快照；正文冻结，只修正链接。完全被吸收且不再指导当前工作的记录可直接删除，git 历史即归档。
- `rejected/`：已否决方案及理由。
- 被取代的 ADR 用新 ADR 记录并互相标注，不把历史结论改写成当前状态；仍有现行条款的记录保留并标注局部取代者。
- 使用 ADR 技能的 `check_adr.py` 校验结构与生命周期；`scripts/check_docs.py` 校验链接与锚点。
- 当前文档不引用 local notes。

## Local

- 位于 `docs/agents/notes/local/`，由 `.gitignore` 忽略。
- 只放未提交任务计划（work）与调研速记（research）。
- 文件开头声明关联 ADR。
- 保持极简任务清单与阻塞状态，不记思维链流水账。
- 关联 ADR 晋升为 implemented 并经用户确认后，删除对应 work 记录。

## 验证

改文档后运行：

```sh
git diff --check
python3 scripts/check_docs.py
```

并核对相对链接、标题锚点、引用路径和界面地图。破坏链接的批量修复单独进行，不与正文改动混在同一提交。
