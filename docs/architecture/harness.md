# Harness

读者：Agent 运行时维护者。范围：入站准入、关注判定、Run 生命周期、上下文装配、工具执行、投递观察、定时任务和关闭顺序。模型调用由 `models` 提供，消息事实由 `messaging` 提供。

## 子包

| 子包 | 责任 |
| --- | --- |
| `runtime/` | 进程生命周期、通道 worker、持久 claim、关注判定 |
| `execution/` | 单轮 Run 的上下文、模型循环、工具批处理、监督、摘要 |
| `facts/` | 事件日志、Run 状态、执行材料、观测归约 |
| `context/` | 会话上下文快照、来源核验、启发式选取、warm 前缀 |
| `attention/` | 关注机会、节奏、参与判断材料与判断事实 |
| `personas/` | 人格定义与默认选择 |
| `tasks/` | 定时 Agent 任务与后台工具任务 |
| `actions/` | 发送、回应、戳一戳的授权复核与效果观察 |
| `tools/` | 工具声明、目录、执行与能力视图 |

## Owner

| Owner | 独占状态或责任 |
| --- | --- |
| `Harness` | 进程级准入、生命周期、协议实现、定时任务调度 |
| `Runtime` | 不可变依赖束：settings 与全部组装 owner |
| `ChannelWorkers` | 每通道 worker、唤醒、暂停和控制门 |
| `Runner` | 单轮模型/工具循环与活动 Run 集合 |
| `Runs` | 准入、Run 事实、事件日志事务、恢复顺序 |
| `append_fact` | Run 可写性与投递冲突检查后的唯一执行事实写入 |
| `StepFacts` / `ToolTaskFacts` / `ActionFacts` | 步骤、后台工具、发送与互动事实 |
| `Observations` | 执行与日观测归约 |
| `Contexts` | 上下文读取顺序与 `run_context` 投影 |
| `WarmSessions` | 进程内 warm 前缀 |
| `Attention` / `Participation` / `JudgmentRecords` | 机会、判定材料与判断事实 |
| `Personas` / `AgentTasks` / `ToolTasks` | 人格、定时任务、后台工具任务 |
| `Tools` / `ActionDispatcher` | 工具注册与会话动作分发 |
| `RunInspection` | 管理面只读投影 |

## 公共入口

`harness` 根入口只导出值类型、消费者协议和访问器：

| 协议 | 用途 |
| --- | --- |
| `AgentStatus` / `AgentAdmission` / `AgentControl` | 状态、提交输入、停止/重置/压缩/选择人格 |
| `PersonaAdmin` / `AttentionAdmin` / `ScheduledTasks` | 人格、关注配置和定时任务管理 |
| `AgentInspection` | Run、失败、日观测、trace 和材料读取 |
| `AgentSurface` | 面向管理端的组合协议 |

owner 类从定义模块导入，只由组装根和测试夹具构造。

## Run 流程

```mermaid
flowchart TD
  A["已持久化用户消息或互动"] --> B["Harness.submit"]
  B --> C["Runs.admit: input.accepted"]
  C --> D["唤醒通道 worker"]
  D --> E["静默收集 + 关注判定"]
  E --> F["Runs.claim: run.started"]
  F --> G["Runner 执行模型与工具"]
  G --> H["Step / Tool / Action / Outbound / Delivery 事实"]
  H --> I["上下文提交或压缩"]
  I --> J["run.ended"]
  J --> K["Observations 归约"]
```

## 事实与恢复

- 事件日志是事实源；内存集合只是并发提示，队列、worker 和 SSE 不能替代持久记录。
- 执行事实写入先检查 Run 仍可写，再在同一事务中 `append`；跨事实顺序由 `finish`、`steer` 和启动恢复/压缩时的 `validate_run` 重放校验。
- 启动恢复会中断旧的运行中 Run、恢复未认领的持久输入、后台工具任务和定时任务，并重放/压缩事件。
- 外部动作结果未知时保留未知状态，不盲目重放；`stop`、`steer` 和上下文边界都写事实。
- 看门狗按配置间隔检查执行状态；失败产生可检查的 Run/Step 事实，不把未确认结果包装成成功。

## 工具

`harness.api.tool` 是插件作者面：声明名称、描述、effects（read/action）、最低角色、审查、渲染、后台、可重复、独占和可用性。owner 来自加载该函数的原生插件；输入/输出由 Pydantic 注解推断。声明只登记，不启动 Harness 或模型资源。

运行时 `Tools` 负责注册、激活、schema 和调用。`agent_tools/` 由组装根注册应用工具。独立原生插件可以在加载时声明自己的工具，例如 [sudo](platform-infra.md#内置插件)。工具结果有界，大材料通过 material read/search/slice 读取。

## 原生入口与管理

被动原生入口使用 `sys.maxsize` 约定末位，不保证严格晚于同级或更大 priority 的 Matcher；触发前缀在准入事实中持久保存，后续投影、steer 和重放沿用同一前缀，不按新配置重新猜测。

管理端依赖 `AgentInspection` 读取 Run、trace、材料、失败和日观测，不持有控制面。控制面通过 `AgentSurface` 的窄协议提交操作。WebChat 只读取指定输入的最新终态观测，把已确认失败关联到原消息和执行记录；投递状态仍由 WebChat 提供，读取观测不会重发消息。

## 决策

| 决策 | 内容 |
| --- | --- |
| [Agent 准入、关注与原生入口](../agents/notes/implemented/2026-11-30-agent-admission.md) | 持久准入、关注判断、人格与原生入口 |
| [Run 执行、事实与恢复](../agents/notes/implemented/2026-11-30-run-execution-and-recovery.md) | 事件日志、Runner 边界、事实校验与恢复 |
| [工具 API、作者协议与生命周期](../agents/notes/implemented/2026-11-30-tool-api.md) | 声明/类型化结果、Review、内置工具与 WebTools |
| [后台工具、监督与定时任务](../agents/notes/implemented/2026-11-30-async-and-scheduled-tasks.md) | 后台任务、watchdog 与 Agent 定时任务 |

## 变更落点

| 需求 | 位置 |
| --- | --- |
| 准入或唤醒 | `runtime/service.py`、`runtime/channels.py` |
| Run 状态转换或恢复 | `facts/runs/` |
| 执行事实写入/读取 | `facts/steps.py`、`facts/tasks.py`、`facts/actions.py`、`facts/content.py` |
| 事件类型或重放 | `types/`、`facts/eventlog/` |
| 上下文选取或 warm 前缀 | `context/` |
| 关注与判断材料 | `attention/` |
| 管理读接口 | `facts/inspection.py`、`ports.py` |
| 工具运行时 | `tools/` |
| 内置工具 | `agent_tools/<capability>/` |
