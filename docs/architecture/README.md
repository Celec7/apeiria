# 架构地图

Apeiria 是单实例应用管理基座与 Agent 运行时。NoneBot2 负责协议连接、Adapter 协议适配和原生 Matcher 路由；Apeiria 拥有应用数据库、配置主源、跨平台身份、管理界面和 Agent 执行。工程约束见 [AGENTS.md](../../AGENTS.md)。

## 组件

```mermaid
flowchart LR
  Platform["平台协议"] --> NoneBot["NoneBot2<br/>Adapter + Matcher"]
  NoneBot --> Messaging["Messaging<br/>消息事实"]
  Messaging --> Harness["Harness<br/>准入与 Run"]
  Harness --> Models["Models<br/>模型调用"]
  Harness --> Data["Memory / Retrieval<br/>WebTools"]
  Harness --> Messaging
  Web["Web 管理<br/>FastAPI"] --> Messaging
  Web --> Harness
  Web --> Extensions["Extensions"]
  Web --> Updates["Updates"]
  DB[("SQLite<br/>DbWriteGate")] --- Messaging
  DB --- Harness
  DB --- Models
  DB --- Web
  Config["data/config.yaml"] --- Web
  Config --- Extensions
```

管理面通过 owner 协议读取状态和提交操作，不直接访问内部表或平台对象。WebChat 是 NoneBot 协议适配器，消息事实仍由 Messaging 持有。

## 领域

| 文档 | 覆盖 |
| --- | --- |
| [application.md](application.md) | 进程入口、启动顺序、组装、生命周期、部署、重启、日志、诊断 |
| [platform-infra.md](platform-infra.md) | 内置插件、平台身份、数据库、配置、CLI、共享文本 |
| [models.md](models.md) | 模型目录、协议、生成、嵌入、重排、定价、账本 |
| [messaging.md](messaging.md) | 消息事实、附件、发送、原生边界、协议适配 |
| [runtime-data.md](runtime-data.md) | 访问策略、记忆、检索、提醒、超级用户 |
| [management.md](management.md) | Web 管理、WebChat、WebTools |
| [extensions-updates.md](extensions-updates.md) | 扩展环境、安装、更新、发布、回滚 |
| [harness.md](harness.md) | Agent 准入、Run、上下文、工具、关注、任务 |

## 运行平面

启动时 `assembly` 构造一个 `AppState`，按平面持有 owner：

| 平面 | 持有 |
| --- | --- |
| Storage | 日志、访问日志、数据库、自动备份、扩展库存、加密凭据 |
| ModelPlane | `Models`、模型目录、模型设置写入 |
| MessagingPlane | `Access`、`Messages`、附件、`Sender`、提醒、WebChat `Chat` |
| HarnessPlane | `Harness`、只读检查、定时任务、可选检索/记忆/WebTools |
| ManagementPlane | 扩展任务、扩展写锁、前端发布、`Updates`、`Auth`、WebTools 设置写入 |

owner 只在组装根、CLI 工厂和测试夹具中构造。插件通过访问器取得协议，不持有组装根。

## 请求与数据流

1. 平台事件由 NoneBot Adapter 解析，Messaging 原生边界写入消息事实。
2. Harness 只接纳已持久化的用户消息或 Bot 定向互动，把准入事实写入事件日志。
3. 通道 worker 唤醒后收集输入、执行关注判定，再认领 Run。
4. Runner 通过 `Models` 生成内容，通过工具、动作和 `Sender` 产生副作用；每个转换先写事实再继续。
5. 管理面读取 owner 投影，通过 SSE 或有限分页返回；不使用内存消息替代持久记录。

## 决策

| 决策 | 内容 |
| --- | --- |
| [包边界、公共 API 与类型边界](../agents/notes/implemented/2026-11-30-package-boundaries-and-public-api.md) | 能力包、owner、协议、内容句柄与类型边界 |
| [风险导向测试与运行位置](../agents/notes/implemented/2026-11-30-test-strategy.md) | 失败域、替身边界、fast/full 与静态策略 |

## 使用约定

- 改代码前先读对应领域文档和相关 ADR；领域文档负责结构、owner、失败语义和变更落点。
- 全局禁用规则、验证命令和提交契约只在 [AGENTS.md](../../AGENTS.md) 维护。
- 测试结构、分层与编写规则见 [tests/README.md](../../tests/README.md)；风险取舍见 [测试策略 ADR](../agents/notes/implemented/2026-11-30-test-strategy.md)。
- 文档不重复完整文件树、参数表或 HTTP 端点清单；这些事实以源码和 `--help` 为准。
