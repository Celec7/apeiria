<script setup lang="ts">
import { computed, ref } from "vue";
import AgentModelSelect from "@/features/agent/AgentModelSelect.vue";
import { agentModelLabel } from "@/features/agent/model-label";
import type { AgentSettings, ModelChoice } from "@/features/agent/types";
import { Checkbox } from "@/components/yam3x/checkbox";
import { Chip } from "@/components/yam3x/chips";
import { FormField } from "@/components/yam3x/form-field";
import { ExpandableListItem, List } from "@/components/yam3x/list";
import { Select, type SelectOption } from "@/components/yam3x/select";

const props = defineProps<{
  busy: boolean;
  modelChoices: ModelChoice[];
}>();
const settings = defineModel<AgentSettings>("settings", { required: true });
const contextOpen = ref(false);
const collectionOpen = ref(false);
const toolsOpen = ref(false);
const limitsOpen = ref(false);
const supervisionOpen = ref(false);
const contextModeOptions: SelectOption[] = [
  { value: "session", label: "连续保留会话" },
  { value: "heuristic", label: "按相关内容选择" },
];
const contextSummary = computed(() =>
  settings.value.context_mode === "heuristic" ? "按相关内容组织" : "连续会话",
);
const reviewModel = computed(() =>
  settings.value.review_model
    ? agentModelLabel(settings.value.review_model, props.modelChoices)
    : "使用回复模型审查",
);
const supervisionModel = computed(() =>
  settings.value.watchdog_model
    ? agentModelLabel(settings.value.watchdog_model, props.modelChoices)
    : "已关闭",
);
</script>

<template>
  <section class="agent-section content-flow-small">
    <List aria-label="高级执行设置">
      <ExpandableListItem v-model:open="contextOpen">
        上下文
        <template #supporting-text>{{ contextSummary }}</template>
        <template #items>
          <div role="listitem" class="agent-expanded-fields content-flow-small">
            <FormField float-label="always" label="上下文组织方式" width="100%">
              <Select
                v-model="settings.context_mode"
                :options="contextModeOptions"
                :disabled="props.busy"
              />
            </FormField>
          </div>
        </template>
      </ExpandableListItem>

      <ExpandableListItem v-model:open="collectionOpen">
        消息收集
        <template #supporting-text>
          <span class="filter-row">
            <Chip>安静间隔 {{ settings.debounce_seconds }} 秒</Chip>
            <Chip>最长等待 {{ settings.max_wait_seconds }} 秒</Chip>
          </span>
        </template>
        <template #items>
          <div role="listitem" class="agent-expanded-fields agent-form-grid">
            <FormField float-label="always" label="安静间隔（秒）" width="100%">
              <input
                v-model.number="settings.debounce_seconds"
                name="debounce_seconds"
                type="number"
                min="0"
                max="60"
                step="0.1"
                :disabled="props.busy"
              />
            </FormField>
            <FormField float-label="always" label="最长等待（秒）" width="100%">
              <input
                v-model.number="settings.max_wait_seconds"
                name="max-wait-seconds"
                type="number"
                min="0"
                max="120"
                step="0.1"
                :disabled="props.busy"
              />
            </FormField>
          </div>
        </template>
      </ExpandableListItem>

      <ExpandableListItem v-model:open="toolsOpen">
        工具与权限
        <template #supporting-text>
          <span class="filter-row">
            <Chip>{{ reviewModel }}</Chip>
            <Chip
              >全体通知{{
                settings.allow_mention_all ? "已允许" : "已关闭"
              }}</Chip
            >
          </span>
        </template>
        <template #items>
          <div role="listitem" class="agent-expanded-fields content-flow-small">
            <FormField float-label="always" label="工具审查模型" width="100%">
              <AgentModelSelect
                v-model="settings.review_model"
                mode="follow"
                :choices="props.modelChoices"
                :disabled="props.busy"
              />
            </FormField>
            <Checkbox
              v-model="settings.allow_mention_all"
              label="允许 Agent 发起全体通知"
              :disabled="props.busy"
            />
          </div>
        </template>
      </ExpandableListItem>

      <ExpandableListItem v-model:open="limitsOpen">
        运行限制
        <template #supporting-text>
          <span class="filter-row">
            <Chip>执行 {{ settings.timeout }} 秒</Chip>
            <Chip>工具步骤 {{ settings.max_steps }}</Chip>
          </span>
        </template>
        <template #items>
          <div role="listitem" class="agent-expanded-fields agent-form-grid">
            <FormField
              float-label="always"
              label="单次执行上限（秒）"
              width="100%"
            >
              <input
                v-model.number="settings.timeout"
                name="timeout"
                type="number"
                min="1"
                max="3600"
                step="1"
                :disabled="props.busy"
              />
            </FormField>
            <FormField float-label="always" label="工具步骤上限" width="100%">
              <input
                v-model.number="settings.max_steps"
                name="max-steps"
                type="number"
                min="1"
                max="256"
                step="1"
                :disabled="props.busy"
              />
            </FormField>
            <FormField
              float-label="always"
              label="关闭等待上限（秒）"
              width="100%"
            >
              <input
                v-model.number="settings.shutdown_timeout"
                name="shutdown-timeout"
                type="number"
                min="1"
                max="300"
                step="1"
                :disabled="props.busy"
              />
            </FormField>
          </div>
        </template>
      </ExpandableListItem>

      <ExpandableListItem v-model:open="supervisionOpen">
        运行监督
        <template #supporting-text>
          <span class="filter-row">
            <Chip>{{ supervisionModel }}</Chip>
            <Chip v-if="settings.watchdog_model"
              >每 {{ settings.watchdog_interval_steps }} 步</Chip
            >
          </span>
        </template>
        <template #items>
          <div role="listitem" class="agent-expanded-fields content-flow-small">
            <FormField float-label="always" label="监督模型" width="100%">
              <AgentModelSelect
                v-model="settings.watchdog_model"
                mode="optional"
                :choices="props.modelChoices"
                :disabled="props.busy"
              />
            </FormField>
            <FormField
              float-label="always"
              label="检查间隔（模型步骤）"
              width="100%"
            >
              <input
                v-model.number="settings.watchdog_interval_steps"
                name="watchdog-interval-steps"
                type="number"
                min="2"
                max="24"
                step="1"
                :disabled="props.busy || !settings.watchdog_model"
              />
            </FormField>
          </div>
        </template>
      </ExpandableListItem>
    </List>
  </section>
</template>
