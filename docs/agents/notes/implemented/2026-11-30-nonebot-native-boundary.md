# NoneBot 原生边界与分发

**Status:** implemented
**Date:** 2026-11-30
**Owner:** [NoneBot 兼容边界](../../../architecture/application.md#nonebot-兼容边界)
**Related decisions:** [应用边界与显式组装](2026-11-30-application-boundaries.md)、[平台适配器与能力边界](2026-11-30-platform-adapters.md)

## Problem

Apeiria 必须保留 NoneBot 生态：原生插件继续使用 Adapter、Matcher、Driver、`get_plugin_config()` 和框架生命周期，Apeiria 不能建立第二套插件基类、第二套路由或第二套调度。

同时，有些能力需要跨越原生边界：

- WebChat 在原生事件派发前已经持久化输入，Messaging 需要关联已提交消息，不能重复记录，也不能把任意平台事件字段当作主键。
- sudo 需要同时接收真人和 Agent 的调用，支持指定执行身份和同一 Bot 上的其他会话，并把普通回复送回发起会话。每个物理 Adapter 应复用已有会话查询和消息发送能力；平台专属事件类型及私有字段无法由通用消息还原。
- 被动 AI 入口需要位于普通插件之后，但 NoneBot 的合法整数优先级可以等于或大于 `sys.maxsize`，单个固定整数无法满足严格排序。

此外，Apeiria 只适配 NoneBot 2.5 的私有接口：`nonebot.require`、`Matcher.check_perm` / `check_rule`、`Matcher.simple_run`、`SuperUser.__call__`、`matchers.provider` / `set_provider`。升级框架时补丁点可能变化。

## Decision

- NoneBot 拥有 Adapter、Matcher、Driver、插件加载、`get_plugin_config()` 和框架生命周期；Apeiria 不建立第二套插件基类或生命周期，不编排多个独立 NoneBot 应用。
- 内置插件保持普通原生 NoneBot 插件，由 NoneBot 加载；`app_dependencies.BUILTINS` 只声明随应用提供的插件。
- WebChat 是原生 NoneBot Adapter；它在原生事件派发前持久化输入，并向 Messaging 显式提供已提交事实引用。Messaging hooks 不特判 WebChat Event；引用和会话必须匹配持久记录，关联本身不授予授权。
- 三个入口共用操作记录与原生分发；通用 Matcher 通过事件、Uninfo 和 UniSeg 获取场景与身份。依赖特定 Adapter `Event`、`Bot` 或底层 API 的插件需另行验证。
- 物理平台需要提供可核验的会话和角色信息、通用发送出口，以及发送要求的来源凭据。
- 被动 AI 入口使用 `sys.maxsize` 约定末位，不保证严格晚于同级或更大 priority 的 Matcher。普通插件需要先于 AI 响应时使用更小优先级。
- 前置插件没有阻断时仍可能到达 AI；不通过元数据或返回值猜测插件业务是否完成。
- 传输异常和取消代表未知外部结果，调用方不得自动重试；新增明确平台拒绝使用标准 `ActionFailed` 契约。
- NoneBot 兼容边界由 `apeiria/compat.py` 在启动前验证版本窗口和接口形状；`apeiria/superusers/native.py` 与 `apeiria/messaging/native/dispatch.py` 安装补丁。升级 nonebot2 时同步补丁点、文档和兼容测试。

明确不承诺：

- 严格晚于所有 Matcher 的排序保证；只承诺约定末位。
- 任意第三方插件在不修改的情况下适配所有平台事件类型。
- 所有 Adapter 都有完整的原生分发、会话查询和发送能力。
- 测试专用 seam 或为兼容保留的第二套路由。

## Alternatives considered

- **继续按平台构造原生事件。** 能支持要求具体事件类型的插件，但平台事件字段、权限和发送规则要逐项维护，和统一 sudo 入口目标冲突。拒绝。
- **把通用事件交给真实 Bot。** 普通 Matcher 可以接收，但平台出口仍可能要求真实事件类，且缺省身份会被 Alconna 的自发消息过滤。拒绝。
- **直接查找 Alconna 命令并调用 handler。** 需要重建 NoneBot 的原生权限、规则与阻断，且无法保留其他 Matcher 的触发语义。拒绝。
- **在 Messaging hooks 中继续特判 WebChat Event。** 会保留通用能力对具体 Adapter 的反向依赖。拒绝。
- **仅读取事件 `message_id` 作为 Messaging 主键。** 不同 Adapter 的 ID 命名空间与会话身份不同，不能安全关联。拒绝。
- **保留独立异常并在每个发送调用点识别。** 会继续扩散 WebChat 依赖。拒绝。
- **用原生 hooks 全链路观察 AI 入口。** 可行，但为当前协调需求增加额外阶段与状态。拒绝。
- **要求严格位于所有 Matcher 之后。** 合法 priority 可以等于或大于 `sys.maxsize`，单个固定整数无法满足。接受同级/更大 priority 的顺序边界。拒绝。

## Consequences

- NoneBot 生态和原生生命周期保留，插件不需要迁移到 Apeiria API；但 Apeiria 不能替插件保证平台业务完成。
- WebChat 与 Messaging 通过已提交事实引用关联，不重复记录；ChatError 是通用发送边界可识别的平台拒绝，HTTP 层获得稳定业务文本。
- 三个入口共用操作记录与原生分发；依赖特定 Adapter Event/Bot/API 的插件需要单独验证。
- 被动 AI 入口只承诺约定末位；普通插件使用更小优先级协调。前置插件未阻断时仍可能到达 AI。
- NoneBot 私有接口升级需要同步 `compat.py`、两个 native 模块和兼容测试；缺失 seam 的失败用例必须保留。

## Verification

- 兼容边界与启动：[NoneBot 兼容边界](../../../architecture/application.md#nonebot-兼容边界)、[原生入口与管理](../../../architecture/harness.md#原生入口与管理)。
- 原生边界与 WebChat：[原生边界与适配器](../../../architecture/messaging.md#原生边界与适配器)、[WebChat](../../../architecture/management.md#webchat)。
- 失败域：[tests/README.md](../../../../tests/README.md) 的 `tests/core/plugins/`、[兼容测试](../../../../tests/compat/README.md)。
- 静态边界：[check_architecture.py](../../../../scripts/check_architecture.py)、`python3 scripts/check_docs.py`。

## Conditions to reconsider

- NoneBot 升级改变私有接口、Matcher 生命周期或 Provider 形状。
- 需要严格晚于所有 Matcher 的排序保证，且能接受额外观察阶段。
- 新 Adapter 需要原生分发，但缺少可核验的会话、角色或发送出口。
- 第三方插件兼容需求超出当前原生边界和显式 seam。
