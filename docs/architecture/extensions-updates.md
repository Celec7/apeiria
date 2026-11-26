# 扩展与更新

读者：扩展与发布维护者。范围：独立扩展环境、安装/更新、原生加载策略，以及应用 release 的检查、执行和恢复。ADR 记录取舍，本页只描述当前流程。

## 扩展

`Extensions` 拥有实例扩展根目录和单写锁。所有安装、卸载、更新和来源切换都经过它进入，不直接拼接内部模块。

### 环境

- `Environment` 拥有 `.apeiria/` 下的独立 uv 项目：`pyproject.toml`、`uv.lock`、`.venv` 和本地复制安装所需的 wheel。
- 扩展依赖与应用依赖隔离；应用依赖由 `app_dependencies` 保护，不能被普通禁用规则覆盖。
- 环境检查报告锁文件缺失、依赖漂移和本地归档问题；清单读取失败单独报告，不伪装成空列表。
- 写入由兄弟锁串行化。
- 启动前按当前应用共享版本刷新约束并重新锁定；无法对齐时启动失败，不加载不一致环境。
- 来源支持 PyPI/index、GitHub、wheel、本地项目（复制或 editable）；安装结果返回发行包、版本和入口候选。

### 库存与加载

| 模块 | 责任 |
| --- | --- |
| `inventory/` | 只读库存、发行包、模块归属、版本和更新候选 |
| `activation/` | 原生入口发现、`load` 策略和 NoneBot 加载 |
| `install/` | 安装、卸载、更新、需求与来源变更 |
| `runtime/` | 扩展任务、运行状态和后台作业 |
| `status/` | 环境、入口和运行事实的只读投影 |

加载策略：

- `enabled`：明确启动并加载。
- `dependency`：只作为其他入口的依赖，不主动启动。
- `disabled`：禁止导入。
- 适配器必须显式选择启用或关闭；入口必须登记在已确认的包组中。
- 同一原生入口只能属于一个配置组；发行包名会规范化并拒绝重复归属。

安装或切换来源后通常需要重启应用才能加载新代码；管理页显示环境的当前状态，不承诺热加载未安装模块。

## 应用更新

`Engine` 拥有 Git 状态读取、候选预览和更新接入；detached updater 拥有停服后的源码切换、依赖同步、前端安装和自动回滚。

### 通道

| 通道 | 核心源码 | 前端 | Node/pnpm |
| --- | --- | --- | --- |
| `stable` | Git tag | GitHub Release 的 `apeiria-webui.zip`，校验摘要、后端版本和 source revision | 不需要 |
| `dev` | commit；branch 在预览时固定为 commit | 从目标源码构建 `webui/dist` | 需要 |

stable 的 GitHub Release 元数据直接从 GitHub 读取；`apeiria.updates.github_mirrors` 只用于发布资产下载，下载结果必须匹配 GitHub 元数据中的 SHA-256。镜像不能替代元数据信任源。

### 流程

1. `inspect/` 读取 Git 状态、引用、差异和 GitHub Release。
2. `service.preview()` 在临时 worktree 中复制运行材料、同步锁定依赖、同步扩展环境、准备前端并执行 `preflight`。
3. 用户确认后，应用写入 `data/updates/<id>/record.json`，启动 detached updater，然后正常关闭。
4. updater 备份数据库和旧 `webui/dist`，checkout 目标 commit，执行 `uv sync --locked` 和 `ext sync`，安装前端并启动新实例。
5. 新实例在验证态完成迁移、owner 组装、插件/适配器加载和健康检查；业务事件由 `UpdateGate` 关闭。
6. updater 确认健康后写入 `committed`，新实例打开业务闸门；成功或回滚后清理 pending marker。

阶段只有 `prepared`、`applying`、`verifying`、`committed`、`rolled_back` 和 `failed`。不存在通用 attention、accept-unresolved 或前端独立发布状态。

### 自动回滚

`committed` 之前的失败自动恢复：

- 源码回到 `base_commit`；
- `uv sync --locked` 和 `ext sync` 重建依赖与扩展环境；
- 恢复旧 `webui/dist`；
- 恢复更新前 SQLite 备份；
- 启动旧实例并写入 `rolled_back`。

`committed` 之后的运行失败不自动恢复数据库；已有新业务事实时由操作者显式选择 `--restore-db`。回滚失败保留 `failed` 记录和现场，不自动重试。

### 状态页

更新期间 updater 在原 `host:port` 提供最小状态页。进入 updater 前生成一次性更新会话 token：浏览器收到明文并写入 `sessionStorage`，记录只保存 SHA-256 摘要，TTL 为 10 分钟。状态接口只读，使用 `X-Apeiria-Update-Token`，不使用 URL 或日志传递 token。

### 入口

- Web：「维护 → 系统更新」，选择通道、预览、确认并读取更新状态。`dev` 通道固定选择远端 `origin/main`。
- CLI：`apeiria update`（交互式）、`--check`、`--yes`、`--channel dev --target <ref>`、`--status`、`--rollback`。

```sh
uv run apeiria update
uv run apeiria update --check
uv run apeiria update --channel dev --target <commit> --yes
uv run apeiria update --status
uv run apeiria update --rollback
```

## 失败与安全

- 扩展环境写入失败保留原清单和锁文件；venv 可能已部分更新，不声明回滚成功。
- 更新不强制丢弃用户改动；冲突和未知来源要求操作者显式处理。
- 更新期间由 updater 持有单写锁；新实例在 `committed` 前关闭业务入口。
- stable 前端资产校验路径、摘要、后端版本和 source revision；dev 构建失败在切换前中止。

## 决策

| 决策 | 内容 |
| --- | --- |
| [扩展包与入口生命周期](../agents/notes/implemented/2026-11-30-extension-lifecycle.md) | 包/入口正交、owner 边界、安装与投影 |
| [应用更新通道、验证闸门与回滚](../agents/notes/implemented/2026-11-30-app-update.md) | Git 通道、detached updater、自动回滚与状态页 |

## 变更落点

| 需求 | 位置 |
| --- | --- |
| 扩展安装、卸载或更新 | `extensions/install/` |
| 扩展环境或来源 | `extensions/environment/` |
| 库存、版本或更新候选 | `extensions/inventory/` |
| 入口发现或加载策略 | `extensions/activation/` |
| 扩展状态投影 | `extensions/status/` |
| Git、Release 和预览检查 | `updates/inspect/`、`updates/service.py` |
| 更新记录、token、状态页和闸门 | `updates/records/` |
| 停服切换、验证与回滚 | `updates/execution/` |
| 管理端扩展/更新入口 | `web/routes/extensions.py`、`web/routes/updates.py` |
