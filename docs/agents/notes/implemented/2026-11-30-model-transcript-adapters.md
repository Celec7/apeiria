# 模型 Transcript 与 Provider 适配器

**Status:** implemented
**Date:** 2026-11-30
**Owner:** [Models](../../../architecture/models.md)
**Related decisions:** [独立模型服务与调用结算](2026-11-30-model-service.md)、[运行时生命周期与资源保留](2026-11-30-runtime-lifecycle.md)

## Problem

Models 曾使用偏 OpenAI 角色模型的 `system / user / assistant / tool` 契约。工具结果被塞进 tool 消息内容块，推理用 `Reasoning` + `Continuation` 表达，三个协议适配器各自翻译。这导致：

- Chat Completions 丢弃推理，无法满足 thinking + tools 的 `reasoning_content` 回传要求。
- Anthropic 把所有 system 提升到顶层，运行中追加的 system 改变前缀位置；工具结果逐条转成 user 消息，可能破坏 `tool_result` 紧跟 `tool_use` 的邻接；没有发送 `cache_control`。
- Responses 缺少 reasoning effort/context、缓存选项和供应商差异表达。
- 适配器按协议假设端点行为一致，没有显式 compat 层。
- 持久化请求材料是 provider-shaped 的 `model.request`，直接替换会破坏历史执行记录。

## Decision

- Models 使用 provider-neutral transcript：`SystemMessage`、`UserMessage`、`AssistantMessage`、`ToolResultMessage`。`AssistantMessage` 保存文本、`Thinking`、`ToolCall` 以及 `provider`、`api`、`model`、`thinking_level`、`provider_thinking_level`、`response_id`。
- `ToolResultMessage` 是独立角色，带 `tool_call_id`、`tool_name`、文本/图片内容和 `is_error`。
- `Thinking.signature` 是供应商原生回放数据的唯一入口；Harness 不解释。`AssistantMessage` 的身份用于在跨 provider/api/model 时丢弃 thinking；文本、工具调用与工具结果保留。
- 每个请求固定经过 `normalize -> transform -> render`。`normalize` 固定调用；`transform` 统一处理 thinking 不匹配、孤立 tool call 补 synthetic result、tool call 与 result 之间的 system 暂存、system 原地或前导折叠、tool call id 规范化、图片降级；`render` 只做协议映射。
- Anthropic 不把 system 插进 `tool_use` 与 `tool_result` 之间；同一 assistant 回合的连续 `ToolResultMessage` 合并为一条 user 消息，`tool_result` 块排在文本之前。
- 中性生成选项只有 `reasoning_level: minimal | low | medium | high | xhigh | max`；缺省表示模型默认。`Model` 配置提供默认值、`thinking_level_map` 与 `provider_options`。
- compat 由 `Model` 或 `Supplier` 显式配置，model 覆盖 supplier。未声明能力使用协议保守默认，不按模型名或 base URL 猜测。
- compat、推理默认、缓存默认、provider options 或上游 model id 变化都会改变 `Models.generation_config().identity`，并触发 WarmSession 冷启动。
- 缓存是 best-effort：Anthropic 在稳定 tools/system/最后稳定内容块发送 `cache_control`；Chat/Responses 按 compat 发送 cache key/retention。未命中、短前缀或代理行为不改变事实，也不触发外部效果重放。
- 持久化材料只使用 `model.transcript` v2；旧 `model.request` / `model.message` 解析器与旧 `context.turn` 读取路径已移除。迁移丢弃旧材料和旧上下文投影，现有频道从冷启动重建。
- `GenerationRequest` 是唯一模型请求外壳；`TranscriptMessage` 是唯一模型可见消息。Participation、judgment、review、watchdog、compaction 与 Web 连接测试都显式携带 compat。
- 不复制 pi 的 provider 注册表、OAuth、deferred response、cache warming 或跨供应商 handoff。

明确不承诺：

- 跨模型复用 thinking；签名和加密内容通常只对产生它的模型有效。
- 工具结果图片在所有协议上原生保留；Chat/Responses 使用明确文本降级。
- 缓存命中或前缀达到供应商最小长度。
- 旧 `model.request`、`model.message`、`context.turn` 材料可读。
- 旧上下文轮次会被迁移；升级后从冷启动重建。

## Alternatives considered

- **只修补旧 `Request` 与三个适配器。** 持久化仍是 provider-shaped，Anthropic system/tool result 与 reasoning 问题只能继续局部打补丁。拒绝。
- **只加内存 transcript，持久化继续 v1。** 历史执行记录无法表达新的原生回放材料，也无法彻底移除旧请求形状。拒绝。
- **完整复制 pi。** OAuth、deferred、cache warming 和产品级会话资源超出范围。拒绝。
- **把 Anthropic `thinking`、Responses `reasoning.context`、原始 cache_control 放进中性契约。** 语义不一致、映射有损；只保留可映射的 reasoning level 与 cache retention。拒绝。
- **跨模型继续复用 thinking。** 签名和加密内容通常只对产生它的模型有效；采用同模型保留、跨模型丢弃。拒绝。
- **单独的 `reasoning_replay` 模型开关。** 与 compat 的 `requires_reasoning_content_on_assistant_messages` 重复；回放由协议与显式 compat 决定。拒绝。
- **保留只读 v1 解析器。** 历史材料仍需双类型、双测试和双故障语义。拒绝。
- **在 Harness 内保留旧 `Message` 作为内部投影。** 会继续要求每个消费者识别两套类型。拒绝。
- **迁移旧上下文轮次到 transcript。** 旧消息经过旧投影后仍可能损失结构，且没有保留价值；直接清空并从冷启动重建更诚实。拒绝。
- **只删 v1 持久化，不删 `Request` 类型。** `Request` 仍会扩散到辅助请求和 Web 调用。拒绝。

## Consequences

- 持久化材料是协议无关 transcript，历史回放、管理端读取和 WarmSession 前缀共享同一个 transform 边界。
- Harness 的模型可见边界只使用 `TranscriptMessage`；旧 `Message`、`Request`、`Reasoning` 与 `ToolResult` 类型已删除。
- 显式 compat 与生成配置身份增加配置面；配置漂移通过冷启动显式暴露，而不是按模型名猜测。
- 缓存是 best-effort；未命中不重试、不改变事实。短前缀可能达不到供应商最小缓存长度。
- Chat 与 Responses 的工具结果图片是明确文本降级，不是原生图片输入；Anthropic 保留图片块。
- 推理内容可能包含敏感信息或过时计划；进程内保留和材料读取继续受原权限与保留期约束。
- 迁移不可逆：旧模型材料与旧上下文轮次被删除，现有会话从冷启动重建。
- 跨模型丢弃 thinking 会降低连续性；WarmSession 仍可能在请求身份变化时冷启动。

## Verification

- 协议、目录与生成：[Models](../../../architecture/models.md#协议与目录)、[生成与重试](../../../architecture/models.md#生成与重试)。
- 失败域：[tests/README.md](../../../../tests/README.md) 的 `tests/core/models/`、`tests/core/harness/`。
- 静态边界：[check_architecture.py](../../../../scripts/check_architecture.py)、`python3 scripts/check_docs.py`。

## Conditions to reconsider

- 新增供应商无法用当前 transcript、compat 或 reasoning/cache 选项表达。
- 需要跨供应商 handoff、OAuth、deferred response 或 cache warming。
- 缓存命中成为成本关键，需要显式前缀管理或供应商专用预热。
- 旧材料需要保留或可读，而当前迁移策略会丢弃。
