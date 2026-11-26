<script setup lang="ts">
import { computed, ref } from "vue";
import AgentModelSelect from "@/features/agent/AgentModelSelect.vue";
import { agentModelLabel } from "@/features/agent/model-label";
import type { AgentSettings, ModelChoice } from "@/features/agent/types";
import { Checkbox } from "@/components/yam3x/checkbox";
import { Chip } from "@/components/yam3x/chips";
import { FormField } from "@/components/yam3x/form-field";
import { Heading } from "@/components/yam3x/heading";
import { ExpandableListItem, List, ListAction } from "@/components/yam3x/list";
import { RouterLink } from "vue-router";

const props = defineProps<{
  busy: boolean;
  modelChoices: ModelChoice[];
}>();
const settings = defineModel<AgentSettings>("settings", { required: true });
const detailsOpen = ref(false);
const judgmentModel = computed(() =>
  settings.value.judgment_model
    ? agentModelLabel(settings.value.judgment_model, props.modelChoices)
    : "使用回复模型",
);
</script>

<template>
  <section
    class="agent-section content-flow-small"
    aria-labelledby="agent-group-title"
  >
    <Heading id="agent-group-title" :level="2" variant="title" size="medium">
      群聊参与
    </Heading>
    <Checkbox
      v-model="settings.attention.proactive"
      label="主动参与普通群聊"
      :disabled="props.busy"
    />
    <List aria-label="群聊设置">
      <ExpandableListItem v-model:open="detailsOpen">
        参与判断与节奏
        <template #supporting-text>
          <span class="filter-row">
            <Chip>{{
              settings.judgment_enabled ? "判断已开启" : "直接回复"
            }}</Chip>
            <Chip v-if="settings.judgment_enabled">{{ judgmentModel }}</Chip>
          </span>
        </template>
        <template #items>
          <div role="listitem" class="agent-expanded-fields content-flow-small">
            <Checkbox
              v-model="settings.judgment_enabled"
              label="先判断是否参与"
              :disabled="props.busy"
            />
            <FormField float-label="always" label="判断模型" width="100%">
              <AgentModelSelect
                v-model="settings.judgment_model"
                mode="follow"
                :choices="props.modelChoices"
                :disabled="props.busy || !settings.judgment_enabled"
              />
            </FormField>
            <div class="agent-form-grid">
              <FormField
                float-label="always"
                label="参与积极度（0–1）"
                width="100%"
              >
                <input
                  v-model.number="settings.attention.talkativeness"
                  name="talkativeness"
                  type="number"
                  min="0"
                  max="1"
                  step="0.1"
                  :disabled="props.busy"
                />
              </FormField>
              <FormField
                float-label="always"
                label="最短关注间隔（秒）"
                width="100%"
              >
                <input
                  v-model.number="settings.attention.minimum_interval_seconds"
                  name="minimum-interval-seconds"
                  type="number"
                  min="0"
                  max="3600"
                  step="1"
                  :disabled="props.busy"
                />
              </FormField>
              <FormField
                float-label="always"
                label="发言后冷却（秒）"
                width="100%"
              >
                <input
                  v-model.number="settings.attention.reply_cooldown_seconds"
                  name="reply-cooldown-seconds"
                  type="number"
                  min="0"
                  max="3600"
                  step="1"
                  :disabled="props.busy"
                />
              </FormField>
              <FormField
                float-label="always"
                label="可积攒关注次数"
                width="100%"
              >
                <input
                  v-model.number="settings.attention.capacity"
                  name="capacity"
                  type="number"
                  min="1"
                  max="10"
                  step="1"
                  :disabled="props.busy"
                />
              </FormField>
              <FormField
                float-label="always"
                label="关注补充间隔（秒）"
                width="100%"
              >
                <input
                  v-model.number="settings.attention.refill_seconds"
                  name="refill-seconds"
                  type="number"
                  min="0.1"
                  max="3600"
                  step="0.1"
                  :disabled="props.busy"
                />
              </FormField>
            </div>
          </div>
        </template>
      </ExpandableListItem>
      <RouterLink
        to="/ai/settings/groups/channels"
        custom
        v-slot="{ href, navigate }"
      >
        <ListAction :href="href" @click="navigate">单独会话</ListAction>
      </RouterLink>
    </List>
  </section>
</template>
