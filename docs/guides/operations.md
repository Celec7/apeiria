# 部署与维护

适用：首次部署、日常更新、备份、诊断和回滚。完成后应得到一个可登录、可更新、可恢复的 Apeiria 实例。

## 开始前

- 准备终端权限和管理员账户。
- 备份 `data/`（配置、管理员凭据、凭据库、数据库、附件）和 `.apeiria/`（扩展环境）。
- 应用更新会重启服务；选择可接受短暂中断的时间。
- 容器部署不支持应用内更新，需要重建镜像或由外部编排更新。

## 首次部署

### Git 源码

需要 Python 3.14、uv；首次构建管理界面还需要 Node.js 与 pnpm。使用 `git clone` 获取源码；只有 Git 工作区支持应用内更新。

```sh
uv sync --locked
cd webui
pnpm install --frozen-lockfile
pnpm build
cd ..
uv run apeiria init
uv run apeiria run
```

`init` 准备 `data/config.yaml`、管理员凭据、数据库和独立扩展环境。浏览器打开 `http://127.0.0.1:8080`，使用初始化的管理员账户登录。

源码压缩包或其他复制方式同样可以运行，但没有应用内更新。

### Docker Compose

```sh
docker compose build
docker compose run --rm apeiria init
```

把 `data/config.yaml` 的 `nonebot.host` 改为 `0.0.0.0`，再启动：

```sh
docker compose up -d
```

Compose 将管理端口绑定到宿主机 `127.0.0.1:8080`，并持久挂载 `data/`、`.apeiria/` 和 `plugins/`。

## 日常更新

1. 打开「维护 → 系统更新」。
2. 选择 `stable` 或 `dev` 通道。`stable` 选择 Release 版本；`dev` 固定使用远端 `origin/main`。
3. 预览会显示源码差异、前端策略和候选预检结果；点击确认后服务会短暂重启。
4. 更新期间页面会切换到状态视图；成功后回到「运行 → 运行概览」确认版本和健康状态。

Git 工作区也可在终端执行：

```sh
uv run apeiria update
uv run apeiria update --check
uv run apeiria update --channel dev --target <commit> --yes
uv run apeiria update --status
uv run apeiria update --rollback
```

`stable` 使用 GitHub Release 附带的 `apeiria-webui.zip`，不要求 Node；`dev` 从目标源码构建前端，需要 Node 和 pnpm。需要 GitHub 下载镜像时，在 `apeiria.updates.github_mirrors` 配置 HTTPS 前缀；镜像只用于资产下载，摘要仍按 GitHub 元数据校验。

更新期间不要手工切换分支、修改 `.apeiria/` 或重复提交更新。状态 token 只用于本次更新状态页，有效期十分钟。

## 备份与恢复

自动备份是系统内部安全网，不在管理界面创建、下载或恢复：

- 主数据库和配置每天最多生成一次快照；配置包含 `config.yaml` 和 `admin.json`。
- 快照位于 `data/backups/auto/<快照标识>/`，包含 `database.sqlite`、`config.yaml`、`admin.json` 和带摘要的 `manifest.json`。
- 只保留最近 7 份成功快照；新快照成功并通过数据库检查后才删除旧快照。
- 附件、插件数据库、日志、更新包和旧备份不在自动备份内。同盘快照不防磁盘损坏，附件和插件数据需要自行做外部备份。
- 应用启动时若最后一份成功快照超过 24 小时会补一次；失败只写日志，不删除上一份成功快照。

需要手动保护长期数据时，停止服务后复制 `data/` 和 `.apeiria/`；只备份数据库可使用：

```sh
uv run apeiria db backup data/backups/manual.sqlite
uv run apeiria db check --full
```

### 从备份恢复

适用：需要回到某份数据库快照，且可以停止服务。完成后数据库内容为该快照的事实；应用启动时按既有顺序升级 schema。

1. 停止服务，确认没有进程继续访问该数据库。
2. 预检快照和独占条件：

   ```sh
   uv run apeiria db restore data/backups/auto/<快照标识>/database.sqlite --dry-run
   ```

3. 确认后执行：

   ```sh
   uv run apeiria db restore data/backups/auto/<快照标识>/database.sqlite --yes
   ```

4. 从同一快照目录复制 `config.yaml` 和 `admin.json` 到 `data/`，再启动应用并检查版本、健康状态和关键数据。

恢复前会把当前数据库保存为同目录的 `<数据库名>.before-restore-<操作标识>.sqlite`。恢复结果未确认时保持停机，用该副本和 `uv run apeiria db check --full` 核对，不重复恢复。管理页不执行恢复或重建。

自动快照不包含附件和插件数据库；恢复数据库不会恢复对应文件。需要附件或插件数据时使用外部副本。

## 执行 sudo

超级用户可以在允许响应的会话中运行 `/sudo -- /help`。缺省使用当前 Bot 身份和当前会话。用 `-u` 选择当前 Bot 能核验的用户，可用原生 @ 或用户 ID。用 `-c` 选择 Bot 已知且可唯一识别的会话。`--` 后填写要触发的原消息，包括命令本身需要的前缀。

普通回复回到发起会话。命令显式发送到某处时使用它指定的目标。「核实 sudo 请求超时，未执行」表示分发还没开始。「sudo 结果未确认」表示操作可能已产生效果，先检查执行目标和操作记录。暂停此入口可在插件配置中禁用 `apeiria.plugins.sudo` 并重启实例。

Agent 可以调用 `sudo`，也可以用 `send_message` 将整条 sudo 命令作为纯文本提交。两种方式都须通过授权与审查，收到已确认的会话告知后才会分发。`send_message` 的送达回执对应告知，`sudo_dispatch_returned` 表示原生处理器已返回，`sudo_no_match` 表示没有匹配的响应。真人入口独立于 Harness。

## 诊断

- 「运行 → 诊断」显示配置、凭据、数据库、扩展环境和前端发布检查。
- 「运行 → 日志」按来源、级别和游标查看运行日志。
- 终端只读诊断：

```sh
uv run apeiria doctor
uv run apeiria logs --level ERROR
uv run apeiria config validate
```

- 需要在不加载 Adapter 的情况下验证管理服务：

```sh
uv run apeiria preflight
```

## 确认成功

- 能登录管理界面，`运行概览` 显示预期版本。
- 诊断没有 failed 项；日志没有持续错误。
- 插件和适配器状态与配置一致。
- 更新操作有终态记录，而不是停留在 preparing/running/unknown；自动备份失败可在日志中核对，且不会删除上一份成功快照。

## 常见问题

| 现象 | 可能原因 | 处理 |
| --- | --- | --- |
| 管理界面无法访问 | `nonebot.host` 仍是 `127.0.0.1`；端口被占用 | 容器改为 `0.0.0.0`；检查端口和防火墙 |
| 登录持续失败 | 凭据文件缺失、密码错误或登录限流 | 用 `uv run apeiria password` 重设；稍后重试 |
| 页面提示前端不可用 | `webui/dist` 缺失或构建不完整 | 在 `webui` 运行 `pnpm build`，或执行 stable 更新安装配套界面 |
| 应用内更新不可用 | 容器部署或当前目录不是 Git 工作区 | 重建容器；或使用 Git checkout 部署 |
| 数据库被占用 | 仍有进程访问数据库或维护锁存在 | 停止所有访问进程，再运行检查 |
| 扩展安装后没有生效 | 需要重启加载，或入口未启用 | 检查「扩展 → 插件/适配器」，重启应用 |
| 启动提示扩展依赖与应用版本不一致 | 自动同步失败，或扩展依赖与新共享版本冲突 | 查看日志；用目标 release 的 `apeiria` 入口运行 `ext sync`，处理后重启 |

## 回滚更新

更新在 `committed` 前失败时，detached updater 会自动恢复源码、依赖、扩展环境、前端和数据库，并重新启动旧实例。页面会显示「已回滚」。

已提交的更新不会自动恢复数据库。确认需要回到更新前状态时，停止应用后执行：

```sh
uv run apeiria update --rollback
uv run apeiria update --rollback --restore-db
```

`--rollback` 恢复最近一次记录的源码、依赖、扩展环境和前端；`--restore-db` 同时恢复该记录的 SQLite 备份。执行前确认没有实例仍占用数据库。

## 其他恢复

- 更新操作自带的 SQLite 备份只覆盖活动、待核对、ready 和有界已结算操作窗口；更早更新需要手工备份恢复。
- 数据库恢复使用停机后的备份替换；先确认备份完整，再启动应用。
- 扩展环境异常时停止应用，恢复 `.apeiria/` 备份，再运行 `uv run apeiria ext sync`。
