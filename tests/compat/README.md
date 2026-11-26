# Native Adapter 契约检查

此目录使用真实 Adapter 的 Bot、消息/事件模型及 Messaging 数据库，不需要平台账户。入站测试拒绝 API、HTTP 和 gRPC 请求，出站测试仅在远端 API 边界提供确认响应；gRPC Channel 与数据库在检查后关闭。当前平台支持映射见[Native Adapter 映射](../../docs/guides/extension-authoring.md#平台支持)，SDK 版本以 uv.lock 为准。

```sh
uv sync --locked --group compat
uv run --group compat pytest -o addopts='' tests/compat/check_*.py
uv run --group compat python tests/compat/check_command_dispatch.py
uv run --group compat python tests/compat/check_sudo.py
uv run --group compat python tests/compat/check_help_plugin_tools.py
```

`compat` 只包含可选的测试 SDK，不进入应用运行依赖。常规 pytest 不收集 `check_*.py`。Adapter job 通过 pytest 运行其中的测试函数，并为涉及 NoneBot 进程级状态的检查启动独立进程。`check_sudo.py` 使用 OneBot V11 和 Milky SDK 验证共享分发和回复去向。升级 SDK 后应重新核对平台映射和兼容检查。

`dev` 包含 `compat`，使默认开发环境的类型检查也能解析这些平台边界；生产安装仍只依赖项目运行时依赖，不会随 wheel 安装平台 SDK。

撤回插件作为内置插件随应用加载，不再提供脱离 Apeiria 的独立入口检查；平台原生撤回仍由 `apeiria.platforms.recall` 的兼容检查覆盖。

请求插件同样作为内置插件随应用加载；`check_request_milky.py` 复制插件源码运行，以验证复制结果不加载 `apeiria.plugins.requests`，但使用应用提供的平台请求契约。
