import type { ExtensionRuntime, UpdateView } from "./types";

/** Turn a distribution name into a quiet user-facing label. */
export function friendlyName(value: string): string {
  const stripped = value
    .replace(/^nonebot-(?:plugin|adapter)-/i, "")
    .replace(/[_-]+/g, " ")
    .trim();
  if (!stripped) return value;
  if (stripped.toLowerCase() === "onebot") return "OneBot";
  if (stripped.toLowerCase() === "qq") return "QQ";
  return stripped.replace(/\b\w/g, (character) => character.toUpperCase());
}

export function runtimeText(value: ExtensionRuntime): string {
  return {
    not_attempted: "等待重启",
    loading: "加载中",
    loaded: "已加载",
    failed: "加载失败",
  }[value];
}

export function updateText(value: UpdateView | undefined): string {
  if (!value) return "";
  if (value.status === "available")
    return `可更新至 ${value.candidate_version || value.candidate_revision || "新版本"}`;
  if (value.status === "current") return "已是最新";
  if (value.status === "pinned") return "版本已固定";
  if (value.status === "blocked") return "当前约束阻止更新";
  return value.reason || "暂不可检查更新";
}
