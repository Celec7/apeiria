import type { RouteLocationNormalized } from "vue-router";

interface Destination {
  path: string;
  label: string;
}

interface Area extends Destination {
  value: string;
  icon: string;
  pages: readonly Destination[];
}

export const areas: readonly Area[] = [
  {
    value: "run",
    label: "运行",
    icon: "monitor_heart",
    path: "/run/overview",
    pages: [
      { path: "/run/overview", label: "运行概览" },
      { path: "/run/logs", label: "日志" },
      { path: "/run/diagnostics", label: "诊断" },
      { path: "/run/settings", label: "运行设置" },
    ],
  },
  {
    value: "extensions",
    label: "扩展",
    icon: "extension",
    path: "/extensions/plugins",
    pages: [
      { path: "/extensions/plugins", label: "插件" },
      { path: "/extensions/adapters", label: "适配器" },
      { path: "/extensions/store", label: "商店" },
      { path: "/extensions/access", label: "访问控制" },
    ],
  },
  {
    value: "ai",
    label: "AI",
    icon: "smart_toy",
    path: "/ai/overview",
    pages: [
      { path: "/ai/overview", label: "AI 概览" },
      { path: "/ai/settings", label: "AI 设置" },
      { path: "/ai/models", label: "模型" },
      { path: "/ai/records", label: "执行记录" },
      { path: "/ai/usage", label: "用量与费用" },
    ],
  },
  {
    value: "messages",
    label: "消息",
    icon: "forum",
    path: "/messages",
    pages: [],
  },
  {
    value: "maintenance",
    label: "维护",
    icon: "build",
    path: "/maintenance/system",
    pages: [
      { path: "/maintenance/system", label: "系统更新" },
      { path: "/maintenance/advanced", label: "高级配置" },
    ],
  },
];

type Location = Pick<RouteLocationNormalized, "meta" | "path">;

export function activeArea(route: Location) {
  return areas.find((area) => area.value === route.meta.area);
}

export function activeDestination(route: Location) {
  return activeArea(route)?.pages.find(
    ({ path }) => route.path === path || route.path.startsWith(path + "/"),
  );
}

export function workspaceTitle(route: Location) {
  const area = activeArea(route);
  const title = route.meta.title;
  if (typeof title === "string" && title !== area?.label) return title;
  return activeDestination(route)?.label ?? title ?? "管理台";
}
