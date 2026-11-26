# 配置与凭据

适用：设置主机端口、启用模型与 Agent、配置超级用户、修改管理员密码和维护扩展环境。完成后配置可校验、可登录、可启动。

## 开始前

- 备份 `data/config.yaml`、`data/admin.json` 和 `data/credentials/`。
- 准备管理员账户；超级用户授权需要完整的 `platform:subject` 身份。
- 修改配置文件后通常需要重启应用；WebUI 表单按页面提示生效。

## 配置文件

唯一主源是 `data/config.yaml`，保留 `nonebot`、`plugins`、`adapters`、`apeiria` 四块。各块职责与入口结构见[平台与基础设施](../architecture/platform-infra.md#配置)。`config_version` 必须为 `2`。

终端查看和校验：

```sh
uv run apeiria config show
uv run apeiria config validate
```

`config show` 输出原始文件，包括注释和敏感值；不要在不信任的终端或日志中粘贴输出。

## WebUI 设置

| 目标 | 入口 |
| --- | --- |
| 主机、端口、原生运行设置 | 运行 → 运行设置 |
| Agent 回复、群聊参与、资料与工具、高级执行 | AI → AI 设置 |
| 模型供应商、模型选择和用量 | AI → 模型、AI → 用量与费用 |
| 原始 YAML | 维护 → 高级配置 |
| 超级用户与访问策略 | 扩展 → 访问控制 |
| 管理员密码与外观 | 账户与外观 |

设置表单按 revision 保存；并发修改会要求重新读取。凭据字段只提交引用，不在页面回显明文。

## 模型与 Agent

启用顺序：

1. 在「AI → 模型」添加并启用供应商和模型。
2. 在 `apeiria.models.enabled` 启用模型服务。
3. 在「AI → AI 设置」选择正式模型并启用 Harness。
4. 需要外部搜索/阅读时再启用 WebTools。

约束：

- Harness 的正式模型必须属于已启用的供应商和模型，且 Models 服务已启用。
- 审查、参与判断、监督模型可选，但一旦选择必须有效。
- 运行中的 Agent 仍使用启动时捕获的模型；重启前不能停用或移除这些模型和供应商。
- WebTools 依赖已启用的 Harness；搜索和阅读必须各自选择已启用且配置凭据的后端。
- 嵌入和重排是可选项，未安装可选依赖时保持禁用。

## 更新镜像

`apeiria.updates.github_mirrors` 可配置 GitHub 下载镜像前缀，按顺序尝试，最后回退到 GitHub 原地址。镜像只用于 release 资产下载；release 元数据仍从 GitHub 读取，下载内容必须匹配元数据中的 SHA-256。

```yaml
apeiria:
  updates:
    github_mirrors:
      - https://gh-proxy.com
      - https://ghfast.top
```

镜像必须是 HTTPS 前缀，不能包含登录凭据、查询参数或片段。留空表示只访问 GitHub。

## 附件保留

```yaml
apeiria:
  attachments:
    upload_ttl_days: 90
    cache_ttl_days: 30
```

- `upload_ttl_days`：被消息引用的上传附件，从最近消息引用或内容访问起算的保留天数。
- `cache_ttl_days`：平台媒体缓存的保留天数，从最近访问起算。
- 两者默认启用；`0` 表示对应来源不按时间过期。
- 内容读取会续期；消息清理和附件删除没有用户入口。

## 管理员与凭据

- `data/admin.json` 保存管理员用户名和 scrypt 密码摘要；修改密码会使现有登录失效。
- 模型和 WebTools 密钥保存在 `data/credentials/credentials.json`，加密密钥是同目录的 `credentials.key`。备份时必须同时保留两者；缺少密钥无法解密。
- 不要手工编辑凭据文件，也不要把它们提交到版本库。

修改密码：

```sh
uv run apeiria password
```

也可使用「账户与外观 → 修改密码」。密码长度要求 8 到 1024 个字符。

## 超级用户

超级用户使用全限定身份，例如 `qq:123456789`，不接受裸数字 ID。

- WebUI：「扩展 → 访问控制 → 超级用户」，可授权、撤销和生成一次性认领口令。
- CLI：

```sh
uv run apeiria superusers list
uv run apeiria superusers grant qq:123456789 --revision <revision>
uv run apeiria superusers revoke qq:123456789 --revision <revision>
uv run apeiria superusers claim generate
uv run apeiria superusers claim status
uv run apeiria superusers claim revoke
```

CLI 只写配置，不改变正在运行的进程；通过 WebUI 管理或重启后应用。认领口令只显示一次，有效期十分钟；按页面提示在私聊中发送 `/claim <token>`。

## 扩展环境

扩展依赖在 `.apeiria/` 的独立 uv 项目中，不在主应用环境里。不要手工编辑 `pyproject.toml` 或 `uv.lock`；通过扩展管理或 CLI 操作：

```sh
uv run apeiria ext status
uv run apeiria ext sync
```

环境损坏时先停止应用，恢复 `.apeiria/` 备份，再同步。应用依赖变化后，启动会自动对齐扩展环境；失败会阻止启动，处理见[共享依赖](extension-management.md#共享依赖)。

## 确认成功

- `uv run apeiria config validate` 通过。
- 能登录管理界面；「运行 → 诊断」没有 failed 项。
- 「AI → 模型」显示预期供应商和模型；Harness 启用时已选择正式模型。
- `uv run apeiria superusers list` 与「扩展 → 访问控制」一致。
- 扩展环境状态没有锁文件缺失或依赖漂移。

## 常见问题

| 现象 | 可能原因 | 处理 |
| --- | --- | --- |
| 保存设置提示版本冲突 | 文件已被其他页面或进程修改 | 刷新页面，重新读取后再保存 |
| Harness 无法启用 | Models 未启用、正式模型未选择或模型未启用 | 先完成模型配置 |
| WebTools 无法启用 | Harness 未启用或后端缺少凭据 | 启用 Harness，选择并配置后端 |
| 登录失败 | 管理员凭据缺失或密码错误 | 运行 `apeiria password` 重设 |
| 凭据不可解密 | `credentials.json` 与 `credentials.key` 不配套 | 恢复同一份备份中的两个文件 |
| 超级用户不生效 | CLI 修改后应用未重启 | 通过 WebUI 管理或重启 |
| 扩展环境不同步 | 锁文件缺失、依赖漂移或安装未完成 | 停止应用，恢复备份后运行 `ext sync` |

## 回滚

- 配置错误：恢复上一份 `data/config.yaml`，重启应用。
- 凭据错误：恢复 `data/admin.json` 或整个 `data/credentials/`；不要只恢复其中一个凭据文件。
- 模型设置错误：先在「AI → AI 设置」清除或更换正式/可选模型并保存，再在「AI → 模型」停用问题供应商或模型；运行中的绑定需要重启后才能停用。
- 超级用户错误：按当前 revision 撤销授权，或恢复配置备份后重启。
