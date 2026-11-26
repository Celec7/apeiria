import { nextTick } from "vue";
import {
  createRouter,
  createWebHashHistory,
  type RouterHistory,
} from "vue-router";
import type { Drafts } from "@/shared/drafts";
import type { Application } from "@/shared/application";
import SignIn from "@/features/auth/SignIn.vue";
import NotFound from "@/app/pages/NotFound.vue";
import { workspaceTitle } from "./navigation";
const MaintenancePage = () =>
  import("@/features/maintenance/MaintenancePage.vue");
const WebChatRedirect = () => import("@/features/webchat/WebChatRedirect.vue");
const MessagesPage = () => import("@/app/pages/MessagesPage.vue");
const AccountPage = () => import("@/features/auth/AccountPage.vue");
const ExtensionsPage = () => import("@/app/pages/ExtensionsPage.vue");
const ExtensionSettingsPage = () =>
  import("@/features/extensions/ExtensionSettingsPage.vue");
const RunPage = () => import("@/app/pages/RunPage.vue");
const AiSettingsPage = () => import("@/app/pages/AiSettingsPage.vue");
const AiSettingsSourcesPage = () =>
  import("@/app/pages/AiSettingsSourcesPage.vue");
const AiPersonasPage = () => import("@/features/agent/AiPersonasPage.vue");
const ModelsPage = () => import("@/features/models/ModelsPage.vue");
const AiUsagePage = () => import("./pages/AiUsagePage.vue");
const AiOverviewPage = () => import("./pages/AiOverviewPage.vue");
const AgentPage = () => import("@/features/agent/AgentPage.vue");
const AgentChannelsPage = () =>
  import("@/features/agent/AgentChannelsPage.vue");
const MemoriesPage = () => import("@/features/memories/MemoriesPage.vue");
const RetrievalPage = () => import("@/features/retrieval/RetrievalPage.vue");
const WebToolsPage = () => import("@/features/webtools/WebToolsPage.vue");
const ObservationsPage = () => import("@/features/agent/ObservationsPage.vue");

export function createAppRouter(
  app: Application,
  drafts: Drafts,
  history: RouterHistory = createWebHashHistory(),
) {
  const router = createRouter({
    history,
    routes: [
      { path: "/maintenance", redirect: "/maintenance/system" },
      {
        path: "/maintenance/:section(system|advanced)",
        component: MaintenancePage,
        meta: { area: "maintenance", title: "维护" },
      },
      {
        path: "/webchat/:id?",
        component: WebChatRedirect,
        meta: { area: "messages", title: "消息", fullHeight: true },
      },
      {
        path: "/messages/:channel?",
        component: MessagesPage,
        meta: { area: "messages", title: "消息", fullHeight: true },
      },
      {
        path: "/ai",
        meta: { area: "ai", title: "AI" },
        children: [
          { path: "", redirect: "/ai/overview" },
          {
            path: "overview",
            component: AiOverviewPage,
            meta: { title: "AI 概览" },
          },
          {
            path: "settings",
            component: AiSettingsPage,
            meta: { title: "AI 设置" },
            children: [
              {
                path: "reply",
                component: AgentPage,
                props: { section: "reply" },
                meta: { title: "回复内容" },
              },
              {
                path: "groups",
                component: AgentPage,
                props: { section: "participation" },
                meta: { title: "群聊与会话" },
              },
              {
                path: "references",
                component: AiSettingsSourcesPage,
                meta: { title: "资料与工具" },
              },
              {
                path: "references/history",
                component: RetrievalPage,
                meta: { title: "历史对话" },
              },
              {
                path: "references/memories",
                component: MemoriesPage,
                meta: { title: "记忆" },
              },
              {
                path: "references/web",
                component: WebToolsPage,
                meta: { title: "网页搜索与阅读" },
              },
              {
                path: "advanced",
                component: AgentPage,
                props: { section: "advanced" },
                meta: { title: "高级执行设置" },
              },
              {
                path: "reply/personas/:id?",
                component: AiPersonasPage,
                meta: { title: "人格" },
              },
              {
                path: "groups/channels/:channel?",
                component: AgentChannelsPage,
                meta: { title: "单独会话" },
              },
            ],
          },
          { path: "models", component: ModelsPage, meta: { title: "模型" } },
          {
            path: "usage",
            component: AiUsagePage,
            meta: { title: "用量与费用" },
          },
          {
            path: "records/:run?",
            component: ObservationsPage,
            meta: { title: "执行记录" },
          },
        ],
      },
      {
        path: "/account",
        component: AccountPage,
        meta: { title: "账户与外观" },
      },
      { path: "/extensions", redirect: "/extensions/plugins" },
      {
        path: "/extensions/:section(plugins|adapters)/:package/settings/:module?",
        component: ExtensionSettingsPage,
        meta: { area: "extensions", title: "扩展设置", localTitle: true },
      },
      {
        path: "/extensions/:section(plugins|adapters)/:module?",
        component: ExtensionsPage,
        meta: { area: "extensions", title: "扩展", localTitle: true },
      },
      {
        path: "/extensions/:section(store|access)/:module?",
        component: ExtensionsPage,
        meta: { area: "extensions", title: "扩展" },
      },
      { path: "/", redirect: "/run/overview" },
      { path: "/run", redirect: "/run/overview" },
      {
        path: "/run/:section(overview|logs|diagnostics|settings)",
        component: RunPage,
        meta: { area: "run", title: "运行" },
      },
      {
        path: "/login",
        name: "login",
        component: SignIn,
        meta: { title: "登录" },
      },
      {
        path: "/:pathMatch(.*)*",
        component: NotFound,
        meta: { title: "页面未找到" },
      },
    ],
  });
  router.beforeEach(async (to) => {
    if (app.account.value === undefined) await app.restore();
    if (app.account.value === undefined) return true;
    if (!app.account.value && to.name !== "login")
      return { name: "login", query: { returnTo: to.fullPath } };
    if (app.account.value && to.name === "login") return "/run/overview";
    if (app.account.value && !(await drafts.leave(to.fullPath))) return false;
  });
  router.beforeResolve(async (to) => {
    if (app.account.value === null && to.name !== "login")
      return { name: "login", query: { returnTo: to.fullPath } };
    if (app.account.value && !(await drafts.leave(to.fullPath))) return false;
  });
  router.afterEach(async (to, from, failure) => {
    if (failure) return;
    document.title = `${String(workspaceTitle(to))} · Apeiria`;
    if (!from.matched.length) return;
    await nextTick();
    const workspace = document.getElementById("workspace");
    if (
      workspace instanceof HTMLElement &&
      !workspace.contains(document.activeElement) &&
      !document.activeElement?.closest('[role="dialog"]')
    )
      workspace.focus({ preventScroll: true });
  });
  return router;
}
