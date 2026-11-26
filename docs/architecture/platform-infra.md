# 平台与基础设施

读者：平台维护者。范围：内置插件、平台身份与能力、数据库、配置、CLI 和共享文本工具。

## 内置插件

`apeiria.plugins` 是普通原生插件的能力包集合，由 NoneBot 加载，不是第二套插件框架。`app_dependencies.BUILTINS` 声明随应用提供的插件：

| 插件 | 职责 |
| --- | --- |
| `help` | 帮助菜单、插件目录和帮助工具 |
| `ai` | Agent 控制命令与状态入口 |
| `admin` | 实例管理命令、认领与重启入口 |
| `requests` | 好友/群请求处理 |
| `repeater` | 复读行为 |
| `replies` | 关键词回复规则 |
| `relay` | 消息转发 |
| `revoke` | 撤回与撤回效果 |
| `reminders` | 固定提醒命令 |
| `agent_tasks` | 定时 Agent 任务命令 |
| `sudo` | [授权后以指定身份提交原生消息](../guides/operations.md#执行-sudo) |

`APP_DEPENDENCIES` 声明应用自身依赖的原生模块（Alconna、Uninfo）；禁用规则不能覆盖它们。每个插件按自身状态和变化原因组织，文件多不是拆分理由。

## 平台

- `PlatformIdentity` 表示 `platform:subject` 全限定身份；平台名为 Adapter 命名空间，拒绝裸数字 ID。
- `platforms.spec_for()` 从平台包读取 `AdapterSpec`；`actions_for()` 与 `content_for()` 解析 Base/Delta 动作和只读内容 reader，缺失平台模块时回退 Base-only。
- `PlatformActions` 是 send/recall/react/poke/feedback/query 的跨平台动作边界；`ObservationOps`、`RequestOps`、`RevokeOps`、`InteractionOps` 是各自的窄职责，失败必须保留已知/未知语义，不盲目重放。
- `messaging.adapters.markdown.markdown_segment()` 按 `ContentSpec.dialect` 投影原生 Markdown 片段，不拥有消息历史。
- 平台请求值对象位于 `messaging/adapters/request_contracts.py`；插件只拥有工作流和持久化状态。
- QQ 的官方字段差异由 `messaging/adapters/platforms/qq/supplement.py` 的幂等本地补丁处理；群管理和入群申请分别通过 `GroupOps`、`RequestOps` 暴露。

## 数据库

- `Database` 拥有 SQLite 路径、WAL 异步引擎、读写会话和迁移入口；`DbWriteGate` 是唯一写事务入口。
- 读会话使用显式 `BEGIN` 保持同一快照；写会话使用 `BEGIN IMMEDIATE`，在开始升级锁前暴露 busy。
- `lease()` 用兄弟锁协调离线维护与运行进程；运行实例另持独占 `.instance.lock`，数据库 `.lock` 继续以共享模式允许在线备份与检查。独占租约拒绝硬链接别名，避免未确认的离线范围。
- Alembic canonical baseline 统一管理 schema；迁移必须唯一 head。
- `db.backups.AutomaticBackups` 拥有主数据库与配置的周期快照：每天最多一次，保留最近 7 份成功快照；数据库通过 SQLite backup API 生成一致性副本，配置包含 `config.yaml` 和 `admin.json`。附件、插件数据库、日志、更新包和旧备份不纳入。失败只记录日志，不删除上一份成功快照。
- `db.maintenance` 保留显式 CLI 检查、备份、checkpoint、回收和恢复；应用不自动 VACUUM，管理页不提供在线恢复。

## 配置

`data/config.yaml` 是唯一主源，保留四个块：

| 块 | 内容 |
| --- | --- |
| `nonebot` | NoneBot 原生配置、驱动、主机端口和超级用户 |
| `plugins` | 插件包分组、原生入口、加载策略和参数 |
| `adapters` | 适配器包分组、原生入口和参数 |
| `apeiria` | 模型、Harness、WebTools、数据库路径、附件 TTL 和附件主机 |

`config_version` 固定为 2。`plugins` / `adapters` 按发行包分组，每个入口声明 `load`（`enabled`、`dependency`、`disabled`）和 `config`。适配器必须显式选择启用或关闭；同一原生入口只能属于一个配置组，来源未确认的配置不会被接受。

`config` 提供原样读取、解析、校验、保存和 JSON schema。`save` 基于 revision 拒绝并发覆盖；WebUI 表单与文件编辑共享同一主源。密钥不写入 YAML，模型和 WebTools 凭据存于加密凭据库。

## CLI

| 命令组 | 责任 |
| --- | --- |
| `init` / `run` / `password` / `preflight` | 初始化、运行、管理员凭据和预检 |
| `config` | 原样显示与校验配置 |
| `db` | 初始化、升级、检查、备份、checkpoint、回收、恢复和重建 |
| `ext` | 扩展环境、安装、移除、更新、需求、状态、版本和商店查询 |
| `updates` | Git 状态、引用、预览、历史、远端刷新、操作记录和验证 |
| `attachments` | 附件只读列表与统计；不提供删除或清理 |
| `frontend` | 管理界面归档打包与状态 |
| `logs` / `doctor` | 保留日志读取与只读诊断 |
| `reset` / `superusers` | 业务数据重建与全限定超级用户授权 |

命令只编排 owner 或公开工厂，不复制业务规则；完整参数以 `--help` 为准。

## 共享文本

`apeiria.text` 只提供分词值和纯函数，供记忆与检索复用，不形成能力依赖，也不持有状态。

## 失败与安全

- 配置、数据库或扩展项目不一致时启动失败，不带着未确认状态继续服务。
- 扩展环境写入由单写锁串行化；独立 `.apeiria` 项目与主应用依赖隔离。
- 管理端和插件只能通过 owner 的公共入口读取或写入，不导入内部表模型。
- 平台动作结果未知时保留未知状态，由上层决定是否核对，不自动重试。

## 决策

| 决策 | 内容 |
| --- | --- |
| [配置主源与包组格式](../agents/notes/implemented/2026-11-30-configuration-authority.md) | YAML 主源、revision、包组唯一、迁移前置 |
| [跨平台身份与授权](../agents/notes/implemented/2026-11-30-identity-and-authority.md) | FQID、SUPERUSER 兼容、认领、Access 独立 |
| [平台适配器与能力边界](../agents/notes/implemented/2026-11-30-platform-adapters.md) | Base/Delta、窄职责、内容 traits、QQ 补丁 |
| [数据库基线、事务与实例租约](../agents/notes/implemented/2026-11-30-database-schema-and-transactions.md) | 单一 baseline、显式 reset、WAL、租约 |

## 变更落点

| 需求 | 位置 |
| --- | --- |
| 新增内置插件 | `plugins/<name>/`，同步 `app_dependencies.py` |
| 平台身份或中立值 | `platforms/` |
| 平台支持、动作、内容或 Markdown | `messaging/adapters/platforms/` |
| 数据库资源、迁移或维护 | `db/`、`db/maintenance.py`、`db/backups.py` |
| 配置 schema、保存或扩展入口 | `config/`、`extension_entries.py` |
| 新增 CLI 命令 | `cli/` |
| 共享分词 | `text/` |
