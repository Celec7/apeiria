# WebUI 模块边界与公共面

**Status:** implemented
**Date:** 2026-11-30
**Owner:** [管理界面](../../../../webui/README.md)
**Related decisions:** [设置归属与编辑会话](2026-11-30-settings-surfaces.md)、[WebUI 布局与设计系统](2026-11-30-webui-layout-and-design.md)

## Problem

WebUI 曾按文件类型和页面类型分散代码。维护一个功能需要跨目录追踪视图、请求、类型和状态；页面组合多个能力时也没有明确归属。跨 feature 导入形成 `webchat -> agent -> messaging -> webchat` 环；`shared` 通过布局组件依赖 `app`；文档要求“明确导出的 API”和“不得形成循环依赖”，但没有自动检查。

设置编辑还存在两份 revision 读取、409 冲突、未知写入、reconcile、rebase 和 discard 实现，容易在后续修改中产生不同的重试或冲突语义。

## Decision

- 前端按 `src/app/`、`src/features/`、`src/shared/` 分层。`app` 拥有应用壳、路由、导航、会话、外观和重启；`features` 拥有各区域的页面、请求、类型、状态和测试；`shared` 拥有跨区域控件、组合式函数和契约。
- 跨 feature 只从目标 feature 的 `public.ts` 导入；`public.ts` 是显式契约，不是自动桶导出。没有跨 feature 消费者的 feature 不建空壳公共面。
- `shared` 不依赖 `app` 或 `features`；`app` 可以组合任意 feature。依赖图不允许循环。
- 跨能力页面和聚合目录查询由 `app/pages/` 组合，各 feature 仍拥有自己的请求与结果视图。单一能力的页面放在该 feature。
- `useResource` 只处理单项读取，提供重读、并发替代、迟到结果隔离和卸载取消。revision 冲突、凭据、未知写入结果、分页、上传和 SSE 由所属能力管理；不建立统一读写和实时状态控制器。
- 设置编辑器只有一份 revision 读取、409 冲突、未知写入、reconcile、rebase 和 discard 实现；两个编辑器仍各自负责 payload 与校验。
- 引入 TanStack Query 等跨页缓存/请求去重需要明确用例；当前写入仍由所属能力管理 revision 与结果确认。
- Yam3x 组件由同版本 CLI 复制，固定目录不因业务重组移动；优先通过公开属性、插槽和组合实现界面，修改来源组件需说明原因并在更新复制源时复核。
- `pnpm check:imports` 守住层级与依赖方向；新增跨 feature 调用必须先声明 `public.ts`，否则检查失败。
- 页面出现第二个独立状态机时再抽 composable；不以文件行数作为拆分依据。

明确不承诺：

- 所有 feature 都有公共面；没有消费者就不建立空壳导出。
- `shared` 承载领域逻辑或依赖 feature 类型。
- 统一状态控制器覆盖读取、写入、分页和 SSE 的不同语义。
- 跨 feature 内部文件导入；`public.ts` 是唯一入口。
- 移动 Yam3x 固定目录或在其外部维护第二套组件。

## Alternatives considered

- **按文件类型建立全局目录。** 让一次能力改动跨目录追踪，也弱化视图与交互状态的邻近关系。拒绝。
- **将所有页面放进 feature。** AI 工作区、用量和操作记录组合多个能力，放在某个 feature 会造成不恰当归属。拒绝。
- **移动 Yam3x CLI 管理目录。** 设计系统工具迁移与业务代码重组绑定。拒绝。
- **统一读写和实时状态控制器。** 读取、revision 写入、结果核对、分页和 SSE 的取消、恢复与持久性语义不同。拒绝。
- **引入 TanStack Query。** 当前管理页没有跨页缓存或请求去重需求；写入仍需所属能力管理 revision 与结果确认。拒绝。
- **引入 `eslint-plugin-boundaries`。** 能表达层级规则，但新增依赖和配置；当前规则简单，用 Node 脚本即可覆盖并在 CI 失败。拒绝。
- **所有 feature 都加 `public.ts`。** 没有跨 feature 消费者的 feature 会成为空壳公共面。拒绝。
- **用一个全局 barrel 导出所有 feature。** 依赖方向更难追踪，也增加循环和打包体积风险。拒绝。
- **把聊天渲染放进 `shared/`。** 消息渲染依赖 messaging 类型和附件 API，归 messaging 更符合所有权。拒绝。
- **强行拆 UpdatePanel、ExtensionListPage、ModelsPage。** 剩余状态是单一操作流或已被 settings session 覆盖；按行数继续拆只会把状态搬到更多文件。拒绝。

## Consequences

- 单能力改动可在一个 feature 目录内追踪视图、请求、类型、状态和测试；路由地址仍有单一权威来源。
- 应用服务实现与注入契约分离；feature 依赖共享契约，不直接依赖应用装配模块。
- 跨 feature 依赖只剩 DAG；新增跨 feature 调用必须先在目标 `public.ts` 声明，否则 `check:imports` 失败。
- `shared` 不再依赖 `app` 或 `features`；布局和草稿等契约由 shared 拥有。
- revision 的 409、未知写入、reconcile 和 rebase 只有一份实现；两个编辑器仍各自负责 payload 与校验。
- 大页面的读取、安装、任务轮询和错误文案有明确归属；模板不再承担请求生命周期。
- Yam3x 固定路径限制业务目录重组；应用自有控件与复制组件有明确边界。

## Verification

- 目录、命令与界面规则：[管理界面](../../../../webui/README.md)、[管理面](../../../architecture/management.md#web)。
- 静态守卫：`pnpm lint`、`pnpm check:imports`、`pnpm build`。
- 失败域：前端测试目录与 `webui/README.md` 的提交前命令；具体用例以仓库为准。

## Conditions to reconsider

- `public.ts` 超过约 20 个导出或出现明显打包膨胀时，拆成 `public/` 子模块。
- 出现需要跨 feature 的通用展示组件时，先评估它是否属于某个领域；不要默认放进 `shared`。
- 页面出现第二个独立状态机时再抽 composable。
- 多个能力具备相同且经行为测试确认的取消、并发、恢复或分页契约时，再评估共享机制。
