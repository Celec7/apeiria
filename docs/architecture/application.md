# 应用生命周期与基础设施

读者：宿主维护者。范围：进程入口、启动顺序、生命周期、部署、重启、日志、诊断和共享文件/进程工具。

## 进程入口

`apeiria` 是 Click 入口，`--cwd` 指定应用目录，`run` 启动原生 NoneBot 应用和管理界面。仓库根 `bot.py` 作为 nb-cli 约定入口，等价于以自身目录执行 `apeiria run`。

`--cwd` 始终是应用目录，代码、`data/`、`plugins/` 和 `.apeiria/` 使用同一根目录。容器通过 `APEIRIA_DEPLOYMENT=container` 或 `/.dockerenv` 识别；容器镜像由外部构建和更新。

## 启动顺序

```mermaid
flowchart TD
  A["apeiria run"] --> S["扩展环境 reconcile"]
  S --> B["app.configure"]
  B --> C["校验 NoneBot 版本与配置"]
  C --> D["读取管理员凭据"]
  D --> F["Plan: 数据库 upgrade"]
  F --> G["扩展环境 attach"]
  G --> H["nonebot.init"]
  H --> I["插件导入策略 + 适配器加载"]
  I --> J["assemble 构造 owner"]
  J --> K["加载原生插件 + 绑定内置能力"]
  K --> L["driver.run"]
```

`startup.Plan` 先校验依赖图再串行执行。数据库升级在 NoneBot 初始化之前；已有扩展项目在启动前按当前应用共享版本 reconcile，一致时只 attach。组装平面见[架构地图](README.md#运行平面)。

## NoneBot 兼容边界

Apeiria 只适配 NoneBot 2.5 的私有接口：`nonebot.require`、`Matcher.check_perm` / `check_rule`（classmethod）、`Matcher.simple_run`、`SuperUser.__call__`、`matchers.provider` / `set_provider`。`apeiria/compat.py` 在启动前验证版本窗口和这些形状；`apeiria/superusers/native.py` 与 `apeiria/messaging/native/dispatch.py` 安装补丁。

升级 nonebot2 时：

1. 提升 `pyproject.toml` 的版本上限，运行 `tests/compat/` 与 `tests/test_compat.py`。
2. 补丁点变化时同步 `compat.py`、两个 native 模块和本清单。
3. 保留缺失 seam 的失败用例，不接受只验证存在性的检查。

## 生命周期

- 组装完成后，访问器绑定 `Messages`、`Models`、`Reminders`、`Harness` 与只读检查。
- 组装阶段只构造 owner；后续 Plan 步骤失败时解除访问器绑定并关闭已创建的 watcher，不把半组装状态带入重试。
- NoneBot startup 钩子依次启动日志、访问日志、数据库、模型、设置写入、附件、WebChat、提醒、控制服务、WebTools 和可选源码监视器；自动备份在应用 lifespan 中启动并在数据库关闭前停止。
- FastAPI lifespan 用 `AsyncExitStack` 持有资源；启动 `Harness` 和待验证更新的业务闸门，然后让原生 lifespan 运行；退出时闸门先于 `Harness` 关闭。
- 退出时按逆序关闭 owner，最后解除访问器绑定；提醒在数据库关闭前完成结算，插件关闭钩子只作幂等兜底。启动或关闭异常写入 `Restart.error`，用于决定是否替换进程。
- 恢复只依赖持久事实：未结算 Run、后台工具任务、定时任务和更新记录都在启动时重新读取；内存队列不重放。

## 部署与重启

- 应用内更新只支持 Git 工作区。容器、源码压缩包和其他复制方式不提供更新入口，由外部流程重建或替换。
- `stable` 使用 Git tag 和 GitHub Release 附带的 `apeiria-webui.zip`；`dev` 从目标 commit 构建 `webui/dist`。管理界面只读取当前源码树构建出的静态目录。
- `Restart` 先请求原生关闭，资源释放后使用当前解释器和原始参数替换进程；失败保留错误，不伪造已重启状态。
- `--reload` 启动源码监视器，变更请求重启；更新 marker 存在时抑制自动重启，避免与更新流程竞争。

## 共享基础设施

| 模块 | 责任 |
| --- | --- |
| `files.py` | 私有文件的进程锁、原子写入与 fsync；读取句柄生命周期由调用方关闭 |
| `process.py` | 子进程组执行、流式输出、每流捕获上限和可选 timeout |
| `lifecycle.py` | `settle` / `drain`：等待 owner 工作完成后再传播或忽略取消 |
| `failure.py` | 后台循环连续失败升级：阈值前 warning，达到阈值后 error 并保留异常 |
| `journal.py` | 单个操作字节上限、可按字节游标读取；下一次写入前丢弃崩溃留下的半行 |
| `logs.py` | 轮转运行日志、访问日志、有界游标读取和崩溃半行容错 |
| `diagnostics.py` | 不启动、不导入插件、不修复的只读前置检查 |
| `preflight.py` | 无适配器启动管理服务并验证 `/healthz` |

## 失败与恢复

- 数据库或扩展环境不可用时启动失败，不带着未确认的 schema/依赖继续运行。
- 更新过程由一个短暂的 detached updater 持有锁和记录；新实例在 `committed` 前关闭业务入口，失败时自动恢复更新前的源码、依赖、前端和数据库。
- 文件写入在数据库事务前后都可能失败；附件发布等路径保留“内容已写入但元数据未确认”的可检查状态，不静默删除。
- 更新候选预检失败时不切换 Git 工作区；当前实例继续运行。

## 决策

| 决策 | 内容 |
| --- | --- |
| [应用边界与显式组装](../agents/notes/implemented/2026-11-30-application-boundaries.md) | 单实例、显式组装、窄路由依赖 |
| [运行时生命周期与资源保留](../agents/notes/implemented/2026-11-30-runtime-lifecycle.md) | 启动/关闭顺序、启用目标与运行快照、保留窗口 |
| [NoneBot 原生边界与分发](../agents/notes/implemented/2026-11-30-nonebot-native-boundary.md) | 原生插件、WebChat 事实引用、sudo 分发、AI 末位 |

## 变更落点

| 需求 | 位置 |
| --- | --- |
| 启动步骤或依赖顺序 | `app.py`、`startup.py` |
| owner 构造与关闭顺序 | `assembly/build.py`、`assembly/state.py` |
| 容器识别或进程替换 | `deployment.py`、`restart.py` |
| 更新通道、预览与执行 | `updates/service.py`、`updates/inspect/`、`updates/records/`、`updates/execution/` |
| 日志、诊断或预检 | `logs.py`、`diagnostics.py`、`preflight.py` |
| 文件、子进程或取消结算 | `files.py`、`process.py`、`lifecycle.py`、`journal.py` |
