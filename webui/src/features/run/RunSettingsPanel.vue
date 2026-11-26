<script setup lang="ts">
import { computed, ref, watchEffect } from "vue";
import { useRoute } from "vue-router";
import { Heading } from "@/components/yam3x/heading";
import { InlineMessage } from "@/components/yam3x/inline-message";
import { LoadingIndicator } from "@/components/yam3x/loading-indicator";
import {
  ConfigurationEditorView,
  useConfigurationEditor,
} from "@/features/configuration/public";
import SettingsActionBar from "@/shared/components/settings/SettingsActionBar.vue";
import SettingsCatalog from "@/shared/components/settings/SettingsCatalog.vue";
import SettingsSection from "@/shared/components/settings/SettingsSection.vue";
import type {
  SettingsActionState,
  SettingsCard,
  SettingsGroup,
  SettingsStatusValue,
} from "@/shared/components/settings/settings.types";
import { equal } from "@/shared/lib/equal";

interface RunSection {
  id: string;
  label: string;
  summary: string;
  icon: string;
  keys: string[];
}

const sections: RunSection[] = [
  {
    id: "connection",
    label: "连接",
    summary: "监听地址与端口",
    icon: "cable",
    keys: ["driver", "host", "port"],
  },
  {
    id: "logging",
    label: "日志",
    summary: "日志级别与超时",
    icon: "description",
    keys: ["log_level", "api_timeout"],
  },
  {
    id: "messaging",
    label: "消息与命令",
    summary: "昵称与命令前缀",
    icon: "forum",
    keys: ["nickname", "command_start", "command_sep"],
  },
  {
    id: "timeout",
    label: "超时",
    summary: "会话等待时间",
    icon: "schedule",
    keys: ["session_expire_timeout"],
  },
];
const knownKeys = new Set([
  ...sections.flatMap((section) => section.keys),
  "superusers",
]);
const route = useRoute();
const selectedKeys = ref<string[]>([]);
const editor = useConfigurationEditor({
  section: () => "nonebot",
  displayName: () => "服务器设置",
  visibleProperties: () => selectedKeys.value,
  hiddenProperties: () => ["superusers"],
  focusField: () =>
    typeof route.query.field === "string" ? route.query.field : undefined,
  preserveNavigation: (destination) =>
    destination.split(/[?#]/, 1)[0] === "/run/settings",
});
const otherKeys = computed(() => {
  const schemaKeys = Object.keys(
    editor.baseline.value?.schema?.properties ?? {},
  );
  const valueKeys = Object.keys(editor.values.value);
  return [...new Set([...schemaKeys, ...valueKeys])].filter(
    (key) => !knownKeys.has(key),
  );
});
const selectedId = computed(() => {
  const requested = route.query.section;
  if (
    typeof requested === "string" &&
    (sections.some((section) => section.id === requested) ||
      (requested === "other" && otherKeys.value.length > 0))
  )
    return requested;
  const field = route.query.field;
  if (typeof field === "string") return sectionForField(field);
  return "";
});
const selectedSection = computed<RunSection | undefined>(() => {
  if (selectedId.value === "other")
    return {
      id: "other",
      label: "其他配置",
      summary: "扩展字段",
      icon: "tune",
      keys: otherKeys.value,
    };
  return sections.find((section) => section.id === selectedId.value);
});
const groups = computed<SettingsGroup[]>(() => {
  const service = sections
    .filter((section) => ["connection", "logging"].includes(section.id))
    .map(sectionCard);
  const messaging = sections
    .filter((section) => ["messaging", "timeout"].includes(section.id))
    .map(sectionCard);
  const result: SettingsGroup[] = [
    { title: "服务", items: service },
    { title: "消息", items: messaging },
  ];
  if (otherKeys.value.length) {
    result.push({
      title: "高级",
      items: [
        {
          id: "other",
          title: "其他配置",
          summary: "扩展字段",
          icon: "tune",
          status: statusFor(otherKeys.value),
          to: "/run/settings?section=other",
        },
      ],
    });
  }
  result.push({
    title: "访问",
    items: [
      {
        id: "superusers",
        title: "超级用户",
        summary: "访问控制",
        icon: "policy",
        to: "/extensions/access/superusers",
      },
    ],
  });
  return result;
});
const actionState = computed<SettingsActionState>(() => {
  if (editor.observed.value) return "observed";
  if (editor.blocked.value) return "blocked";
  if (editor.dirty.value) return "dirty";
  return "clean";
});

watchEffect(() => {
  selectedKeys.value = selectedSection.value?.keys ?? [];
});

function sectionForField(field: string): string {
  return (
    sections.find((section) => section.keys.includes(field))?.id ??
    (otherKeys.value.includes(field) ? "other" : "")
  );
}

function sectionCard(section: RunSection): SettingsCard {
  return {
    id: section.id,
    title: section.label,
    summary: section.summary,
    icon: section.icon,
    status: statusFor(section.keys),
    to: `/run/settings?section=${section.id}`,
  };
}

function statusFor(keys: string[]): SettingsStatusValue | undefined {
  const saved = editor.baseline.value;
  if (!saved || !editor.dirty.value) return undefined;
  if (editor.mode.value === "yaml")
    return { label: "已修改", tone: "modified" };
  return keys.some(
    (key) => !equal(editor.values.value[key], saved.values?.[key]),
  )
    ? { label: "已修改", tone: "modified" }
    : undefined;
}
</script>

<template>
  <div class="content-flow">
    <template v-if="selectedSection">
      <SettingsSection back-to="/run/settings" back-label="返回">
        <Heading :level="2" variant="title" size="medium">{{
          selectedSection.label
        }}</Heading>
        <ConfigurationEditorView :editor="editor" yaml-action />
      </SettingsSection>
    </template>
    <template v-else>
      <InlineMessage
        v-if="editor.error.value && !editor.blocked.value"
        tone="error"
        announcement="polite"
        >{{ editor.error.value }}</InlineMessage
      >
      <InlineMessage v-if="editor.notice.value" tone="info">{{
        editor.notice.value
      }}</InlineMessage>
      <InlineMessage
        v-if="editor.blocked.value || editor.observed.value"
        tone="warning"
        announcement="polite"
        >{{ editor.error.value || "文件版本已变更" }}</InlineMessage
      >
      <LoadingIndicator
        v-if="editor.busy.value && !editor.baseline.value"
        aria-label="读取配置"
      />
      <SettingsCatalog v-else :groups="groups" label="运行设置" />
      <SettingsActionBar
        v-if="actionState !== 'clean'"
        :state="actionState"
        :busy="editor.busy.value"
        :can-save="!editor.busy.value"
        :can-discard="!editor.busy.value"
        @save="editor.save()"
        @discard="editor.discard()"
        @reconcile="editor.reconcile()"
        @adopt-observed="editor.adoptObserved()"
        @rebase="editor.rebase()"
      />
    </template>
  </div>
</template>
