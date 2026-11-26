# Apeiria 管理界面

Vue 3、TypeScript、Vite 和 Vue Router 前端，使用本地复制的 Yam3x 组件，通过同源 `/api` 访问 Apeiria。

## 开发

需要 Node.js 与 pnpm。开发服务器默认代理 `http://127.0.0.1:8080`，可用 `APEIRIA_API_URL` 指定后端。

```sh
pnpm install --frozen-lockfile
pnpm dev
```

提交前运行：

```sh
pnpm lint
pnpm check:ui
pnpm check:breakpoints
pnpm check:imports
pnpm test
pnpm build
```

Playwright 使用已构建的 `dist/`。首次执行前运行 `pnpm exec playwright install chromium`，随后运行 `pnpm test:e2e`。

## 结构

- `src/app/`：应用壳、路由、导航、会话、外观和重启。
- `src/features/`：各区域的页面与 API。
- `src/shared/`：跨区域控件、组合式函数和契约。
- 跨 feature 只从目标 feature 的 `public.ts` 导入；`check:imports` 守住层级与依赖方向。
- `src/components/yam3x/`：本地复制的 Yam3x 组件。
- `src/lib/yam3x/`：Yam3x 主题与 token 适配。
- `src/assets/fonts/`：自托管 Roboto 与 Material Symbols。
- `e2e/`：Playwright 用例；`scripts/`：UI、断点和导入边界检查。

应用导航为运行、扩展、AI、消息、维护五项。消息页统一承载外部会话和 WebChat；账户页独立。设置在所属页面编辑：owner 内使用目录卡片进入分节详情，目录与详情共享草稿；字段文本来自配置模型，只清理 RST 标记。运行和扩展配置的 YAML 通过详情内的“模块 YAML”高级动作进入，不与表单并列作 Tab。有默认值的标量字段用“默认：值”作为输入占位符，直接输入即自定义；标量列表的默认项直接显示为可编辑输入框，编辑任一项即转为显式草稿。

## 决策

| 决策 | 内容 |
| --- | --- |
| [WebUI 模块边界与公共面](../docs/agents/notes/implemented/2026-11-30-webui-module-boundaries.md) | app/features/shared、public.ts 与导入守卫 |
| [WebUI 布局与设计系统](../docs/agents/notes/implemented/2026-11-30-webui-layout-and-design.md) | 布局、断点、字体、可访问性与内联详情 |
| [设置归属与共享编辑会话](../docs/agents/notes/implemented/2026-11-30-settings-surfaces.md) | 设置随对象、目录/详情与草稿冲突 |
| [AI 工作区与执行排查](../docs/agents/notes/implemented/2026-11-30-ai-workspace.md) | 四页任务入口、首次启用与执行材料 |

## 界面规则

- 视口边界为 600、840、1200、1600px。
- 管理页由主内容区承接纵向滚动；共享目录和详情使用 Yam3x `SplitPane content-height` 随内容展开。
- Yam3x 组件由同版本 CLI 复制：

  ```sh
  pnpm dlx @celec7/yam3x@0.6.0 add <组件名>
  ```

- 优先通过公开属性、插槽和组合实现界面；除非必要，不修改 Yam3x 来源组件。确需修改时说明原因（如组件能力不足），并在更新复制源时复核。
- YAML 编辑器按需加载 Monaco；`check:ui` 校验字体、图标名和状态播报。

## 文案

通用规则见 [AGENTS.md](../AGENTS.md#前端与文案)。商店展示完整的扩展简介。带默认值的配置列表逐项呈现继承值；自定义从该列表建立草稿，恢复默认会移除显式字段。
