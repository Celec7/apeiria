# 平台适配器与能力边界

**Status:** implemented
**Date:** 2026-11-30
**Owner:** [平台](../../../architecture/platform-infra.md#平台)
**Related decisions:** [应用边界与显式组装](2026-11-30-application-boundaries.md)、[NoneBot 原生边界](2026-11-30-nonebot-native-boundary.md)

## Problem

平台动作和内容呈现存在 Adapter 差异，但权限、消息事实、投递和恢复由不同业务 owner 负责。平台知识曾散落在全局能力表、中心动作表、中心内容解析和多个消费者中：

- 能力表没有 scene/context 维度，并保留无消费者的声明；
- `PlatformBoundary` 同时承担观察、请求、撤回、内容和动作，消费者无法只依赖自己的职责；
- 平台动作、规格、请求、撤回和内容 reader 分散在中心文件；
- `native`、`sender`、`revoke` 和 `requests` 各自维护 Adapter 分支；
- 持久化请求契约位于插件，平台适配器反向依赖插件模型。

QQ 官方 adapter 还落后于 `bot.q.qq.com` 的能力：官方群消息包含附件元数据、ARK、嵌套 `msg_elements` 和群昵称/头像，adapter 模型或消息转换会丢弃其中一部分。

## Decision

- `PlatformIdentity` 表示 `platform:subject` 全限定身份；平台名为 Adapter 命名空间，拒绝裸数字 ID。
- `platforms.spec_for()` 从平台包读取 `AdapterSpec`；`actions_for()` 与 `content_for()` 解析 Base/Delta 动作和只读内容 reader，缺失平台模块时回退 Base-only。
- `PlatformActions` 是 send/recall/react/poke/feedback/query 的跨平台动作边界；`ObservationOps`、`RequestOps`、`RevokeOps`、`InteractionOps` 是各自的窄职责。
- 平台动作、内容、请求契约各自有明确 owner；`traits` 保持纯读取，不承担权限、持久化或业务协调。
- 请求值对象位于 `messaging/adapters/request_contracts.py`；插件只拥有工作流和持久化状态。
- 平台包只提供实际存在的模块；没有可选能力时不创建空 `spec.py`/`actions.py`。
- 共享模块只处理平台差异；各 owner 保留自己的事实和策略，不把业务规则迁入平台注册表。
- 格式化内容只对显式格式入口生效；原生第三方发送继续由其 Adapter 和插件决定呈现。
- 平台动作结果未知时保留未知语义，不自动重试；新增明确平台拒绝使用标准 `ActionFailed` 契约。
- QQ 的官方字段差异由 `messaging/adapters/platforms/qq/supplement.py` 的幂等本地补丁处理；群管理和入群申请分别通过 `GroupOps`、`RequestOps` 暴露。
- 平台支持矩阵只描述已实现能力，不表示未实现能力可以自动回退，也不表示平台权限或额度已获准。

明确不承诺：

- 所有 Adapter 的完整平台语义或第三方扩展兼容；适配层是内部 API。
- 原生 Markdown 失败时自动换格式重发。
- 平台支持矩阵中的理论接口等同于目标场景可用。
- 富媒体发送在没有 `AttachmentStore` 时伪造成功。

## Alternatives considered

- **以 Bot 子类或包装层替代 NoneBot。** 会侵入框架运行时和插件生命周期。拒绝。
- **让每个业务消费者直接调用 Adapter SDK。** 会重复平台判断并越过 Messaging 的事实边界。拒绝。
- **使用纯文本降级器或通用 Markdown 转换器。** 会改变显式格式意图，并掩盖平台实际能力。拒绝。
- **把权限、持久化和业务协调迁入平台注册表。** 共享模块只处理平台差异。拒绝。
- **恢复中心能力表。** 会重新把 scene、context、平台字段和消费者策略集中到一处，增加同步成本。拒绝。
- **给每个操作一个 Protocol。** 消费者数量少于抽象层数，且 `base`/`delta` 与可选方法难以表达。拒绝。
- **把内容 traits 并入 `AdapterSpec`。** spec 描述出站支持，traits 解释已持久化的原生内容，生命周期不同。拒绝。
- **把请求 DTO 留在插件。** 平台适配器会反向依赖插件，破坏 owner 方向和独立测试。拒绝。
- **把 reaction 目标解析留在 Sender。** Sender 会重新获得平台命名空间和序列格式知识。拒绝。

## Consequences

- 新平台只需要提供实际存在的模块；Base-only 平台不再有空 `spec.py`/`actions.py`。
- 内容解析、平台动作和请求契约各自有明确 owner；消费者只依赖自己的窄职责。
- 平台支持的声明面缩小，未声明的动作不再被误认为支持。
- 缓存要求 `PlatformActions` 和内容 reader 无状态；若未来引入每 Bot 状态，必须移除或重构缓存。
- 适配层仍是内部 API，不承诺第三方扩展兼容；新增 Adapter 需要真实支持和契约验证。
- QQ 本地补丁必须随 NoneBot adapter 版本验证；嵌套模型的补丁尤其需要回归测试。

## Verification

- 平台、动作、内容与请求契约：[平台](../../../architecture/platform-infra.md#平台)、[原生边界与适配器](../../../architecture/messaging.md#原生边界与适配器)。
- 失败域：[tests/README.md](../../../../tests/README.md) 的 `tests/core/messaging/`、[兼容测试](../../../../tests/compat/README.md)。
- 静态边界：[check_architecture.py](../../../../scripts/check_architecture.py)、`python3 scripts/check_docs.py`。

## Conditions to reconsider

- 新增平台需要 scene/context 维度或当前 Base/Delta 无法表达的可选能力。
- 平台动作或内容 reader 需要每 Bot 状态，现有缓存前提不再成立。
- 第三方扩展需要稳定的平台适配 API，而不仅是内部 seam。
- QQ 官方 adapter 补齐字段或端点，补丁可以退役。
