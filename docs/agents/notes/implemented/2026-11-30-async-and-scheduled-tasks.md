# 后台工具、监督与定时任务

**Status:** implemented
**Date:** 2026-11-30
**Owner:** [Harness](../../../architecture/harness.md)
**Related decisions:** [Run 执行、事实与恢复](2026-11-30-run-execution-and-recovery.md)、[工具 API 与生命周期](2026-11-30-tool-api.md)、[原生固定提醒](2026-11-30-reminders.md)

## Problem

Harness 按 channel 串行处理模型步骤与工具批次。长工具会延迟跟进；单靠步骤上限不能识别重复调用或目标偏离。后台执行还必须保留来源、授权、结果和恢复事实，不能把任务完成伪装成人类输入或复活已结束的 Run。

未来会话任务也必须在 Harness 的身份、权限、上下文、取消和未知效果边界内执行。独立执行器、虚构 Messaging 输入或恢复旧 Run 都会绕开现有执行事实。

## Decision

- Harness 持有后台任务身份和生命周期。工具必须 `background=True` 显式声明；任务事实绑定原 Run、模型步骤、调用、来源和上下文代次。
- 后台 read 工具可直接声明；后台 action 工具必须经 Review；Harness 在接纳和 handler 开始前检查工具注册与当前授权；handler 在实际外部效果边界仍须执行其 owner 的权限核验。
- 每个任务独立使用 300 秒期限；进程最多同时运行 16 个任务，每个 Run 最多 4 个。后台上下文不继承发送、Reaction、Poke 或创建后台任务能力。
- 单一 ChannelWorker 处理新输入与完成结果。等待可以被新输入释放，但不取消任务；显式取消、停止、重置和关闭会请求取消并等待本地收束。
- `ToolTaskStarted` 先于 handler 调度持久化，`ToolTaskCompleted` 持久化实际终态。任务不跨进程恢复；重启将未完成任务标记为 interrupted，不重跑 handler。action 的取消、超时或异常在效果无法确认时记为 unknown。
- Run 与任务分别结算，普通后台任务限定在原 Run 生命周期内。`end_turn` 检查运行任务和未回注结果；模型须等待或取消任务、接收完成结果后才能正常结束。完成结果不创建新 Run，也不设置独立 continuation chain 或重置预算。
- 小结果以不可信工具材料注入；大结果按受限范围分段读取。观察任务状态不消费模型结果。任务结果是本步必需输入，裁剪可选历史或记忆时保留；只有最终模型请求实际包含的结果才写入该步骤的消费引用。
- 对成功的只读调用，Harness 按工具 owner、名称、版本、规范化参数和已接纳来源形成签名；后台启动回执不代表读取成功，仅实际成功终态进入成功集合。同一 Run 内重复签名在执行前拒绝并给出一次纠偏；再次重复停止 Run。`repeatable=True` 声明合法轮询。
- 可选 watchdog 默认关闭，可指定独立模型和 2–24 步检查间隔（默认 4）。请求无工具、最多 8 秒和 256 个输出 token，只接收有界且标记为不可信的上下文。
- 监督严格 JSON 只允许 continue、correct 或 stop；建议只在上下文代次相同且没有更新输入的安全点应用；stop 先收束原 Run 的后台任务。请求/结果分别记为 `WatchdogRequested`/`WatchdogObserved`；超时、失败或无效输出记录失败观察并放行主流程。
- `AgentTasks` 持久化由有效人类消息创建的一次性任务及发生状态；创建者和会话从已持久化来源解析，时限与指令长度有界。原生命令与 Harness 工具调用同一任务 owner。
- 到期发生项以独立于 Messaging 输入的任务引用进入同一 Harness ChannelWorker。任务内容作为不可信上下文注入，Harness 在空闲时启动 Run、在执行安全点 steer；当前权限和 Automatic Review 在执行时重新检查。
- 发生项关联其 Run 及终态；已认领后中断的发生项按未知处理，不恢复旧 Run，也不盲目重放。创建者取消可撤销待执行任务；活动任务在安全点移除后续权限。
- 固定文本提醒继续由 `Reminders` 持有，不进入 Harness；定时 Agent 任务复用 Harness 执行生命周期。

明确不承诺：

- 后台任务跨进程恢复或自动重放 handler。
- 后台启动回执代表读取成功。
- `repeatable=True` 能识别来源相同但远端数据变化的轮询。
- watchdog 能替代权限、步骤和期限硬上限。
- 定时任务可以伪造人类 Messaging 输入或恢复旧 Run。
- 后台上下文拥有发送、互动或再次创建后台任务的能力。

## Alternatives considered

- **在每条群消息到达时启动通用只读投机任务。** 会扩大费用和误插话风险，也无法替代参与准入。拒绝。
- **使用跨 Run 自动接续承接普通后台工具。** 等待和结果处理应在原 Run 内闭环；停止、失败及预算耗尽有同一生命周期 owner。拒绝。
- **将每个消息拆成独立 Session 或 Worker。** 单一 ChannelWorker 已能在安全点串行处理消息与后台结果。拒绝。
- **把后台任务实现为普通 `create_task` 包装。** 原步骤期限、授权和材料生命周期不能随 Run 结束正确管理。拒绝。
- **仅依靠最大步骤数处理重复调用。** 同签名只读循环可以在继续消耗模型调用前确定性拦截。拒绝。
- **独立 Agent 执行器。** 会绕开同会话串行、工具策略及关闭收束边界。拒绝。
- **将任务伪装成人类 Messaging 输入。** 会虚构身份与权限来源。拒绝。
- **恢复旧 Run。** 无法安全重建已发生的外部效果。拒绝。

## Consequences

- 长工具不阻塞 channel 跟进；后台任务有独立期限、并发上限和持久终态。
- 任务协程不跨进程恢复；运行中重启会留下可审计的 interrupted 事实，调用方不能依赖自动重放。
- 后台 action 可使用其 owner 的外部能力，但 Harness 不向其提供通用消息投递能力。Review 记录批准依据，不保证长时间运行后权限仍有效，故启动前与实际效果边界均须检查。
- watchdog 默认不增加模型成本；启用后增加受限辅助调用。fail-open 只忽略监督建议，原有权限、步骤和期限限制继续生效。
- 外部 action 在取消、超时或异常时可能已经发生；unknown 不可作为可安全重试的失败。
- 定时任务复用 Harness 的执行生命周期；消息触发和任务触发共享一个 Run，但在持久事实中保持不同类型。
- 已认领任务的中断状态可能需要人工检查；系统优先避免重复外部效果。

## Verification

- 后台工具、监督与任务：[工具](../../../architecture/harness.md#工具)、[事实与恢复](../../../architecture/harness.md#事实与恢复)、[Run 流程](../../../architecture/harness.md#run-流程)。
- 失败域：[tests/README.md](../../../../tests/README.md) 的 `tests/core/harness/`。
- 静态边界：[check_architecture.py](../../../../scripts/check_architecture.py)、`python3 scripts/check_docs.py`。

## Conditions to reconsider

- 后台任务需要跨进程/多实例恢复，或需要持久队列。
- 后台 action 需要通用发送、互动或嵌套任务能力。
- watchdog 出现 Harness 之外的消费者，或需要独立于 Run 的调度和持久结果。
- 定时任务需要周期规则、编辑、跨会话授权或 Harness 之外的复用。
