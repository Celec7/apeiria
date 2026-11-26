# 文档

Apeiria 是单实例应用管理基座与 Agent 运行时。本目录说明当前实现；设计取舍记录在 `docs/agents/notes/` 的 ADR 中。

## 按读者

| 读者 | 从这里开始 | 继续阅读 |
| --- | --- | --- |
| 使用者 / 运维者 | [快速开始](../README.md#快速开始) | [部署与维护](guides/operations.md)、[配置与凭据](guides/configuration.md)、[管理扩展](guides/extension-management.md) |
| 项目维护者 | [架构地图](architecture/README.md) | [测试说明](../tests/README.md)、[工程契约](../AGENTS.md) |
| 扩展作者 | [编写扩展](guides/extension-authoring.md) | [插件与基础设施](architecture/platform-infra.md)、[消息](architecture/messaging.md)、[模型](architecture/models.md) |
| 前端开发者 | [管理界面](../webui/README.md) | [管理面](architecture/management.md) |
| Agent | [工程契约](../AGENTS.md) | [文档维护](AGENTS.md) |

## 权威

文档只描述当前 HEAD。行为事实、设计意图与冲突处理见[文档维护](AGENTS.md#权威与分层)。

## 文档地图

| 文档 | 内容 |
| --- | --- |
| [architecture/README.md](architecture/README.md) | 系统边界、组件、请求流、领域地图 |
| [tests/README.md](../tests/README.md) | 测试结构、分层与编写原则 |
| [architecture/application.md](architecture/application.md) | 启动、组装、生命周期、部署、重启、日志、诊断 |
| [architecture/platform-infra.md](architecture/platform-infra.md) | 内置插件、平台、数据库、配置、CLI |
| [architecture/models.md](architecture/models.md) | 模型目录、协议、生成、嵌入、重排、定价、账本 |
| [architecture/messaging.md](architecture/messaging.md) | 消息事实、附件、发送、原生边界、适配器 |
| [architecture/runtime-data.md](architecture/runtime-data.md) | 访问策略、记忆、检索、提醒、超级用户 |
| [architecture/management.md](architecture/management.md) | Web 管理、WebChat、WebTools |
| [architecture/extensions-updates.md](architecture/extensions-updates.md) | 扩展环境、安装、更新、发布、回滚 |
| [architecture/harness.md](architecture/harness.md) | Agent 准入、Run、上下文、工具、关注、任务 |
| [guides/operations.md](guides/operations.md) | 部署、更新、备份、诊断、回滚 |
| [guides/configuration.md](guides/configuration.md) | 配置块、凭据、超级用户、扩展环境 |
| [guides/extension-management.md](guides/extension-management.md) | 安装、更新、启停、配置扩展 |
| [guides/extension-authoring.md](guides/extension-authoring.md) | 编写插件、适配器、工具 |
| [AGENTS.md](AGENTS.md) | 文档维护规则 |

## 界面地图

| 区域 | 页面 | 用途 | 指南 |
| --- | --- | --- | --- |
| 运行 | 运行概览、日志、诊断、运行设置 | 查看状态、日志和诊断，编辑运行配置 | [部署与维护](guides/operations.md)、[配置与凭据](guides/configuration.md) |
| 扩展 | 插件、适配器、商店、访问控制 | 安装、启停、更新扩展，管理访问策略 | [管理扩展](guides/extension-management.md)、[配置与凭据](guides/configuration.md) |
| AI | AI 概览、AI 设置、模型、执行记录、用量与费用 | 查看 AI 就绪状态与近期活动，编辑 Agent 与模型设置，查看执行与用量 | [配置与凭据](guides/configuration.md) |
| 消息 | 消息 | 查看外部会话与 WebChat，发送消息并展开消息详情 | — |
| 维护 | 系统更新、高级配置 | 更新应用、编辑原始配置 | [部署与维护](guides/operations.md)、[配置与凭据](guides/configuration.md) |
| 账户与外观 | 账户与外观 | 修改管理员密码与界面外观 | [配置与凭据](guides/configuration.md) |

界面标签与路径以 `webui/src/app/navigation.ts` 和路由表为准；字段帮助、校验提示和瞬时状态以界面本身为准。

## 不在这里找

- CLI 参数：运行 `uv run apeiria --help` 或对应子命令的 `--help`。
- 配置字段 schema：以 `data/config.yaml`、Pydantic 模型和 WebUI 表单为准。
- HTTP 端点清单：以 `apeiria/web/routes/` 为准。
- 设计理由与历史取舍：读[当前 ADR](agents/notes/implemented/)；归档目录只保留需要长期冻结的快照，当前为空，完全吸收的记录历史见 git。
