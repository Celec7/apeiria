# 原生固定提醒

**Status:** implemented
**Date:** 2026-11-30
**Owner:** [reminders](../../../architecture/runtime-data.md#reminders)
**Related decisions:** [消息事实、互动与资料](2026-11-30-message-facts.md)、[NoneBot 原生边界与分发](2026-11-30-nonebot-native-boundary.md)

## Problem

确定文本的固定提醒应能在 Harness 和 Models 关闭时继续运行，并且发送前可恢复其持久状态。平台消息接纳、Messaging 历史记录和提醒完成必须分别表达。

提醒需要真实的人类来源和会话身份；跨会话操作、修改、周期规则和定时 Agent 任务属于不同能力。已认领的发送在重启后不能重放，平台历史关联失败也不能撤销已接纳的消息。

## Decision

- 内置 NoneBot 提醒插件提供同会话的一次性提醒命令；该能力不依赖 Harness。
- 创建依据是当前已持久化的真实人类消息；提醒归当前物理创建者和会话所有。
- 用户提供带时区偏移的 ISO-8601 时间与固定文本，时间限于未来 30 天。
- 任务定义和单次发生项由提醒 owner 持久化，写入经过应用共享的 `DbWriteGate`。
- 原生插件生命周期启动调度；到期先持久认领，再调用公开 Messaging 文本发送接口。
- 平台已知未接纳的效果记录为失败。Bot 离线时发生项保持待执行，直到 Bot 可用或超过 10 分钟允许延迟。
- 已认领项在重启恢复时记为未知，不重发。平台接纳与历史消息关联分别结算；历史关联缺失不撤销接纳，也不触发重发。
- 创建者可以在原会话列出及取消尚未认领的提醒。
- 提醒调度在原生关闭时按配置等待；超时取消在途发送，未确认结果仍按 unknown 语义保留。
- 跨会话操作、修改、周期规则与定时 Agent 任务不属于此能力；定时 Agent 任务使用 Harness 的 Run、身份、权限、取消和恢复边界。

明确不承诺：

- 提醒会自动重试；单次提醒失败或未知后需要操作者核对。
- 已认领或未知效果可以被报告为已取消。
- 历史清理会自动取消提醒；提醒使用真实持久会话身份。
- 支持周期调度、编辑、跨会话授权或 Agent 创建固定提醒。

## Alternatives considered

- **由 Harness 发送固定文本。** 会让无需模型的提醒依赖 AI 开关与 worker 生命周期。拒绝。
- **插件自行发送或构造 Messaging 消息。** 会重复平台目标和发送确认逻辑，并混淆已接纳消息与业务事实。拒绝。
- **使用 Messaging 的持久地址与发送边界。** 固定提醒和 AI 执行共享平台事实 owner，同时保留各自的调度和效果状态。采用。

## Consequences

- 固定提醒使用真实持久会话身份，Harness 和 Models 关闭时仍可运行。
- 普通历史清理不会自动取消任务；取消只阻止尚未认领的发送。
- 已认领或未知效果不会被报告为已取消；单次提醒不会自动重试。
- 平台接纳与历史关联分别结算；历史关联缺失不撤销接纳，也不触发重发。
- 不提供周期调度、编辑、跨会话授权或 Agent 创建固定提醒。

## Verification

- 提醒归属、认领、投递与结算：[reminders](../../../architecture/runtime-data.md#reminders)、[失败与恢复](../../../architecture/runtime-data.md#失败与恢复)。
- 失败域：[tests/README.md](../../../../tests/README.md) 的 `tests/core/features/`、`tests/core/plugins/`。
- 静态边界：[check_architecture.py](../../../../scripts/check_architecture.py)、`python3 scripts/check_docs.py`。

## Conditions to reconsider

- 出现周期提醒、提醒修改、跨会话投递或 Agent 创建固定提醒的需求。
- 提醒需要在多实例间协调调度或持久 claim。
- 平台发送需要更长的离线重试窗口或严格一次语义。
