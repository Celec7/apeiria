# 风险导向测试与运行位置

**Status:** implemented
**Date:** 2026-11-30
**Owner:** [测试目录](../../../../tests/README.md)
**Related decisions:** [Run 执行、事实与恢复](2026-11-30-run-execution-and-recovery.md)、[应用更新通道、验证闸门与回滚](2026-11-30-app-update.md)、[扩展包与入口生命周期](2026-11-30-extension-lifecycle.md)

## Problem

旧测试套件按实现文件和历史批次增长，提供了大量字段级和私有分支保护，但带来三个问题：

1. PR 反馈慢，失败定位需要穿过大量实现细节断言。
2. 测试经常引用私有方法、probe 计数、精确文案和内部字段形状，重构时大面积误报。
3. 平台 Adapter、插件命令和浏览器流程混在同一层，日常 PR 与夜间验证没有清晰边界。

运行位置也曾分为 fast、full、nightly 三层，并依赖 `schedule` 运行 nightly。仓库实际只有 push / pull_request 两个触发条件，nightly 与 full 指向同一组测试；发布工作流不运行 Python 测试。`tests/nightly/conftest.py` 的收集钩子还会对会话内所有测试加 `slow`，导致 fast 套件收集为零。

## Decision

- Python 核心测试放在 `tests/core/`，按能力与失败域分包：`smoke/`、`storage/`、`security/`、`messaging/`、`harness/`、`models/`、`management/`、`features/`、`plugins/`。每个包可继续按失败模式拆文件；不按源码文件镜像命名。
- 进入核心套件的条件至少满足一项：持久事实或数据库/文件内容；外部副作用及其已知、未知、失败状态；认证、授权、FQID 或密钥边界；进程重启、崩溃、WAL、锁竞争等恢复路径；owner 明确导出的公共契约。
- 不进入核心套件：私有 helper 返回值、probe 计数、调用次数；精确文案、默认值、字段排列和内部 payload 形状；组件渲染细节、API URL/请求体 wiring；只在重构时失败的测试。
- 真实使用 SQLite 文件、配置、owner、事件日志和 ASGI 应用。替身只用于模型 HTTP/供应商 SDK、平台 Adapter/SDK、`uv`、Git、进程替换、时钟和浏览器网络边界；不 mock 自己的 owner 或业务规则。
- 恢复测试必须真实中断进程、事务或锁，不用内部标记伪装恢复。幂等、重复投递、unknown 外部效果和恢复不重放是一等公民。
- 生产代码不提供测试专用 API。测试通过真实依赖、协议 fake 和公开读模型观察行为；需要观察内部结果时增加合法公开读模型，不增加测试钩子。
- 运行位置只分两层：`fast` 为 non-slow 测试，日常开发、PR、非 main 分支 push 运行；`full` 为全部测试，包括 `tests/nightly/` 与原生进程测试，在 main push、手动 `workflow_dispatch`、发布工作流和本地提交前运行。
- `tests/nightly/` 保留为慢速 golden 的分组；`slow` 标记只作用于该目录，不再对会话内其他测试生效。直接启动独立解释器或外部进程的测试显式标记 `e2e` 与 `slow`，不依赖 fixture 名推断。
- 发布工作流先运行完整套件，再打包并上传管理界面。默认 pytest 只启用并行分发；覆盖率只在完整 CI job 中显式开启，作为进程内诊断值。
- 架构规则由 `scripts/check_architecture.py` 在 CI 执行，不写成 pytest 源码扫描：owner 方法预算与函数长度、包入口导入方向与 capability 入口隔离、cast/`assert isinstance` 边界、公共 `__all__`、运行时 owner 白名单和导入重量、管理路由鉴权与生命周期调用边界。
- 覆盖率与 mutant 不作为数字承诺；关键不可逆路径由场景测试保护。事故后补对应失败域测试，而不是恢复整套旧用例。

明确不承诺：

- 包级分支覆盖率门禁，或“所有方法已覆盖”。
- 平台/插件/浏览器边缘行为在 PR 内全部发现；慢速 golden 只在完整套件运行。
- 组件渲染细节、API wiring、精确文案和内部字段形状的回归保护。
- 测试专用生产 seam、私有状态 monkeypatch 或内部标记伪装恢复。
- main 失败阻断合并；仓库当前无 branch protection 能力，main 失败依赖流程与发布门禁处理。

## Alternatives considered

- **保留约 1460 个 case。** 反馈慢、维护成本高，且大量断言实现细节。拒绝。
- **以 80% 包级分支覆盖为门禁。** 与最小风险套件冲突，会重新引入低价值测试。拒绝。
- **所有原生测试只放 nightly。** PR 失去不可逆路径和认证边界的快速反馈。拒绝。
- **完全删除 Adapter/插件测试。** 平台协议漂移无法在发布前发现。拒绝。
- **保留 nightly schedule。** 需要第三个运行位置和独立维护的触发条件；手动 `workflow_dispatch` 已覆盖临时全量验证。拒绝。
- **所有测试只在 nightly 运行。** 慢速回归在合并后才发现，反馈过晚。拒绝。
- **PR 运行完整套件。** 原生进程与 uv 测试使 PR 反馈时间明显变长。拒绝。
- **保留测试 seam。** 测试改动最小，但生产 API 继续被测试需求塑形。拒绝。
- **所有私有方法都移出 owner。** 会把类拆成贫血协作对象，降低内聚。拒绝。
- **测试直接 import 私有模块并断言内部状态。** 把测试与实现细节绑定，无法守住公开契约。拒绝。
- **为每个测试需求增加公开方法。** 会扩大契约，把测试关注点变成产品 API。拒绝。

## Consequences

- PR fast 套件保持秒级到十几秒；完整 Python 套件包含慢速 golden，约一分半或更长。
- 测试失败更接近真实故障：数据丢失、重复外部效果、权限绕过、恢复重放。
- 平台/插件/浏览器边缘行为有明确完整套件归属；fast 套件不覆盖这些慢路径。
- 新增测试有统一选择标准，不再按文件补齐。
- 失去大量 Adapter 字段排列、插件文案、组件 wiring 和私有分支保护。
- 分支覆盖低于早期设想，不能宣称“所有方法已覆盖”；关键路径靠场景测试。
- 前端只保留状态机和主流程；非关键页面交互依赖人工验收。
- 发布工件只有在完整套件通过后才生成；main 失败仍依赖流程与发布门禁。
- 测试不能通过生产 seam 塑造 API；部分行为需要新增合法读模型才能观察。

## Verification

- 测试结构、分层与编写原则：[测试说明](../../../../tests/README.md)。
- 静态策略：[check_architecture.py](../../../../scripts/check_architecture.py)、`python3 scripts/check_docs.py`。
- 运行命令与 CI 位置以 `tests/README.md` 和 `.github/workflows/` 为准；具体用例不在 ADR 中列举。

## Conditions to reconsider

- 完整套件在 main 上的耗时超过可接受范围，或慢速失败频繁阻塞发布。
- 仓库获得 branch protection 能力后，需要把 checks 与完整套件配置为必需检查。
- 覆盖率需要作为交付指标时，必须补子进程测量。
- 事故显示某类实现细节需要自动回归，或新增能力需要新的失败域。
- 需要跨实例、真实平台账号或长时 soak 测试。
