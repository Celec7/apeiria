# 运行时数据

读者：访问、记忆、检索、提醒和权限维护者。范围：`access`、`memory`、`retrieval`、`reminders`、`superusers`。这些能力共享数据库和消息事实，但各自拥有状态与失败语义。

## access

`Access` 持久化插件响应策略，不替代 NoneBot 原生权限：

- `Policy` 由 `Rule`、`Scope`、`Context` 组成；`Snapshot` 带 revision，保存时拒绝过期草稿。
- `decide()` 返回 allow、deny、paused、default 或 unresolved；hooks 只拒绝 `allowed=False` 的决定，不拥有持久化。
- 规则在 NoneBot 原生权限通过后应用，只增加额外限制；没有匹配规则时返回 default allow，但不绕过原生权限。

## memory

`Memories` 拥有记忆策略、持久化、检索和擦除：

| 协作者 | 状态或责任 |
| --- | --- |
| `MemoryAccess` | 来源授权、主体、受众、可见范围 |
| `MemoryRecords` | 写事务、版本链、证据、墓碑、审计和擦除 |
| `MemoryIndex` | 词法投影和可选嵌入向量 |
| `MemoryRecall` | 硬过滤、BM25、语义打分和 token 预算打包 |
| `MemoryMaintenance` | 按会话推进维护与重建 |

- 写入意图区分 create、supersede、retract、archive；旧版本保留为 superseded 或 retracted，不原地覆盖。
- 证据引用已提交消息；擦除写入墓碑与审计，重复擦除保持幂等。
- 自动召回先过滤不可见来源，再在预算内打包；嵌入不可用时回退到词法结果并报告降级。
- 记忆只依赖 `MemoryMessageFacts` 的窄读取，不继承通用消息服务。

## retrieval

`Retrieval` 维护可重建的会话索引：

- `KeywordIndex` 和 `VectorIndex` 是私有协作者；`Search` 只返回仍然有效、未被撤回或清理的来源。
- 同步按消息游标和撤回游标分批推进；索引状态记录进度，数据库始终是事实源。
- 搜索支持词法、语义和重排组合；重排不可用时返回已排序候选并标记降级。
- 统计和锚点只读索引与消息事实，不写业务状态。
- 分词器来自 `apeiria.text`，记忆和检索共享纯函数，不形成能力依赖。

## reminders

`Reminders` 拥有固定提醒的持久 claim、投递和结算：

- 只能由当前会话中的人类消息创建；文本、创建者和会话参与身份校验。
- 到期时间有未来上限；任务按 occurrence 持久化，进程重启后重新读取。
- worker 先 claim 再通过 Messaging `Sender` 投递；成功、失败和未知结果分别结算，不盲目重发。
- 列表和取消只返回当前创建者在当前会话可见的任务。

## superusers

- 授权主体是 `platform:subject` 全限定身份，配置主源为 `nonebot.superusers`。
- `Superusers` 持有可替换的不可变授权快照，`allows()` 做精确匹配；不接受裸数字 ID。
- `Claims` 管理一次性认领口令：短时有效、只显示一次、持久状态可查询/撤销；绑定后写入配置。
- `native.py` 把授权快照桥接到 NoneBot 的 `SuperUser` 检查；特权仍由 Python 代码执行，不依赖 Prompt。

## 失败与恢复

- 策略 revision 冲突时拒绝保存，要求重新读取。
- 记忆擦除先写墓碑和审计；索引重建从数据库重放，不依赖旧索引。
- 检索只返回当前有效来源；撤回、清理或身份不一致的候选被丢弃。
- 提醒投递结果未知时保留 occurrence 状态，由操作者核对，不自动重复发送。
- 提醒调度在原生关闭时按 `harness.shutdown_timeout` 等待；超时取消在途发送，未确认结果仍按 unknown 语义保留。
- 超级用户 CLI 修改只写配置；未运行的应用进程需通过 WebUI 管理或重启后应用。

## 决策

| 决策 | 内容 |
| --- | --- |
| [记忆选择与生命周期](../agents/notes/implemented/2026-11-30-memory.md) | 选择层、证据闸门、可见范围与擦除 |
| [检索与上下文选择](../agents/notes/implemented/2026-11-30-retrieval-and-context.md) | 派生索引、规则切片、WarmSession 与预算 |
| [原生固定提醒](../agents/notes/implemented/2026-11-30-reminders.md) | 独立于 Harness、持久 claim、未知不重放 |

## 变更落点

| 需求 | 位置 |
| --- | --- |
| 访问规则或决策 | `access/service.py`、`access/types.py` |
| 原生 Matcher 边界 | `access/hooks.py` |
| 记忆写入、版本或擦除 | `memory/records.py`、`memory/service.py` |
| 记忆召回与预算 | `memory/recall.py` |
| 记忆索引或嵌入 | `memory/index.py`、`memory/maintenance.py` |
| 历史索引、搜索或统计 | `retrieval/` |
| 提醒 claim、投递或结算 | `reminders/service.py` |
| 超级用户授权或认领 | `superusers/` |
