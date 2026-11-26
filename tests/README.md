# 测试

Python 测试按能力与失败域组织，不按源码文件镜像。

## 核心包

- `tests/core/smoke/`：初始化、原生启动、Web 登录、WebChat 往返和 schema reset。
- `tests/core/storage/`：配置 revision、数据库闩锁/租约、备份、WAL 和恢复。
- `tests/core/security/`：会话、Origin、访问策略、claim 和密钥边界。
- `tests/core/messaging/`：入站幂等、附件、历史/SSE 和撤回。
- `tests/core/harness/`：执行、运行时顺序、关注、记忆、watchdog、上下文、审查、人格和留存。
- `tests/core/models/`：目录/计价、协议、重试、账本和设置发布。
- `tests/core/management/`：认证/诊断、配置/模型、扩展、更新、重启、Web 工具和前端发布。
- `tests/core/features/`：记忆可见性、提醒和检索作用域。
- `tests/core/plugins/`：内置插件加载和 matcher 归属。

共享夹具位于 `tests/core/conftest.py` 和 `tests/support/`。

## 慢速 golden

- `tests/nightly/plugins/`：help、sudo、relay、repeater、replies、reminders、revoke 的 native golden。
- `tests/nightly/platforms/`：每个受支持平台一条真实 SDK native golden。

`tests/nightly/conftest.py` 为原生应用提供短临时根目录，并把其中的 golden 标记为 `slow`；fast 套件不会运行它们，完整套件包含它们。

## 编写原则

- 只保护持久事实、外部效果、认证边界、恢复路径和公共契约。
- 一个失败模式一条测试；选择能发现该故障的最低成本层。
- 真实使用 SQLite、配置、owner、事件日志和 ASGI 应用；只在模型 HTTP、平台 SDK、uv、Git、进程和时钟边界使用替身。
- 断言状态、响应、文件字节、数据库行和事件事实；不断言私有方法、调用次数、精确文案、默认值或内部字段排列。
- 幂等、重复投递、unknown 外部效果和恢复不重放是一等公民。
- 恢复测试必须真实中断进程、事务或锁，不用内部标记伪装重启。
- 跨平台身份使用 FQID；密钥和凭据必须验证不会进入日志、SSE、诊断或错误响应。
- 原生测试使用短临时根目录，避免 Unix socket 路径上限；时间相关测试注入时钟，不靠 `sleep` 猜状态。
- 静态架构策略由 `scripts/check_architecture.py` 执行，不写成 pytest 源码扫描。
- 只在重构时失败、或不再对应真实风险的测试应删除；事故后补对应失败域测试。

## 分层

- `integration`：进程内数据库、ASGI 应用或模型替身。
- `e2e`：启动原生应用进程或独立解释器。
- `slow`：外部进程、真实 Git、uv 或网络工作。`tests/nightly` 和原生进程测试均为 `slow`。

日常开发运行 non-slow；完整套件在 main push、发布前和本地提交前运行。运行位置见 [测试策略](../docs/agents/notes/implemented/2026-11-30-test-strategy.md)。

## 常用命令

```sh
uv run pytest -n auto -m "not slow" -o addopts=''

uv run pytest -o addopts='' tests/core/harness

uv run pytest -o addopts='' tests/core

uv run pytest -n 0 -o addopts='' tests/nightly

uv run python scripts/check_architecture.py
```

完整套件失败阻断发布，不阻断日常 PR。设计取舍见 [测试策略](../docs/agents/notes/implemented/2026-11-30-test-strategy.md)。
