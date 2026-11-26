# 编写扩展

适用：编写内置插件、外部 NoneBot 插件或 Adapter，以及向 Harness 注册工具。完成后扩展应能被扩展环境安装、被 NoneBot 加载，并通过对应测试。

## 选择位置

| 目标 | 位置 |
| --- | --- |
| 随应用发布的内置插件 | `apeiria/plugins/<name>/` |
| 外部插件或 Adapter | 独立 Python 包，安装到 `.apeiria/` |
| 应用内置 Agent 工具 | `apeiria/agent_tools/<capability>/` |
| 外部插件提供的 Agent 工具 | 插件模块内用 `harness.api.tool` 声明 |

内置插件是普通 NoneBot 插件，不另建 BasePlugin 或第二套路由。

## 最小插件

```python
from nonebot import on_command
from nonebot.adapters import Event
from nonebot.plugin import PluginMetadata
from pydantic import BaseModel


class Config(BaseModel):
    greeting: str = "hello"


__plugin_meta__ = PluginMetadata(
    name="示例",
    description="最小插件示例",
    usage="/hello",
    config=Config,
    type="application",
    supported_adapters=None,
)

hello = on_command("hello", priority=10, block=True)


@hello.handle()
async def handle_hello(_event: Event) -> None:
    await hello.finish("hello")
```

内置插件需要应用依赖时使用 `nonebot.require("nonebot_plugin_alconna")` 等显式声明；不要复制应用依赖实现。插件参数用 Pydantic 模型声明，入口配置保存在 `data/config.yaml` 的包组中。

## 访问应用能力

外部插件只依赖公共入口：

```python
from apeiria.messaging import get_messages, message_ref
from apeiria.models import get_models
from apeiria.reminders import get_reminders
```

- 消息、模型、提醒 owner 由组装根绑定；插件不构造 owner。
- 访问策略在原生 Matcher 边界应用；插件不需要自己实现响应权限。
- 不导入私有模块、ORM 表模型或测试辅助工具。
- 跨平台主体使用 `platform:subject`，不接受裸数字 ID。

## Harness 工具

```python
from pydantic import BaseModel

from apeiria.harness.api import Ok, ToolContext, ToolResult, tool


class LookupInput(BaseModel):
    query: str


class LookupOutput(BaseModel):
    text: str


@tool("lookup", description="查找资料", effects="read")
async def lookup(
    arguments: LookupInput, context: ToolContext
) -> ToolResult[LookupOutput]:
    context.check()
    return Ok(LookupOutput(text=arguments.query))
```

- 函数必须位于已加载的 NoneBot 插件模块；工具 owner 由加载器确定，不手工注册。
- 输入/输出模型从注解推断；`effects` 区分 `read` 与 `action`。
- 同步动作可注册 `notice`。回调使用只读上下文返回 `Notice` 或 `None`。返回告知时，Harness 将原文纳入 Review 并确认投递后才调用 handler。需要关联审查或投递事实的 handler 可读取 `context.confirmed_notice`。
- 处理中调用 `context.check()`；失败返回 `Err`，不要抛出未分类异常。
- 大结果通过 material read/search/slice 读取，不把无界文本塞进工具结果。

## 配置入口

入口声明在 `data/config.yaml`：

```yaml
plugins:
  my-package:
    entries:
      my_package.plugin:
        load: enabled
        config: {}
```

- `load` 为 `enabled`、`dependency` 或 `disabled`。
- 适配器必须显式选择 `enabled` 或 `disabled`。
- 同一原生入口只能属于一个包组；来源未确认的配置不会被接受。
- 配置结构以插件 Pydantic 模型为准；完整规则见[平台与基础设施](../architecture/platform-infra.md#配置)。

## 平台支持

| Adapter 家族 | 映射位置 |
| --- | --- |
| OneBot 11 / 12 | `messaging/adapters/platforms/onebot11/`、`onebot12/` |
| QQ 官方 | `messaging/adapters/platforms/qq/` |
| Satori | `messaging/adapters/platforms/satori/` |
| Milky | `messaging/adapters/platforms/milky/` |
| Discord | `messaging/adapters/platforms/discord/` |
| Feishu | `messaging/adapters/platforms/feishu/` |
| WebChat | `messaging/adapters/platforms/webchat/` |

覆盖能力因 Adapter 而异。发送、提及、Markdown、reaction、poke、撤回前先查 `AdapterSpec`；未知能力不当作支持。未提供平台包的 Adapter 会在启动时告警，其事件不写入消息事实。

## 安装与加载

外部包通过「扩展 → 商店」或 `apeiria ext install` 安装到 `.apeiria/`，重启后由 NoneBot 加载。来源、版本和加载策略见[管理扩展](extension-management.md)。安装环境与应用依赖隔离；不要手工修改 `.apeiria/pyproject.toml` 或 `.venv`。

## 验证

```sh
uv run pytest -o addopts='' tests/test_<capability>.py
uv run ruff check .
uv run ruff format --check .
uv run ty check
```

Adapter 契约检查使用可选 SDK：

```sh
uv sync --locked --group compat
uv run --group compat pytest -o addopts='' tests/compat/check_*.py
```

没有通过缺少依赖时 skip、替换事件解析器或伪造平台元信息来增加覆盖。已知原生解析失败单独核对，不混入支持平台。

## 常见错误

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| 工具未注册 | 函数不在已加载插件模块，或注解无效 | 确认插件已加载，输入/输出使用 Pydantic 模型 |
| 入口冲突 | 同一模块登记在多个包组 | 只保留一个配置归属 |
| Adapter 未加载 | `load` 仍为 `dependency` | 显式设为 `enabled` 并重启 |
| 配置不生效 | 入口所属包组或模块不匹配 | 在扩展管理确认来源后保存 |
| 能力判断为 unknown | Adapter 未声明该能力 | 提供回退路径，不假定支持 |

## 参考

- [消息架构](../architecture/messaging.md)
- [模型架构](../architecture/models.md)
- [Harness 架构](../architecture/harness.md)
- [兼容检查](../../tests/compat/README.md)
