# Apeiria

Apeiria 基于 NoneBot2，是面向自托管机器人的单实例运行与管理基座。它在原生插件和适配器机制之上提供：

- **Web 管理**：配置、插件访问控制、运行状态与维护。
- **扩展管理**：独立依赖环境，以及插件与适配器的安装、更新和加载设置。
- **消息与会话**：消息记录、附件、历史查询和 WebChat。
- **Agent（可选）**：模型调用、上下文、工具、记忆和历史检索。
- **运行维护**：日志、诊断、数据库备份和应用更新。

## 快速开始

需要 Python 3.14 或更新版本和 [uv](https://docs.astral.sh/uv/)。首次从源码构建管理界面还需要 Node.js 与 pnpm。

```sh
uv sync --locked
cd webui
pnpm install --frozen-lockfile
pnpm build
cd ..
uv run apeiria init
uv run apeiria run
```

`init` 准备配置、管理员凭据、数据库和扩展环境。访问 `http://127.0.0.1:8080`，使用初始化时设置的管理员凭据登录。主机和端口在 `data/config.yaml` 的 `nonebot` 块中修改。

## 部署

- **Git 源码**：按上面的快速开始运行；开发时使用 `uv run apeiria run --reload`。只有 Git 工作区支持应用内更新。
- **Docker Compose**：构建镜像并初始化后，将 `nonebot.host` 设为 `0.0.0.0` 再启动；镜像通过外部重建更新。

其他源码复制方式可以运行，但不支持应用内更新。完整步骤、更新、备份、诊断和回滚见[部署与维护](docs/guides/operations.md)。

## 开发

Python 与插件开发使用：

```sh
uv run apeiria run --reload
```

前端开发见[管理界面](webui/README.md)。提交前运行：

```sh
uv run ruff check .
uv run ruff format --check .
uv run ty check
uv run pytest
```

## 文档

- [文档入口](docs/README.md)：按读者选择路径。
- [架构地图](docs/architecture/README.md)：当前结构与能力边界。
- [部署与维护](docs/guides/operations.md)、[配置与凭据](docs/guides/configuration.md)、[管理扩展](docs/guides/extension-management.md)。
- [工程契约](AGENTS.md)、[文档维护](docs/AGENTS.md)。
