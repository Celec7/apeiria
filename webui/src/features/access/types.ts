import { equal } from "@/shared/lib/equal";
import type { Kind } from "@/features/messaging/public";
export type { Kind };
export interface Scope {
  platform: string | null;
  bot: string | null;
  kind: Kind | null;
  parent: string | null;
  channel: string | null;
  user: string | null;
}
export interface Rule {
  id: string;
  plugin: string | null;
  action: "allow" | "deny";
  scope: Scope;
}
export interface Policy {
  revision: number;
  paused: string[];
  rules: Rule[];
}
export interface Decision {
  allowed: boolean;
  reason: "paused" | "allow" | "deny" | "default" | "unresolved";
  revision: number;
  rules: string[];
}
export interface Subject {
  type: "user" | "channel";
  platform: string;
  bot: string;
  id: string;
  name: string | null;
  kind: Kind | null;
  parent: string | null;
}
export function emptyScope(): Scope {
  return {
    platform: null,
    bot: null,
    kind: null,
    parent: null,
    channel: null,
    user: null,
  };
}
export function selectRules(policy: Policy, plugin: string | null): Rule[] {
  return policy.rules.filter((rule) => rule.plugin === plugin);
}
export function copyRules(rules: Rule[]): Rule[] {
  return rules.map((rule) => ({ ...rule, scope: { ...rule.scope } }));
}
export function equalRules(left: Rule[], right: Rule[]): boolean {
  const sorted = (rules: Rule[]) =>
    [...rules].sort((a, b) => a.id.localeCompare(b.id));
  return equal(sorted(left), sorted(right));
}
export function scopeError(scope: Scope): string {
  return !scope.platform &&
    [scope.bot, scope.parent, scope.channel, scope.user].some(
      (value) => value !== null,
    )
    ? "指定 Bot、用户或会话标识时，需要填写平台命名空间。"
    : "";
}
export const kindNames = {
  private: "私聊",
  group: "群聊",
  guild: "服务器",
  channel: "频道",
};
export function describeScope(scope: Scope): string {
  return (
    [
      scope.platform,
      scope.bot !== null ? `Bot ${scope.bot}` : "",
      scope.kind ? kindNames[scope.kind] : "",
      scope.parent === ""
        ? "明确无父场景"
        : scope.parent !== null
          ? `父场景 ${scope.parent}`
          : "",
      scope.channel !== null ? `会话 ${scope.channel}` : "",
      scope.user !== null ? `用户 ${scope.user}` : "",
    ]
      .filter(Boolean)
      .join(" · ") || "不限作用域"
  );
}
/** Replace the complete identity group using a locally observed native namespace. */
export function subjectScope(subject: Subject): Scope {
  return {
    ...emptyScope(),
    platform: subject.platform,
    bot: subject.bot,
    ...(subject.type === "user"
      ? { user: subject.id }
      : { kind: subject.kind, parent: subject.parent, channel: subject.id }),
  };
}
