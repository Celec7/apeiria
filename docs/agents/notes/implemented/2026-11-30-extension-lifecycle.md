# 扩展包与入口生命周期

**Status:** implemented
**Date:** 2026-11-30
**Owner:** [扩展](../../../architecture/extensions-updates.md#扩展)
**Related decisions:** [配置主源与包组格式](2026-11-30-configuration-authority.md)、[数据库基线、事务与实例租约](2026-11-30-database-schema-and-transactions.md)

## Problem

扩展管理曾把四类互相独立的事实压进同一组布尔字段：发行包在哪个环境、是否为直接依赖；入口是否存在配置组；保存的加载策略；当前进程是否加载。商店又以“运行环境中存在”为已安装，直接调用入口写入接口。

结果是传递依赖被投影为“已安装 · 未配置”并获得独立启用入口；应用环境包被写入配置组，但扩展环境没有它的卸载、更新和清理所有权；同一配置事实存在两条写路径；依赖包没有配置入口，或被用“启用”表达“配置”。

安装、卸载、更新、版本/来源切换和商店安装还需要区分环境成功、配置提交、运行时加载和失败恢复。直接修改 `uv.lock`、向 venv 直接安装或持久化 operation 历史都会制造第二套环境事实。

## Decision

- 包生命周期只回答“发行包归谁管理”：`managed`（`.apeiria` 直接依赖）、`application`（主项目环境独立发行包）、`dependency`（传递依赖或锁文件保留）、`builtin`（`apeiria.plugins.*`）、`absent`（未安装）、`retained`（包已移除、配置保留）。
- 入口生命周期只回答“原生入口如何配置和加载”：无入口、`dependency`、`disabled`、`enabled`、仅保留配置。`origin` 只决定包动作，不决定整个对象是否只读。
- Owner 边界：`Environment` 拥有 `.apeiria` 项目、lock、venv 和直接依赖；`ApplicationInventory` 拥有应用环境发行包与依赖图；`EntryDiscovery` 拥有入口静态身份和模块归属；`EntryRegistry` 拥有配置组、load、参数和 revision；`RuntimeObserver` 拥有当前进程加载结果；`Catalog` 拥有商店元数据；`Restart` 拥有重启请求。
- 禁止：商店直接写入口配置；`Environment` 判断入口或写配置；`EntryRegistry` 判断发行包是否安装；`RuntimeObserver` 提供持久化写入口；同一入口存在两条不同校验范围的启用 API。
- 用例：`InstallManagedExtension`（Environment.install → EntryDiscovery → EntryRegistry 显式登记）、`UninstallManagedExtension`（Environment.remove → EntryRegistry.cleanup）、`UpdateManagedExtension`（Environment.update/switch）、`EnableEntry`/`DisableEntry`（只改入口策略）、`AdoptApplicationEntry`（ApplicationInventory → EntryDiscovery → EntryRegistry，不改变应用环境）、`ConfigureDependency`（`load=dependency`）。
- 扩展环境写入由单写锁串行化；扩展与应用依赖隔离；应用依赖由 `app_dependencies` 保护。启动前按当前应用共享版本刷新约束并重新锁定；无法对齐时启动失败。
- 来源支持 PyPI/index、GitHub、wheel、本地项目（复制或 editable）。依赖变更先解析并展示来源、固定版本或提交、editable 引用，以及新增/移除/升级/降级差异；执行在环境锁内核对预览依据，依据变化要求重新预览和确认。
- 安装先落环境，再静态发现入口；唯一插件且无 Adapter 时自动启用，Adapter 和多入口必须显式选择。安装适配器本身是显式意图，单入口适配器直接启用；多入口或 OneBot 协议仍要求用户选择。
- 卸载默认清理目标发行包配置组，`keep_config` 可保留；不级联清理依赖包配置；目标仍被依赖时配置保留。
- 更新、版本切换、follow、requirement 编辑和来源切换共用瞬态 Job、阶段结果和单一 mutation 准入；`partial` 表示环境成功但后续阶段失败。
- PyPI 更新检查遵守 requirement、预发布、撤回和 `requires_python`；GitHub 通过 `git ls-remote` 比较 branch/tag/HEAD/commit，不依赖 GitHub API。
- 商店是索引来源的直接安装入口，不提供版本或来源选择。安装请求使用发行包名，由 uv 解析当前依赖和版本；商店卡片展示索引版本，已安装扩展优先展示实际安装版本。需要固定版本、GitHub、本地 wheel 或本地项目时使用“其他来源”或 CLI。
- 商店安装不提供依赖变化预览；解析、写入和失败由持久安装任务结算，未知结果不伪造成功。不固定商店安装版本，因为现有更新流程在 `==` 约束下不会移动版本。
- 普通界面只展示插件和适配器；传递依赖、环境、lock、venv、模块名和入口候选不进入默认页面。应用来源和内置插件以只读来源显示。
- 安装或切换来源后通常需要重启应用才能加载新代码；管理页显示当前状态，不承诺热加载未安装模块。

明确不承诺：

- 扩展环境原子切换、自动回滚或 generation 布局；失败后由管理员检查、重试或修复。
- 热加载/热卸载已加载模块。
- 持久 Job 历史或跨重启任务恢复；Job 和最近日志只存在单进程内。
- 商店安装可选择版本、来源或预览依赖差异。
- 任意 Python 包与插件/Adapter 模块一一对应；模块身份依据文件清单和可验证源码，多候选要求明确选择。
- 旧混合扩展读模型、旧 `.apeiria/operations` 或旧 API/CLI/UI 继续兼容。

## Alternatives considered

- **保留当前 preview/apply/verify 和九态 Operation。** 失败面、取消面、配置提交和恢复材料继续耦合；每增加来源或清理规则都会扩大状态机。拒绝。
- **不可变 generation + active 指针 + activation journal。** 能解决原地 venv 半同步，但引入 generation 布局、GC、启动激活和迁移；当前需求是状态可判定、人工修复，不要求自动回滚或原子切换。拒绝。
- **扩展管理只做依赖包管理。** 用户明确要求安装后自动登记唯一入口，否则每次安装还要跨页面启用。拒绝。
- **扩展管理成为一站式生命周期 owner。** 会重新把环境、入口、配置和运行时绑在一个事务里。拒绝。
- **先构建候选并选择入口，再安装。** 需要 preview/staging、候选材料保留和失效判断；与“先安装、再选择”相比复杂度高。拒绝。
- **保存原始浮动 requirement 以恢复范围。** 需要额外持久状态和历史语义；当前改为显式 requirement 编辑。拒绝。
- **Adapter 也自动启用。** 会绕过平台选择和启动配置，产生意外注册。拒绝。
- **GitHub 更新使用 GitHub API。** 需要 token、速率限制和私有仓库凭据；`git ls-remote` 复用用户 Git 配置，且与 uv 的 Git 来源一致。拒绝。
- **直接修改 `uv.lock` 或 `uv pip install` 到 venv。** 绕过 uv 的项目/锁所有权，制造另一套环境事实。拒绝。
- **持久化 job 历史以支持重启恢复。** 会重新引入 operation 式审计和回放。拒绝。
- **保持应用来源完全只读，不提供 adopt。** 应用环境中的 dev compat 包无法使用，只能重复安装到扩展环境。拒绝。
- **让商店继续直接启用运行时包。** 商店越过 Environment owner 写配置，且无法清理、更新、卸载。拒绝。
- **把所有依赖都投影为可启用入口。** 会制造独立加载和重复 require 语义。拒绝。
- **为依赖配置新增独立配置存储。** 会形成第二套配置事实；包组格式已能表达 `load=dependency`。拒绝。
- **安装时要求用户填写 module。** 把包名与模块名差异暴露给普通管理员。拒绝。
- **所有入口都自动启用 / 始终要求 Adapter 二次启用。** 前者产生歧义，后者对单协议适配器是无意义步骤。拒绝。
- **在扩展页展示环境、lock、venv 和依赖。** 把 uv 实现细节变成用户负担。拒绝。
- **保留旧混合 API 并新增投影 API。** 会形成两套状态读取和迁移路径。拒绝。

## Consequences

- 包生命周期与入口生命周期正交；依赖包不再拥有独立启用按钮，应用环境包通过 adopt 获得入口配置。
- 扩展管理只协调环境、入口和配置 owner；不再拥有长期 Operation、before/after 恢复材料或九态状态机。
- 安装先落环境，再静态发现入口；唯一插件且无 Adapter 时自动启用，Adapter 和多入口必须显式选择。
- 更新、版本切换、follow、requirement 编辑和来源切换共用瞬态 Job；`partial` 明确表示环境成功但后续阶段失败。
- 环境状态和运行时观察是独立只读面；`sync` 只按现有 lock 同步，不猜测或自动回滚。
- 商店安装不固定版本；已安装卡片以实际版本为准。版本选择、来源选择和依赖预览需要新的交互与解析契约。
- 旧 `.apeiria/operations` 不再读取；实例重置会清空旧目录。
- 代价是：Job 和最近日志只存在单进程内，重启后丢失；失败后由管理员检查状态、重试或修复；静态入口发现仍可能是启发式；旧 API/CLI/UI 被破坏性移除；默认卸载清理改变了旧行为。
- 普通界面隐藏环境细节，降低日常噪声；故障时必须依赖错误、日志和诊断入口。
- 安装或切换来源后通常需要重启；热加载未安装模块不在承诺内。

## Verification

- 包/入口生命周期、安装与投影：[扩展](../../../architecture/extensions-updates.md#扩展)、[环境](../../../architecture/extensions-updates.md#环境)、[库存与加载](../../../architecture/extensions-updates.md#库存与加载)。
- 失败域：[tests/README.md](../../../../tests/README.md) 的 `tests/core/management/`。
- 静态边界：[check_architecture.py](../../../../scripts/check_architecture.py)、`python3 scripts/check_docs.py`。

## Conditions to reconsider

- 需要多 worker 或跨重启任务恢复时，重新设计持久 Job 存储。
- 需要自动回滚、精确恢复或原子 generation 切换。
- 需要热加载/热卸载，先定义 NoneBot 已加载模块副作用和卸载边界。
- 需要私有索引版本发现或商店版本选择，增加显式索引元数据与更新/解除固定语义。
