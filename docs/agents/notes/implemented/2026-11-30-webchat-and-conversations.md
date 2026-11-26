# 统一会话页与 WebChat

**Status:** implemented
**Date:** 2026-11-30
**Owner:** [WebChat](../../../architecture/management.md#webchat)
**Related decisions:** [消息事实、互动与资料](2026-11-30-message-facts.md)、[NoneBot 原生边界与分发](2026-11-30-nonebot-native-boundary.md)

## Problem

消息页和 WebChat 曾各自维护目录、消息渲染和详情入口：

- 两个页面重复实现会话选择和消息阅读，外部会话只能看历史，WebChat 才能发送；
- 消息详情使用独立 Dialog 或侧栏，离开消息上下文后审计信息难以对照；
- 每条消息显示来源徽标，人类发送者也被标注，增加认知负担；
- 外部平台没有统一的发送边界，容易在路由或前端另造发送逻辑。

WebChat 还需要在原生事件派发前持久化输入，并保证重复提交幂等。分发状态必须区分 recorded、dispatching、processed 和 unknown；中断或未知结果不能重放。

## Decision

- 一个 `/messages/:channel?` 会话工作区同时承载外部会话和 WebChat；不再保留独立 WebChat 页面。
- 保留 WebChat `Chat` 的创建、改名、归档、附件、分发和 `request_id` 幂等逻辑。
- 会话目录读取 `/messages/channels`；WebChat 的显示名称和归档状态由 `Chat.from_channels` 投影，不复制第二份目录。
- 人类发送者不显示来源徽标；聊天流用头像、姓名、时间和气泡方向表达身份。只有非人类来源和异常状态显示标签。
- 消息按日期、发送者、方向和五分钟窗口分组；日期分隔线、头像、姓名和时间只在组边界出现。
- 会话筛选放在独立对话框中，不占用目录的常驻高度。
- 详情在消息下方内联展开，同一时间只开一条。详情按“投递、标识、原始”分组；面板头部固定，正文是唯一滚动区，长标识使用全宽行；不使用 SideSheet、Dialog 或文本模式。
- 外部会话发送使用 `POST /messages/channels/{channel_id}/send`。路由只解析 channel 与引用，然后委派现有 `Sender`；`Sender` 继续使用 Alconna `UniMessage`、`Target` 和 exporter 完成平台投递。
- WebChat 仍使用 `/webchat/send` 与 `Chat`；不新增平行 outbound 模块。
- WebChat 输入先持久化为 Messaging 消息，再异步派发；`request_id` 保证重复提交幂等。
- 分发状态为 recorded、dispatching、processed、unknown；启动或关闭时，未认领的 recorded 和中断的 dispatching 结算为 unknown，不重放原生处理。
- 发送文本和附件；附件先由 `Attachments` 暂存，再由 `Messages.record` 建立消息引用；消费者不删除内容。
- 外部发送首版只支持文本和引用回复；附件等其他内容需要扩展 `MessageDraft` 与 `Sender`，不以空 UI 占位。

明确不承诺：

- 外部会话支持所有内容类型；首版只支持文本和引用回复。
- 分发未知后自动重发；页面只能核对原消息与运行日志。
- 读取分发状态会重发消息。
- 旧独立 WebChat 页面继续存在。
- 前端直接构造 Alconna 发送；必须经过 `Sender` 的平台能力、结果和持久消息关联。

## Alternatives considered

- **SideSheet 承载详情。** 审计信息与消息分离，且会压缩或遮罩 transcript；内联面板更符合消息上下文。拒绝。
- **行内 `ExpandableListItem`。** 列表条目用于子项列表，不是任意详情容器；会重复控件并持续挤动时间线。拒绝。
- **文本模式。** 把聊天与审计拆成另一套阅读模式，增加模式切换和状态同步。拒绝。
- **虚拟会话/视角反转。** 不在本次需求内，保留 WebChat 现有语义。拒绝。
- **前端直接构造 Alconna 发送。** 会绕过 `Sender` 的平台能力、结果和持久消息关联。拒绝。
- **保留独立 WebChat 页面。** 会继续重复目录、消息渲染和详情入口，外部会话仍只能看历史。拒绝。

## Consequences

- 一个会话工作区同时承载外部会话和 WebChat，阅读与发送路径统一。
- WebChat 的 `Chat` 仍拥有会话、归档、发送和分发结算；消息事实仍由 Messaging 持有。
- 外部会话可以发送文本和引用回复；其他内容类型需要扩展 `MessageDraft` 与 `Sender`。
- 详情在消息上下文中内联展开，审计信息不离开 transcript；同一时间只开一条。
- 人类发送者不再显示来源徽标；非人类来源和异常状态保留标签。
- 分发未知保留 unknown，启动/关闭时不重放；页面可核对原消息与运行日志。
- 旧独立 WebChat 页面移除；具体路由与界面以 `webui/src/app/navigation.ts` 和路由表为准。

## Verification

- WebChat、消息页与发送：[WebChat](../../../architecture/management.md#webchat)、[Messaging](../../../architecture/messaging.md#发送)。
- 失败域：[tests/README.md](../../../../tests/README.md) 的 `tests/core/messaging/`、`tests/core/management/`。
- 静态边界：[check_architecture.py](../../../../scripts/check_architecture.py)、`python3 scripts/check_docs.py`。

## Conditions to reconsider

- WebChat 或原生发送需要独立的管理面，而不是统一会话页。
- 外部发送需要附件、富媒体或多段消息，现有 `MessageDraft`/`Sender` 无法表达。
- 分发需要跨实例协调、自动重试或持久队列，而不是 unknown + 人工核对。
- 会话页需要同时展示多个来源的实时流，当前单通道工作区无法承载。
