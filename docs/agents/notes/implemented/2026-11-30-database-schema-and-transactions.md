# 数据库基线、事务与实例租约

**Status:** implemented
**Date:** 2026-11-30
**Owner:** [数据库](../../../architecture/platform-infra.md#数据库)
**Related decisions:** [应用边界与显式组装](2026-11-30-application-boundaries.md)、[运行时生命周期与资源保留](2026-11-30-runtime-lifecycle.md)

## Problem

SQLite 连接曾保持默认 journal mode。`DbWriteGate.read()` 没有显式数据库事务；pysqlite 只在 DML 前隐式 `BEGIN`，同一读取周期内的多次 `SELECT` 可能看到不同快照。写事务使用普通 `BEGIN`，两个写者在锁升级时才发生 busy，等待行为不可控。

运行实例只持有共享数据库租约。共享租约允许在线备份与检查，但不能单独表达“当前只有一个运行时实例”。直接改成独占租约又会阻止文档承诺的在线维护。

数据库 schema 曾保留 `0001–0048` 迁移链。测试和代码必须长期维护历史 schema、旧 reader 和逐版本迁移测试；启动时自动检测旧 schema 并重建又有误删风险。

## Decision

- `Database` 拥有 SQLite 路径、WAL 异步引擎、读写会话和迁移入口；`DbWriteGate` 是唯一写事务入口。
- 读会话使用显式 `BEGIN` 保持同一快照；写会话使用 `BEGIN IMMEDIATE`，在开始升级锁前暴露 busy。
- 运行实例持独占 `.instance.lock`；数据库 `.lock` 继续以共享模式允许在线备份、检查和只读维护。兄弟锁协调离线维护与运行进程；独占租约拒绝硬链接别名，避免未确认的离线范围。
- schema 由单一 Alembic canonical baseline 统一管理；迁移必须唯一 head。旧 revision 被拒绝，不原地升级。
- 业务数据重建使用显式 reset；普通启动只升级已初始化数据库并检查唯一 head，不自动检测旧 schema 并重建。
- reset 删除数据库中的消息、记忆、运行记录、访问策略、维护记录等业务事实，也删除请求、附件、回复规则、模型缓存和扩展环境。
- 配置、管理员凭据、Credentials 与已部署 WebUI 保留；reset 后仍可登录并启动。备份保留在 `data/backups`，包含旧业务数据与凭据，按敏感数据管理。
- 更新记录、数据库维护备份和操作日志按保留窗口清理；超过窗口的记录需要手工备份或显式恢复材料。
- 提醒关闭有预算；无法确认的发送保留 unknown 语义。journal 崩溃恢复后从最后一条完整记录继续追加。

明确不承诺：

- 停留在旧 revision 的数据库可原地升级。
- reset 后保留旧扩展 operation、旧更新记录字段或旧事件字段。
- 两个运行时实例同时通过数据库访问。
- 在线维护可以修改运行实例独占的数据库内容。

## Alternatives considered

- **只调用 SQLAlchemy `Session.begin()`。** pysqlite 仍可能不在纯 `SELECT` 前发出 `BEGIN`；实测同一读取周期仍会看到并发写入后的新值。拒绝。
- **运行实例直接持数据库独占租约。** 能阻止双实例，但会让 `db backup`、`db check` 和只读维护在应用运行时失败。拒绝。
- **所有 closer 统一硬超时。** 更新可能正在源码或依赖切换中，取消会把可恢复状态变成未确认中断。拒绝。
- **保留 `0001–0048` 迁移链。** 测试和代码必须长期维护历史 schema 与逐版本迁移，和单实例内部项目不匹配。拒绝。
- **启动时自动检测旧 schema 并重建。** 误删风险和不可预期重启后果不可接受。拒绝。
- **只删数据库，不清扩展环境和更新记录。** 会留下混合状态。拒绝。
- **全部清空，包括配置和凭据。** 会使实例无法登录并丢失模型密钥。拒绝。
- **永久保留所有更新记录和备份。** 磁盘占用无界，且这些材料不是业务事实。拒绝。

## Consequences

- 旧数据库不再原地升级；升级到该版本前必须备份并执行显式 reset。停留在旧 revision 的数据库会被 revision 校验拒绝。
- reset 会删除全部业务事实；保留配置、凭据和已部署 WebUI，因此 reset 后仍可登录并启动。
- 两个运行时实例不能同时通过数据库访问；在线备份、检查和只读 CLI 仍可运行。
- 超过最近保留窗口的更新不能再依赖自动 SQLite 备份恢复；需要手工备份或显式恢复材料。
- 数据库文件使用 WAL，`-wal`/`-shm` 与实例锁文件属于受保护资源；备份 API 包含已提交 WAL 内容。
- schema 变更只需要维护一个 baseline 和后续增量 migration；测试不再覆盖历史 revision。

## Verification

- 事务、租约、备份与维护：[数据库](../../../architecture/platform-infra.md#数据库)、[失败与恢复](../../../architecture/application.md#失败与恢复)。
- 失败域：[tests/README.md](../../../../tests/README.md) 的 `tests/core/storage/`。
- 静态边界：[check_architecture.py](../../../../scripts/check_architecture.py)、`python3 scripts/check_docs.py`。

## Conditions to reconsider

- 出现多运行时实例共享数据库、在线 schema 迁移或跨实例写协调的真实需求。
- reset 范围需要保留或迁移业务事实，而不是从空基线开始。
- 保留窗口无法满足恢复、审计或磁盘预算。
- 数据库引擎或迁移工具变更，使当前 WAL、租约或唯一 head 约束不再成立。
