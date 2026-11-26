# 应用边界与显式组装

**Status:** implemented
**Date:** 2026-11-30
**Owner:** [应用生命周期](../../../architecture/application.md)
**Related decisions:** [运行时生命周期](2026-11-30-runtime-lifecycle.md)、[数据库基线与事务](2026-11-30-database-schema-and-transactions.md)

## Problem

Apeiria 是单实例应用管理基座与 Agent 运行时。它必须同时承载 NoneBot 原生插件与 Adapter、Web 管理、CLI 和后台工作，而协议连接、Matcher 路由和插件生命周期归 NoneBot 所有。

应用组装曾同时写 `app.state` 的各个 owner 字段：`apeiria.app._install` 写一部分，`apeiria.web.app.mount` 又写另一部分。`AppState` 只是 `cast` 视图，不是实际构造的对象；字段遗漏只能在请求到达时变成 `AttributeError`，路由签名也看不出真正依赖。多个读取路径让“谁拥有这个资源、何时可用”依赖约定，而不是类型和构造顺序。

约束：

- 一个 Apeiria 实例对应一个 NoneBot 实例，可以连接多个 Adapter 和 Bot。
- NoneBot 拥有 Adapter、Matcher、Driver、插件加载、`get_plugin_config()` 和框架生命周期。
- Apeiria 拥有应用数据库、配置主源、跨平台身份、管理界面和 Agent 执行。
- 不建立第二套插件基类、第二套路由或通用 DI 容器。
- owner 只由组装根、CLI 工厂和测试夹具构造。

## Decision

- 一个 Apeiria 实例对应一个 NoneBot 实例；多 Adapter、多 Bot 是同一实例内的连接，不编排多个独立 NoneBot 应用。
- `app.py` 显式组装依赖，再交给原生 Driver 运行；`AppState` 由组装根实际构造，不是字段投影。
- 管理路由接收自己需要的窄依赖或能力协议，不接收总容器，也不通过动态属性或 `getattr` 猜测可选能力。
- 能力按状态所有权和变化原因组织；共享状态、资源和生命周期使用内聚 owner，纯规则和转换使用顶层函数。不套用 Application、Service、Provider、Repository、DAO 或 UnitOfWork 模板。
- owner 只由组装根、CLI 工厂和测试夹具构造；包入口和消费者只看到值类型、窄协议和访问器。
- Web 与 CLI 调用同一能力的完整行为，不互相调用，也不各自复制锁、持久化、补偿或恢复编排。
- 组装失败释放已取得资源，不把半组装状态带入重试；启动失败不伪装成可服务状态。
- 不建立通用 Job 基类、恢复钩子、工作流平台或热更新注册框架；共享代码只承担真实共同需求。

明确不承诺：

- 多 Apeiria/NoneBot 应用托管或冲突依赖的进程级隔离。
- 任意第三方插件在不修改的情况下适配所有平台语义。
- 全局服务查询入口或随取随用的 owner。
- 运行期热替换 owner 图或第二套插件生命周期。

## Alternatives considered

- **保留逐字段 `app.state` 投影。** 改动小，但保留两套读取路径，字段契约仍靠约定，缺失字段在请求时才暴露。拒绝。
- **所有路由只依赖一个 `AppState`。** 签名简单，但路由仍从总容器取字段，不能表达最小依赖，可选能力的所有权更难核对。拒绝。
- **引入通用 DI 容器。** 会隐藏组装顺序和资源生命周期，并让失败释放与可选能力更难验证。拒绝。
- **托管多个独立 NoneBot 应用。** 会把单实例管理基座扩展为进程与环境编排平台，超出边界。拒绝。
- **为插件增加 Apeiria 基类或第二套路由。** 会破坏 NoneBot 生态兼容，并重复框架已有的生命周期。拒绝。

## Consequences

- 依赖关系写在构造器和路由签名里，启动失败与缺失字段在组装阶段暴露，而不是等到请求。
- 新增能力必须同时更新组装根和消费者依赖；没有全局访问器可供临时取用。
- 路由可以用窄 fake 测试，不需要构造完整应用；但组装根成为必须维护的集中点。
- NoneBot 兼容边界保留；第三方插件仍按原生方式加载和路由，Apeiria 不接管其生命周期。
- 多应用托管、依赖隔离、热替换和统一恢复流程需要新决策，不能从本记录推导。

## Verification

- 结构与组装顺序：[应用生命周期](../../../architecture/application.md#启动顺序)、[运行平面](../../../architecture/README.md#运行平面)。
- 失败域：[tests/README.md](../../../../tests/README.md) 的 `tests/core/smoke/`、`tests/core/management/`。
- 静态边界：[check_architecture.py](../../../../scripts/check_architecture.py)、`python3 scripts/check_docs.py`。
- 本记录只描述当前边界；具体启动步骤和模块落点以架构文档与源码为准。

## Conditions to reconsider

- 出现多 Apeiria/NoneBot 应用托管、冲突依赖进程隔离或跨实例编排的真实需求。
- 组装根的路由依赖维护成本超过它表达的边界，或窄依赖迫使我方复制能力组合。
- 需要运行期热替换 owner 图、第二套插件生命周期或统一恢复流程。
- 新增公开入口无法由现有组装根、CLI 工厂或测试夹具表达。
