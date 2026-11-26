# 跨平台身份与授权

**Status:** implemented
**Date:** 2026-11-30
**Owner:** [Superusers](../../../architecture/runtime-data.md#superusers)
**Related decisions:** [应用边界与显式组装](2026-11-30-application-boundaries.md)、[配置主源与包组格式](2026-11-30-configuration-authority.md)、[NoneBot 原生边界](2026-11-30-nonebot-native-boundary.md)

## Problem

NoneBot 原生超级用户、应用配置和内置功能曾使用不同的平台标识解释。裸用户 ID 可能在协议间冲突；仅在 Matcher 外部拦截无法覆盖第三方插件在 handler 内直接查询 `SUPERUSER` 或 `config.superusers` 的分支。

授权管理还需要同时表达配置保存与当前进程应用状态，并支持在未知平台身份时安全认领。平台群主/管理员角色代表社交权限，不等于应用系统权限；若把这些身份交由模型自由解释，会形成越权和提示注入风险。

## Decision

- 超级用户以平台限定的规范身份保存和匹配，例如 `onebot.v11:10001`。同一规范身份跨 Bot 生效；不同协议下相同的物理 ID 不共享授权。
- 裸 ID 不直接授权；别名须通过显式、无歧义的平台映射解析。
- `apeiria.platforms` 负责规范身份解析；`apeiria.superusers` 拥有授权配置管理、当前不可变授权快照、授权判断与主体枚举。
- YAML 是持久主源，生效快照是应用视图；保存配置不等于当前进程已应用。
- Harness、NoneBot 原生权限、帮助、请求通知、Relay 和管理入口使用同一授权 owner。
- Access 独立控制插件响应；超级用户不绕过 Access 的暂停或 deny。
- NoneBot 兼容层尽量兼容未修改插件对原生 `SUPERUSER` 和事件作用域内裸 ID 成员查询的使用形式。撤权后动态权限判断读取当前快照；第三方复制或缓存的普通集合只保持其自身快照语义。
- 上下文感知成员查询只在有效 Matcher 检查／handler 作用域解释裸 ID，退出、异常或取消后失效。
- CLI、已鉴权 WebUI 与私聊 `/claim` 共用 `Superusers` 管理能力。超级用户只在管理员显式执行 CLI 命令或点击 WebUI 可用按钮时生成；初始化和普通启动不生成。
- 认领使用单个十分钟有效口令，只保存校验摘要；生成时展示明文，查询只显示状态与到期时间。绑定、配置提交和运行时应用分开结算；中断或未知结果时核对原绑定和真实配置。
- `/claim` 归 `apeiria.plugins.admin` 的私聊命令；认领输入不进入 AI、记忆或检索。命令错误、过期、撤销、配置或应用失败均静默，不用反馈泄露口令或认领状态。
- 平台角色只作为社交上下文，不作为系统权限；授权由应用代码硬核验，不由 Prompt 判断。

明确不承诺：

- 任意第三方代码形式都能获得动态兼容；复制集合、长期缓存和事件作用域外裸 ID 判断不保证。
- 一次性口令明文可恢复；只在生成入口展示。
- 日志、历史消息和解析缓存全链路脱敏；命令只保证不回显口令且不交给 AI。
- 静默聊天反馈代表认领未发生；操作者应通过 CLI 或已鉴权 WebUI 核对。
- 所有平台身份都天然具有全局唯一性；规范平台命名空间必须包含必要范围。

## Alternatives considered

- **另建 RBAC 框架取代 NoneBot `SUPERUSER`。** 会要求插件迁移权限调用，损害零修改兼容目标。拒绝。
- **继续使用裸 ID 或逐级 Adapter 前缀授权。** 无法隔离协议碰撞，也会隐式扩大平台授权范围。拒绝。
- **只在 Matcher 入口做超级用户拦截。** handler 内的原生权限分支也必须读取统一身份与当前授权。拒绝。
- **让 WebUI 或 CLI 各自实现 YAML 和认领事务。** 共享 owner 负责配置修订、口令状态和应用快照的统一边界。拒绝。
- **让模型根据自然语言判断用户是否拥有系统权限。** 无法抵御伪造名片和提示注入。拒绝。
- **将所有平台角色压成一个通用枚举。** 会丢失平台原生语义，且不能替代应用授权。拒绝。
- **把成员名册放在长历史开头。** 每次成员变化都会改动稳定前缀。拒绝。

## Consequences

- 身份解释统一，跨协议授权隔离；特权授权仍由应用代码负责，平台角色只作为社交上下文。
- “零修改插件适配”是明确边界内的兼容目标，不保证任意第三方代码形式。
- 一次性口令明文只在生成入口展示；静默失败不代表认领未发生，需要显式核对。
- 同一主体跨 Bot 生效是实例级授权语义；平台身份只在特定应用范围内唯一时，该范围必须包含在规范命名空间中。
- 探针返回内容受当前会话和底层可用观察限制，缺失平台资料保持缺失；不要求采集多人参与效果数据。

## Verification

- 身份、授权与认领：[Superusers](../../../architecture/runtime-data.md#superusers)、[配置](../../../architecture/platform-infra.md#配置)、[平台](../../../architecture/platform-infra.md#平台)。
- 失败域：[tests/README.md](../../../../tests/README.md) 的 `tests/core/security/`、`tests/core/management/`。
- 静态边界：[check_architecture.py](../../../../scripts/check_architecture.py)、`python3 scripts/check_docs.py`。

## Conditions to reconsider

- 新增平台的规范身份只在局部范围唯一，现有 `platform:subject` 命名空间无法表达。
- 第三方插件兼容需求超出原生 `SUPERUSER`、事件作用域和成员查询。
- 认领需要支持多主体、长期有效或可恢复的凭据。
- 平台角色需要参与应用授权，而不是仅作为社交上下文。
