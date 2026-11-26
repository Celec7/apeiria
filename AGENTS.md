# Apeiria 开发指南

Apeiria 是单实例应用管理基座与 Agent 运行时。NoneBot2 负责协议、Adapter 和原生 Matcher 路由。

修改前先读：[架构地图](docs/architecture/README.md)、[文档维护](docs/AGENTS.md)；修改前端读[管理界面](webui/README.md)。

## 工作方式

- 以完成明确需求所需的最小范围、最少改动和最小必要验证推进。只解决真实需求和真实风险，不处理想象中的需求和风险。
- 不借机重构、扩展能力或改动无关文件；需求之外的抽象、配置、重试和防御层不添加。
- 过程验证只覆盖变更的真实风险，不重复已通过的检查；提交前仍执行下方完整质量门禁。
- 不罗列常规工具调用、无关过程和非必要建议；直接报告结果、风险和验证证据。
- 信息不足时先查代码、配置和文档，不凭猜测补事实。

## 不可违反的边界

- Apeiria 拥有应用数据库、配置主源、跨平台命名空间（FQID）与 Agent 认知治理。NoneBot2 拥有协议连接、Adapter 协议适配和原生 Matcher 路由；不为插件另建 BasePlugin 或第二套路由。
- 跨平台主体必须使用 `platform:user_id` 全限定身份，禁止裸数字 ID。特权操作由 Python 代码硬核验，禁止依赖 Prompt 判断。
- 持久事实以数据库、事件日志和操作记录为准。内存任务与 SSE 消息不能替代持久记录；未知外部效果不盲目重试。
- `data/config.yaml` 是唯一配置主源，保留 nonebot、plugins、adapters、apeiria 四块。扩展依赖使用独立 `.apeiria` 环境。
- 数据库写入必须经过 `DbWriteGate`；schema 由 Alembic canonical baseline 统一管理。

## 代码与数据

- 按状态所有权组织能力：owner 拥有共享状态、生命周期、不变量或独占资源；纯规则、格式转换和算法使用顶层函数；禁止无状态的分层 Service、Repository 或空壳类。
- owner 公开方法超过约 20 个且多数只转发时，评审必须说明 facade 的存在理由；否则拆成共享同一上下文的协作对象。预算与现有豁免由 `scripts/check_architecture.py` 检查。
- 单函数 ≥150 行且包含多个可独立验证的状态转换时，评审必须说明不提取的理由；`_prepare_heuristic` 等既有函数已记录豁免。长度预算与豁免同样由 `scripts/check_architecture.py` 维护。
- 跨能力只传不可变强类型值对象（Pydantic / Dataclass）。ORM row、数据库 Session、平台原生 Event 和裸 `dict[str, Any]` 不进入核心内部签名；出站 SDK 载荷除外。
- 入站数据在边界一次解析为值对象。`typing.cast()` 只能用于边界投影或运行时校验之后，禁止绕过业务条件判断。
- 包入口 `__init__.py` 是公共契约，只做导入与 `__all__`。包内子模块直接导入定义符号的模块，禁止从自己的包入口取符号；移动实现时不留旧路径 shim。
- 应用内部按角色依赖窄协议；聚合协议只用于插件扩展、管理端和真实跨域编排。协议按调用者职责与变化原因拆分，不按方法数量；单方法协议必须有独立生命周期、授权边界或明确的变化原因。协议不得混合读取与创建/持久化副作用。
- owner 只由组装根、CLI 工厂和测试夹具构造；协作者默认私有。禁止为测试增加公开属性、参数或方法。
- 包布局、顶层允许文件和子包划分见[架构地图](docs/architecture/README.md)。

## 前端与文案

- 只实现需求指定的界面和文案。不添加标题下副标题、eyebrow、功能介绍或使用说明；除表单校验和业务状态外不新增辅助文案；完成后删除需求未指定的浅色说明文字。
- 界面文字写给最终用户，不解释设计理由、模块用途或 UX 决策。
- 同一信息只出现一次，不换措辞重复。
- 文案简短：按钮不超过 4 个汉字，卡片说明不超过 15 个汉字，不写长段落。
- 直接呈现内容和操作入口，不用“如果你……就……”的教导语气。

## 变更与验证

- 修改前检查 `git status --short`，保留无关改动；先读对应领域文档和相关 ADR。
- 公共 API 变化先查引用，并同步 `__all__`、公共入口测试、import graph、import-weight 和文档。
- 行为变化用覆盖该行为的测试验证；实现不得以 stub、placeholder、no-op 或收窄测试收尾。
- 测试按失败域组织；只保护持久事实、外部效果、认证边界、恢复和公共契约。
- 测试只在外部边界使用替身；恢复测试必须真实中断；不写私有方法、文案和调用次数断言。
- PR 跑 fast 套件；完整 Python 套件在 main push、发布前与本地提交前运行。
- 历史遗留问题和过时代码，以及专门为测试而写的方法，优先考虑清理而非修补。
- 提交前必须通过：

  ```sh
  uv sync --locked
  uv run ruff check .
  uv run ruff format --check .
  uv run ty check
  uv run pytest
  ```

- 严禁 `print()`：日志使用 `from nonebot.log import logger`，CLI 交互使用 Click。公共模块、类、函数和方法使用 Google 风格英文 docstring，通过 Ruff D 规则。
- 跨能力只消费 owner 明确导出的公共入口，禁止导入私有函数、内部表模型或测试辅助工具。不引入现有依赖可以替代的新依赖。

## 文档与决策

- 正式文档只描述当前 HEAD；设计意图以 implemented ADR 为准。两者冲突视为缺陷，不把矛盾写进文档。
- 每个事实只有一个权威位置；其他文档链接，不复制。不写变更日记、实现快照或未经验证的路径。
- 决策记录、ADR 生命周期与 local notes 规则见[文档维护](docs/AGENTS.md)。

## Git

- 修改前后检查 `git status --short`，严格保留无关用户改动。
- 遵循 Conventional Commits（如 `feat(access): ...`），禁止内部任务编号或会话日记：
  - 单行原子提交直击客观变化；
  - 遇到隐蔽暗坑、非直觉妥协、Bug 根因或破坏性变更时，允许一定的 commit body，说明“为什么（Why & Why not）”，严禁机械复述代码 diff。
  - Agent 应遵循最小原子提交；除必要说明外，不提交整块大量代码的 commit。
- 严禁 Agent 自行执行 `git push`。
