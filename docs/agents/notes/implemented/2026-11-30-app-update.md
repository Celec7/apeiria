# 应用更新通道、验证闸门与回滚

**Status:** implemented
**Date:** 2026-11-30
**Owner:** [应用更新](../../../architecture/extensions-updates.md#应用更新)
**Related decisions:** [扩展包与入口生命周期](2026-11-30-extension-lifecycle.md)、[运行时生命周期与资源保留](2026-11-30-runtime-lifecycle.md)、[数据库基线、事务与实例租约](2026-11-30-database-schema-and-transactions.md)

## Problem

应用更新曾同时承担 Git 目标选择、候选预检和停服切换；GitHub Release 目录、发布说明和资产缓存；独立前端发布归档、活动指针、保留窗口和失败记录；12 种更新状态、attention、accept-unresolved 和通用操作保留。

这些责任来自“发布驱动的应用更新”和“前后端配套发布”的早期设计。当前需求已经更明确：

- 只支持 Git 源码部署；容器和其他部署方式不提供应用内更新。
- Web 是主入口，CLI 必须简洁可用，并支持交互式与无人值守模式。
- `stable` 通道读取 GitHub Release，不要求运行更新机器安装 Node/pnpm；`dev` 通道从 Git commit 构建前端。
- 更新失败必须自动回到更新前状态，包括数据库。
- 更新期间 Web 不应完全断开；需要可轮询的更新状态。

旧实现还有两个安全性缺口：旧实例退出后 `Restart` 的 pre-exec 钩子只能完成切换，新实例启动失败时没有进程负责自动回滚；正常启动路径可能在健康检查完成前接受业务事件，自动恢复数据库会丢失新版本已写入的数据。

## Decision

- 应用内更新只支持 Git 工作区。容器、源码压缩包和其他复制方式不提供更新入口，由外部流程重建或替换。
- 通道：`stable` 使用 Git tag 和 GitHub Release 附带的 `apeiria-webui.zip`，校验摘要、后端版本和 source revision，不需要 Node/pnpm；`dev` 从目标 commit 构建 `webui/dist`，需要 Node/pnpm，Web 入口固定选择远端 `origin/main` 作为目标。
- `inspect/` 读取 Git 状态、引用、差异和 GitHub Release；`service.preview()` 在临时 worktree 中复制运行材料、同步锁定依赖、同步扩展环境、准备前端并执行 `preflight`。
- 用户确认后写入 `data/updates/<id>/record.json`，启动 detached updater，然后正常关闭。
- updater 备份数据库和旧 `webui/dist`，checkout 目标 commit，执行 `uv sync --locked` 和 `ext sync`，安装前端并启动新实例。
- 新实例在验证态完成迁移、owner 组装、插件/Adapter 加载和健康检查；业务事件由 `UpdateGate` 关闭，`DbWriteGate` 拒绝业务写，启动迁移和 owner 组装仍允许。
- updater 确认健康后写入 `committed`，新实例打开业务闸门；成功或回滚后清理 pending marker。
- 阶段只有 `prepared`、`applying`、`verifying`、`committed`、`rolled_back` 和 `failed`。不存在通用 attention、accept-unresolved 或前端独立发布状态。
- `committed` 之前的失败自动恢复：源码回到 `base_commit`；`uv sync --locked` 和 `ext sync` 重建依赖与扩展环境；恢复旧 `webui/dist`；恢复更新前 SQLite 备份；启动旧实例并写入 `rolled_back`。
- `committed` 之后的运行失败不自动恢复数据库；已有新业务事实时由操作者显式选择 `--restore-db`。回滚失败保留 `failed` 记录和现场，不自动重试。
- 更新期间 updater 在原 `host:port` 提供最小状态页。进入 updater 前生成一次性更新会话 token：浏览器收到明文并写入 `sessionStorage`，记录只保存 SHA-256 摘要，TTL 为 10 分钟。状态接口只读，使用 `X-Apeiria-Update-Token`，不使用 URL 或日志传递 token。
- Web 入口：「维护 → 系统更新」，选择通道、预览、确认并读取更新状态。CLI 支持 `apeiria update`、`--check`、`--yes`、`--channel dev --target <ref>`、`--status`、`--rollback`；运行实例通过私有 Unix socket 接手 CLI 审批。
- stable 的 GitHub Release 元数据直接从 GitHub 读取；`apeiria.updates.github_mirrors` 只用于发布资产下载，下载结果必须匹配 GitHub 元数据中的 SHA-256。镜像不能替代元数据信任源。
- 更新不强制丢弃用户改动；冲突和未知来源要求操作者显式处理。更新期间由 updater 持有单写锁。

明确不承诺：

- 容器、源码压缩包或其他非 Git 工作区支持应用内更新。
- 前后端独立发布或版本脱钩。
- `committed` 之后自动恢复数据库；需要显式 `--restore-db`。
- updater 崩溃后自动恢复；需要保留状态和人工核对。
- 状态页 token 过期后继续访问；TTL 为 10 分钟。
- 没有 GitHub 元数据访问的 stable 更新，或没有 Node/pnpm 的 dev 前端构建。
- 自动处理用户工作区冲突或丢弃本地改动。

## Alternatives considered

- **AstrBot 式 ZIP 覆盖更新。** 不读取 Git 状态，直接下载源码 ZIP 覆盖工作区；无法保留 Git provenance，会破坏脏工作区与本地提交，且没有核心源码回滚。拒绝。
- **只保留 CLI 停服更新。** 实现最小，但 Web 不是主入口，更新期间无法提供状态页，也不满足自动回滚需要的外部监督。拒绝。
- **继续使用 pre-exec 钩子完成全部更新。** 旧进程退出后没有进程监督新实例启动；新实例失败时无法自动回滚。拒绝。
- **只回滚源码和前端，不恢复数据库。** 无法满足更新失败后回到更新前状态；若新版本已迁移 schema，旧代码可能无法运行。拒绝。
- **允许新实例先接受业务流量，再恢复数据库。** 会把自动回滚变成数据丢失。拒绝。
- **stable 也从源码构建前端。** 会把 Node/pnpm 强加给 stable 部署。拒绝。
- **stable 使用 release source ZIP 作为核心源码。** 会让 `.git` 与磁盘不一致，退化为发布包覆盖更新。拒绝。
- **保留独立前端发布渠道。** 会重新允许前后端版本脱钩，并保留不应存在的选择与恢复路径。拒绝。

## Consequences

- Git updates 使用 stable/dev 双通道；stable 消费 tag + release 前端资产，dev 从固定 commit 构建前端。
- Preview 在隔离 worktree 中运行；失败不影响运行实例、数据库和前端。
- detached updater 拥有停服切换、数据库/旧前端快照和新实例启动；`UpdateGate`/`DbWriteGate` 在 `committed` 前关闭业务入口。
- `committed` 前的失败自动恢复源码、锁定依赖、扩展环境、旧前端和 SQLite 备份，再启动旧实例。
- `committed` 后的失败是普通运行时事故；数据库恢复需要显式 `--restore-db`。
- 更新状态页跨停服窗口存活；一次性 token 只有 10 分钟 TTL，且只存摘要。
- Web 是主入口；CLI 支持交互式与 `--yes`，通过私有 Unix socket 完成运行实例审批。
- 下载镜像只影响 release 资产字节；GitHub release 元数据仍是摘要和 provenance 源。
- 已知限制：updater 崩溃需要保留状态恢复；状态访问在 token TTL 后过期；stable 需要 GitHub 元数据访问；dev 需要 Node/pnpm；本地 CLI 控制 socket 是运行实例审批边界。

## Verification

- 通道、流程、回滚与状态页：[应用更新](../../../architecture/extensions-updates.md#应用更新)、[通道](../../../architecture/extensions-updates.md#通道)、[自动回滚](../../../architecture/extensions-updates.md#自动回滚)。
- 运维步骤：[部署与维护](../../../guides/operations.md)。
- 失败域：[tests/README.md](../../../../tests/README.md) 的 `tests/core/management/`。
- 静态边界：[check_architecture.py](../../../../scripts/check_architecture.py)、`python3 scripts/check_docs.py`。

## Conditions to reconsider

- 需要支持容器、源码压缩包或非 Git 工作区的应用内更新。
- 需要前后端独立发布或版本脱钩。
- 需要 `committed` 后自动数据库恢复或异地备份。
- 需要多实例更新协调、长于 10 分钟的状态访问或 updater 自动恢复。
- 需要私有仓库更新或非 GitHub 元数据源。
