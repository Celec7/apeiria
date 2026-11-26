import { inject, type InjectionKey } from "vue";
import { useApplication } from "@/shared/application";
import { equal } from "@/shared/lib/equal";
import {
  useSettingsSession,
  type SettingsSession,
} from "@/shared/settings/session";
import { createAgentSettingsApi } from "./settings-api";
import type { AgentSettings, AgentSettingsView } from "./types";

/** Create the owner-scoped Agent settings session shared by catalog and details. */
export function useAgentSettingsSession() {
  const api = createAgentSettingsApi(useApplication());
  return useSettingsSession<AgentSettingsView, AgentSettings>({
    read: (signal) => api.read(signal),
    save: (value, expectedRevision, signal) =>
      api.save(
        { expected_revision: expectedRevision, settings: value },
        signal,
      ),
    clone: (value) => structuredClone(value.settings),
    equal,
    revision: (value) => value.revision,
    saveNotice: (value) => (value.applied === false ? "" : "设置已保存。"),
    readErrorMessage: "Agent 设置无法读取",
    saveErrorMessage: "Agent 设置保存结果未确认",
  });
}

export type AgentSettingsSession = SettingsSession<
  AgentSettingsView,
  AgentSettings
>;

export const agentSettingsSessionKey: InjectionKey<AgentSettingsSession> =
  Symbol("agent-settings-session");

export function useInjectedAgentSettingsSession(): AgentSettingsSession {
  const session = inject(agentSettingsSessionKey);
  if (!session) throw new Error("Agent settings session is missing");
  return session;
}
