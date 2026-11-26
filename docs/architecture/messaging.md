# Messaging

读者：消息与适配器维护者。范围：消息事实、会话与成员、附件、发送、原生 NoneBot 边界和协议适配。Messaging 不决定 Agent 是否回复。

## 事实模型

| 值 | 含义 |
| --- | --- |
| `ChannelKey` / `Channel` | 平台、Bot、场景类型、目标与父级；`Channel` 带数据库 id 和最后序号 |
| `ChannelProfile` / `IdentityProfile` | 与稳定身份分开的可变展示名称、头像、来源和刷新时间 |
| `Identity` | 平台内的用户、Bot、群、频道或未知目标 |
| `Origin` | 内容来源：human、plugin、ai、system、unknown；与发送账号分离 |
| `Segment` | 保留平台消息片段的有界 JSON，不抓取附件内容 |
| `Message` | 已提交消息，带全局 `id`、会话 `seq`、时间、撤回和清理标志 |
| `Recall` | 已确认的删除证据，独立于消息到达和序号 |
| `Interaction` | reaction、poke 等独立互动事实 |
| `Observation` | 有界原始事件/API 快照，超限时记录缺失原因 |

`MessageRef` 同时校验 `id`、`channel_id` 和 `seq`；只凭数字 id 不能解析消息。

## 写入

- `Messages.record()` 在一个事务中确保会话存在、按 `(channel, direction, external_id)` 去重、分配会话序号并写入消息。
- 相同外部标识但内容、发送者、来源或接收者不同会抛出冲突；已清理标识不能重新写入。
- `caused_by` 只能指向同一应用中已提交且更早的消息。
- 撤回、清理和原始观察与消息事实分开保存；已撤回或已清理状态影响后续读取，不删除事实链。
- 互动不消耗消息序号；reaction 和 poke 有独立持久游标。

## 读取

- 历史按会话序号分页；支持时间边界、字面文本查询和来源引用。
- 会话目录读取 `channel_profiles` 的当前名称/头像；消息保留发送时的头像快照，历史展示不随当前资料改写。
- 历史、显式查询和 SSE 投影在消息快照缺少名称或头像时，批量读取 `identity_profiles` 补缺；快照优先。
- `lookup`、`find`、`resolve`、`inspect` 分别处理批量身份、外部标识、完整引用和当前清理/撤回状态。
- 回复链和回复树只沿显式回复边遍历，深度和数量有上限。
- `follow_updates` 由提交事实唤醒，不持有数据库会话；读取方必须从游标恢复。
- 消息历史不提供清理入口；旧 `cleared` 数据只作为兼容状态参与读取。

## 原生边界与适配器

- `native/` 只做 NoneBot 边界：capture 构造脱离原生对象的事实，ingress 读取 Uninfo 会话，hooks 观察收发，observation 保存有界快照，outbound 解析发送确认。
- `native/` 的入站 details、出站确认、撤回/互动观察、资料刷新和事件会话通过 `default_registry` 解析到平台 `ObservationOps`；不在 native 代码里按 Adapter 类型分派。
- 平台实现按 family 位于 `messaging/adapters/platforms/<family>/`：`boundary.py` 负责观察，`content.py` 读取原生 mentions/media/reply/mention_all，`spec.py` 与 `actions.py` 只声明和实现平台差异；缺失的 `spec.py` 或 `actions.py` 回退到 Base-only。
- `Platform` 运行时只暴露窄职责：`spec`、`actions`、`observation`，以及可选的 `requests`、`revoke`、`interactions`、`group`。动作通过 `PlatformActions`，请求、撤回、reaction 目标准备和群管理分别通过 `RequestOps`、`RevokeOps`、`InteractionOps`、`GroupOps`。
- 原生请求值对象位于 `messaging/adapters/request_contracts.py`；`plugins/requests` 只拥有工作流、SQLite 状态和通知策略，不反向进入适配器。
- QQ adapter 缺失的官方事件字段由 `platforms/qq/supplement.py` 在 adapter 启动前补齐；群信息、Bot 群内状态和群管理通过 `GroupOps`，入群申请通过 `RequestOps`。
- `traits` 从持久化的 `Message.segments` 读取 mentions/media/reply；平台 reader 由 `content_for()` 解析，投影状态保留 complete/partial/unsupported，不复制写入事实。
- 原生入站刷新外部资料：QQ 官方普通群消息和 @ 群消息读取作者名、角色与 Uninfo 头像；群名使用 `get_group_info`，缺失的成员昵称使用 `get_group_member`；查询有 2 秒超时和 24 小时缓存，失败保留旧资料并继续写入消息。
- QQ 引用使用消息观察中的 `message_scene.ext` `msg_idx`，或发送响应 `ext_info.ref_idx`，填入 `message_reference`；历史消息 ID 不作为被动回复 `msg_id`。
- 平台事件直接提供 HTTPS 媒体 URL 时，附件获取可直接缓存该引用；下载仍经过公网地址、大小、重定向和缓存校验。
- QQ 群附件保留文件名、MIME、大小和尺寸；ARK 与嵌套消息保留原始结构，traits 对其语义不足时报告 partial/unknown。
- `adapters/` 把平台协议映射为消息、互动、回复、提及、媒体和撤回事实；不为平台另建消息存储。
- 需要 scene/context 前置判断的动作和内容先查 `platforms.spec_for()` 返回的 `AdapterSpec`；`query_*` 由平台动作返回 `None` 或空目录，不伪造支持。Markdown 方言由 `ContentSpec.dialect` 声明，`markdown_segment()` 投影为原生片段。
- 原生对象、SDK 响应和平台 Event 不跨出边界；跨能力只传强类型值对象。
- Adapter 可核验为本 Bot 出站的消息回传在进入 Matcher 前结束处理，即使回传先于发送确认。Messaging 尝试记录事件，并按物理会话、发送者和原生消息 ID 关联出站证据。原生分发上下文与回复路由见 [NoneBot 原生边界 ADR](../agents/notes/implemented/2026-11-30-nonebot-native-boundary.md)。

## 附件

`Attachments` 拥有不可变内容、命名引用、来源 TTL 和自动回收：

- 公共 `Attachment.id` 是命名引用；内容按 `sha256` 去重为共享 blob，同一内容可有多个独立名称和来源。
- 上传 `stage` 创建 30 天未使用租约；被消息引用后按 `apeiria.attachments.upload_ttl_days`（默认 90 天）滑动保留。平台媒体 `obtain` 创建绑定 `(message_id, path)` 的缓存引用，按 `cache_ttl_days`（默认 30 天）滑动保留。
- 消息段中的本应用 ref 由 `Messages.record` 在同一事务写入 `message_attachments`；消息永久保留，不提供消息清理。消息 link 只参与最近使用时间，不是永久所有权。
- 内容读取通过 `Attachments.open()` 续期；`read()`、`list()`、`stats()` 只读元数据，不续期。回收器按 blob 评估，任一引用存活时所有别名保持可读；全部过期后进入 1 小时宽限，再删除消息 link、引用、owner、blob 和文件。
- 回收器启动时立即执行，之后每 10 分钟处理过期 owner、已清理旧消息的缓存、无 live 引用的 blob（1 小时宽限）和旧的无主文件。活性端口失败时本轮不删除。
- 单文件上限 32 MiB；下载继续使用固定地址、重定向/大小/超时和 identity 编码校验。消费者只使用 `stage`、`read`、`open`、`list`、`obtain`，不删除内容。

生命周期、去重和回收边界见[附件所有权、去重与自动回收](../agents/notes/implemented/2026-11-30-attachments.md)。

## 发送

`Sender` 负责一次性文本发送、回复、提及、reaction 和 poke：

- 先解析来源和回复/提及事实，构建 `SendContext`，再调用 `PlatformActions`；发送成功后记录 outbound 与投递观察。
- 出站富媒体使用 `MessageDraft` 的持久化附件引用；`Sender` 从 `AttachmentStore` 打开内容，平台负责映射为原生媒体段。附件不存在、已过期或平台不支持时失败。
- Base/Delta 由 `default_registry` 解析；QQ REFIDX、Milky reaction 和平台反馈都走同一 action seam。
- reaction 的持久化目标校验和原生 reaction 参数由平台 `InteractionOps` 准备；`Sender` 只负责通用引用检查、执行和互动事实落库。
- `allow_mention_all` 是进程级广播策略；未允许时拒绝全体提及。
- 历史链接失败不能把已接受的网络发送改写成失败；结果保留已接受状态和可核对的事实。
- poke 有目标冷却；互动结果未知时保留未知，不自动重放。

## 失败与恢复

- 外部发送结果未知时保留事实，不盲目重试；调用方根据 outbound/observation 核对。
- 数据库写入失败不产生“已发送”事实；附件元数据未确认时保留可检查文件，不静默删除。
- 读取只返回当前有效消息；撤回和旧 `cleared` 状态通过明确标志影响投影。
- 原生解析失败记录有界观察；不得伪造平台元信息来提高覆盖。

## 决策

| 决策 | 内容 |
| --- | --- |
| [消息事实、互动与资料](../agents/notes/implemented/2026-11-30-message-facts.md) | 单事实 owner、幂等写入、互动与可变资料 |
| [附件所有权、去重与自动回收](../agents/notes/implemented/2026-11-30-attachments.md) | blob 去重、显式所有权、TTL 与最小备份 |
| [统一会话页与 WebChat](../agents/notes/implemented/2026-11-30-webchat-and-conversations.md) | 单工作区、内联详情、分发未知不重放 |

## 变更落点

| 需求 | 位置 |
| --- | --- |
| 消息写入、去重或撤回 | `messages/_record.py`、`messages/recalls.py` |
| 历史、查询或回复 | `messages/history.py`、`messages/queries.py`、`messages/replies.py` |
| 互动事实 | `messages/interactions.py` |
| 原生捕获或发送确认 | `native/` |
| 平台协议映射 | `adapters/` |
| 附件 | `attachments/` |
| 发送、reaction、poke | `sender/` |
| 读取范围或流式唤醒 | `ports.py`、`messages/updates.py` |
