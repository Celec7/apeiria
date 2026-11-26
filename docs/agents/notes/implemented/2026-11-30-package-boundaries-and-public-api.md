# 包边界、公共 API 与类型边界

**Status:** implemented
**Date:** 2026-11-30
**Owner:** [架构地图](../../../architecture/README.md)
**Related decisions:** [消息事实、互动与资料](2026-11-30-message-facts.md)、[独立模型服务与调用结算](2026-11-30-model-service.md)、[工具 API 与生命周期](2026-11-30-tool-api.md)

## Problem

能力包曾把 owner、值类型、协议、实现协作者、SQL 和测试 seam 混在根入口与顶层文件。消费者导入短路径时会加载 SQLAlchemy、httpx 或运行时 owner；测试专用 property、方法和参数进入生产 API；同一个 owner 被多个消费者注入具体类型，生命周期和内部协作者无法隐藏。

内容读取曾返回 `(Attachment, BinaryIO)`，调用方可以遗忘 close；类型边界曾用 `Literal` + `cast` 或重复 `isinstance`，非法持久化值静默通过；`assert isinstance` 被当作运行时窄化。

包入口还保留过 `_LAZY`/`__getattr__` 与兼容别名，移动实现时留下旧路径 shim。这些机制让“谁是公开契约、谁拥有生命周期、谁可以构造 owner”无法从目录和类型判断。

## Decision

- 能力包按能力 owner 和变化原因组织；顶层文件是地图，不是实现仓库。共享状态、资源、生命周期和不变量使用内聚 owner；纯规则、格式转换和算法使用顶层函数。
- 根入口 `__init__.py` 是公共契约，只做导入与 `__all__`；不导出 owner 类、不包含函数/类定义、不保留下划线模块级名称或动态导出。owner 从定义模块显式导入，只由组装根、CLI 工厂和测试夹具构造。
- 跨能力消费者依赖窄协议，按调用者职责和变化原因拆分；不为单方法需求发明无独立生命周期的协议。公开协议不包含 `start`、`close`、`apply_settings`、`records` 或测试 seam。
- 应用内部模块通过构造器接收协议，不通过全局访问器获取依赖。聚合协议只用于插件扩展、管理端和真实跨域编排。
- 内容读取返回单一所有权对象，调用方通过异步上下文管理器使用；不暴露裸 `BinaryIO`，不提供 tuple `open()`。上下文退出、异常、取消均关闭句柄；Web `FileResponse` 接管内容并在成功、断开或传输失败后关闭。
- 持久化闭集使用显式 `Literal` 别名与集中 `TypeAdapter`；DB row 在读取边界解析。不可信 JSON 由单个 `TypeAdapter`/Pydantic 模型解析，同一 payload 不在多个函数重复 `isinstance`。
- 公开模块与业务模块禁止 `cast`；`cast` 只允许出现在 SDK/JSON/原生事件等明确边界模块，并有注释。`isinstance` 只允许出现在边界；联合判别使用 `match` 与 `typing.assert_never`。禁止用 `assert isinstance` 做运行时窄化。
- 公开签名不出现裸 `Any`；JSON 使用 `JsonValue`，不可信输入先以 `object` 接收再校验。
- 生产代码不提供测试专用 API；测试通过真实依赖、协议 fake 和公开读模型观察行为。私有方法可以保留，只要只操作本类状态、维护同一不变量、没有独立生命周期。
- 删除无消费者实现面、零消费者协议、未传入参数、旧 head、兼容别名和旧路径 shim。移动实现时不留转发页；外部 import 通过新路径迁移。
- 包入口纯净、import graph、owner 构造范围和 cast 政策由 AST/静态检查守住；公共 import 路径保持稳定，内部实现路径可以直接迁移。

明确不承诺：

- 根入口导出 owner 类或生命周期方法。
- 公开协议覆盖测试需求或成为内部协作者的镜像。
- 裸文件句柄、tuple `open()` 或调用方自行管理 close。
- 公开模块和业务模块使用 `cast`，或用 `assert isinstance` 做运行时窄化。
- 旧路径 shim、兼容别名或转发页。
- 测试专用生产 seam。

## Alternatives considered

- **只继续修协议，不移动文件。** 目录仍不能回答“新代码放哪里”。拒绝。
- **为了减少文件数合并模块。** 会把读取、写入、平台边界和生命周期混在一起。拒绝。
- **把所有能力拆成独立运行时服务。** 复制 gate、通知、缓存和关闭顺序，违反单 owner 决策。拒绝。
- **把所有公共子包都改成惰性导入。** 重新引入隐藏加载机制。拒绝。
- **继续注入具体 owner。** 消费者继续依赖生命周期和内部协作对象，测试 seam 无法删除。拒绝。
- **只保留全局自由函数。** 所有操作依赖进程全局状态。拒绝。
- **直接私有化 owner 模块。** 组装根、CLI 与测试构造会使用私有 import，收益主要是命名约定。拒绝。
- **保留 tuple `open()` 并加强文档。** 调用方仍可遗忘 close，所有权不清晰。拒绝。
- **返回同步 `with` 句柄。** owner 获取是异步的；异步上下文与现有 API 一致。拒绝。
- **只返回 async iterator。** Web 需要文件名、大小、媒体类型和 `Content-Disposition`；单独查询元数据会引入两次读取和竞争。拒绝。
- **让 Web 自己管理裸句柄。** 把资源所有权推给调用方，正是当前问题。拒绝。
- **保留 lazy 根入口 / 根入口 eager 导入 owner / 根入口保留全部类型。** 入口继续混合清单与加载机制，或让纯类型加载运行时协作对象。拒绝。
- **保留 `Literal` + `cast` / 所有闭集改 `StrEnum` / 所有 `isinstance` 改 Pydantic / 全量运行时验证每个值。** 分别让非法值静默通过、增加转换噪音、丢失协议语义或重复校验。拒绝。
- **保留测试 seam / 所有私有方法都移出 owner / 测试直接 import 私有模块 / 为每个测试需求增加公开方法。** 分别让测试塑造生产 API、制造贫血对象、绑定实现细节或扩大产品契约。拒绝。

## Consequences

- 公共 import 只加载值类型、协议和访问器；owner 构造集中在组装根、CLI 和测试夹具，生命周期与内部协作者可隐藏。
- 消费者依赖窄协议，测试和组合能力增强；但每个消费者需要选择协议，类型声明成本上升。
- 内容读取所有权清晰，取消和异常路径不泄漏句柄；Web 流式响应需要跨 `__call__` 生命周期正确持有内容。
- 持久化闭集和不可信 payload 在边界解析，非法值显式失败；边界解析集中后，单点失败会影响整类 payload，必须保留错误码与失败关闭语义。
- 公开 API 出现破坏性收缩；外部扩展按根入口导入被删符号时需要改到定义模块。项目当前不做外部兼容，接受一次性迁移。
- 生产代码不再为测试保留钩子；部分行为需要新增合法读模型才能观察。
- 删除旧 shim 和兼容别名后，旧 import 不再工作；路径迁移必须与新实现同批完成。
- SDK TypedDict 与运行时构造存在不可消除差异；少量 `cast` 仍存在，必须限制位置而不是假装归零。

## Verification

- 包布局、owner、边界与落点：[架构地图](../../../architecture/README.md)、[测试说明](../../../../tests/README.md)。
- 静态检查：[check_architecture.py](../../../../scripts/check_architecture.py)、`python3 scripts/check_docs.py`。
- 公共入口、import graph、cast 政策与 owner 白名单由架构脚本和入口测试守护；具体命令以 `tests/README.md` 与 `webui/README.md` 为准。

## Conditions to reconsider

- 能力包顶层被迫承载实现，或新增能力没有唯一目录落点。
- 公开协议开始混合读取与创建/持久化副作用，或需要单方法协议的真实生命周期。
- 内容读取出现跨请求持有、背压或非文件资源，异步上下文所有权不再适用。
- 类型边界需要支持新的 wire/SDK 形态，现有 `Literal`/`TypeAdapter`/`cast` 政策无法表达。
- 需要恢复外部 import 兼容或旧路径 shim。
