<script setup lang="ts">
/** Render one selected run and its recorded execution materials. */
import { computed } from "vue";
import { RouterLink, useRoute } from "vue-router";
import { Button } from "@/components/yam3x/button";
import { Card } from "@/components/yam3x/card";
import { Chip } from "@/components/yam3x/chips";
import { Heading } from "@/components/yam3x/heading";
import { InlineMessage } from "@/components/yam3x/inline-message";
import RunMaterial from "@/features/agent/RunMaterial.vue";
import type { RunObservation, RunTraceEvent } from "@/features/agent/types";
import {
  eventLabel,
  outcomeLabel,
  timestamp,
  triggerLabel,
} from "./record-format";

const props = defineProps<{
  runId: string;
  run?: RunObservation;
  timeline: RunTraceEvent[];
  loading: boolean;
  timelineLoading: boolean;
  error: string;
  nextAfter: number | null;
  returnTo: string;
}>();
const emit = defineEmits<{ loadMore: [] }>();
const route = useRoute();

const summaryItems = computed(() => {
  const value = props.run;
  if (!value) return [];
  return [
    { key: "trigger", label: "触发", value: triggerLabel(value.trigger) },
    { key: "channel", label: "会话", value: value.channel_id },
    {
      key: "ended",
      label: "结束时间",
      value: summaryTimestamp(value.ended_at_ms),
    },
    {
      key: "duration",
      label: "耗时",
      value: `${value.duration_ms.toLocaleString("zh-CN")} ms`,
    },
  ];
});

function summaryTimestamp(value: number): string {
  const date = new Date(value);
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  const hours = String(date.getHours()).padStart(2, "0");
  const minutes = String(date.getMinutes()).padStart(2, "0");
  return `${month}-${day} ${hours}:${minutes}`;
}

const toolCalls = computed(() => {
  const calls = new Map<
    string,
    {
      step_id: string;
      call_id: string;
      tool: NonNullable<RunTraceEvent["tool"]> | null;
      status: string | null;
      kinds: Set<string>;
    }
  >();
  for (const event of props.timeline) {
    if (!event.step_id || !event.call_id || !event.kind.startsWith("tool."))
      continue;
    const key = `${event.step_id}:${event.call_id}`;
    const call = calls.get(key) ?? {
      step_id: event.step_id,
      call_id: event.call_id,
      tool: null,
      status: null,
      kinds: new Set<string>(),
    };
    call.kinds.add(event.kind);
    if (event.tool) call.tool = event.tool;
    if (event.status) call.status = event.status;
    calls.set(key, call);
  }
  return [...calls.values()].map((call) => ({
    ...call,
    kinds: [...call.kinds],
  }));
});
</script>

<template>
  <div class="object-detail content-flow">
    <p v-if="loading" role="status">正在读取执行过程…</p>
    <InlineMessage v-if="error" tone="error" announcement="polite">{{
      error
    }}</InlineMessage>
    <template v-if="run">
      <Card variant="filled">
        <template #content>
          <div class="ai-run-summary content-flow-small">
            <div class="section-toolbar">
              <div class="filter-row">
                <Heading :level="2" variant="title" size="large"
                  >执行结果</Heading
                >
                <Chip>{{ outcomeLabel(run.outcome) }}</Chip>
              </div>
              <RouterLink
                class="ai-run-settings-link"
                :to="{
                  path: `/ai/settings/groups/channels/${run.channel_id}`,
                  query: { returnTo },
                }"
              >
                调整此会话
              </RouterLink>
            </div>
            <dl class="ai-run-facts">
              <div v-for="item in summaryItems" :key="item.key">
                <dt class="type-label-large">{{ item.label }}</dt>
                <dd class="type-body-large">{{ item.value }}</dd>
              </div>
            </dl>
            <div class="ai-run-delivery">
              <span class="type-label-large">发送</span>
              <Chip
                v-for="(delivery, index) in run.deliveries"
                :key="index"
                >{{ outcomeLabel(delivery.status) }}</Chip
              >
              <span v-if="!run.deliveries.length" class="type-body-medium"
                >未发送</span
              >
              <code
                v-for="(delivery, index) in run.deliveries"
                :key="`${index}-code`"
                v-show="delivery.code"
                >{{ delivery.code }}</code
              >
            </div>
          </div>
        </template>
      </Card>

      <InlineMessage
        v-if="run.error_message"
        tone="error"
        announcement="polite"
        :title="
          run.error_code ? `执行失败（${run.error_code}）` : '执行失败'
        "
      >
        {{ run.error_message }}
      </InlineMessage>

      <section class="ai-run-flow content-flow-small">
        <Heading :level="3" variant="title" size="medium">过程</Heading>
        <p class="ai-run-stage">
          收到输入 {{ run.inputs.length }} 条消息，{{
            run.interactions.length
          }}
          条互动
        </p>
        <p v-if="!run.steps.length" class="ai-run-stage">暂无模型步骤</p>
        <article
          v-for="(step, index) in run.steps"
          :key="step.step_id"
          class="ai-run-step content-flow-small"
        >
          <header class="ai-run-step-heading">
            <strong>模型 {{ index + 1 }}</strong>
            <Chip>{{
              outcomeLabel(step.finish ?? step.code ?? step.status)
            }}</Chip>
            <span class="type-body-small color-on-surface-variant">
              {{ step.model ?? "模型未记录" }}，{{
                timestamp(step.started_at_ms)
              }}
            </span>
          </header>
          <div class="ai-run-material-grid">
            <RunMaterial
              :key="`${run.run_id}:${step.step_id}:input`"
              label="输入"
              :target="{
                kind: 'step',
                runId: run.run_id,
                stepId: step.step_id,
                material: 'input',
              }"
            />
            <RunMaterial
              :key="`${run.run_id}:${step.step_id}:parameters`"
              label="请求参数"
              :target="{
                kind: 'step',
                runId: run.run_id,
                stepId: step.step_id,
                material: 'parameters',
              }"
            />
            <RunMaterial
              :key="`${run.run_id}:${step.step_id}:output`"
              label="输出"
              :target="{
                kind: 'step',
                runId: run.run_id,
                stepId: step.step_id,
                material: 'output',
              }"
            />
          </div>
          <p v-if="step.call_id" class="ai-run-call-link">
            <RouterLink
              :to="{
                path: '/ai/usage',
                query: { call_id: step.call_id, returnTo: route.fullPath },
              }"
            >
              查看这次模型调用与用量
            </RouterLink>
          </p>
          <div
            v-for="call in toolCalls.filter(
              (item) => item.step_id === step.step_id,
            )"
            :key="`${call.step_id}:${call.call_id}`"
            class="ai-run-tool content-flow-small"
          >
            <div class="ai-run-tool-heading">
              <Heading :level="4" variant="title" size="small">
                {{ call.tool?.owner }} / {{ call.tool?.name }}
              </Heading>
              <Chip>{{ outcomeLabel(call.status ?? "running") }}</Chip>
            </div>
            <div class="ai-run-material-grid">
              <RunMaterial
                v-if="call.kinds.includes('tool.reviewed')"
                :key="`${run.run_id}:${call.step_id}:${call.call_id}:review`"
                label="审查记录"
                :target="{
                  kind: 'tool',
                  runId: run.run_id,
                  stepId: call.step_id,
                  callId: call.call_id,
                  material: 'review',
                }"
              />
              <RunMaterial
                v-if="
                  call.kinds.includes('tool.started') ||
                  call.kinds.includes('tool.task.started')
                "
                :key="`${run.run_id}:${call.step_id}:${call.call_id}:arguments`"
                label="工具参数"
                :target="{
                  kind: 'tool',
                  runId: run.run_id,
                  stepId: call.step_id,
                  callId: call.call_id,
                  material: 'arguments',
                }"
              />
              <RunMaterial
                v-if="call.kinds.includes('tool.finished')"
                :key="`${run.run_id}:${call.step_id}:${call.call_id}:execution`"
                label="执行记录"
                :target="{
                  kind: 'tool',
                  runId: run.run_id,
                  stepId: call.step_id,
                  callId: call.call_id,
                  material: 'execution',
                }"
              />
              <RunMaterial
                v-if="
                  call.kinds.includes('tool.finished') ||
                  (call.kinds.includes('tool.task.completed') &&
                    ['success', 'failed', 'unknown'].includes(
                      call.status ?? '',
                    ))
                "
                :key="`${run.run_id}:${call.step_id}:${call.call_id}:result`"
                label="工具结果"
                :target="{
                  kind: 'tool',
                  runId: run.run_id,
                  stepId: call.step_id,
                  callId: call.call_id,
                  material: 'result',
                }"
              />
            </div>
          </div>
        </article>
      </section>

      <details class="ai-run-technical">
        <summary>技术详情</summary>
        <p>Run {{ run.run_id }}</p>
        <ol>
          <li v-for="event in timeline" :key="event.event_id">
            <time :datetime="new Date(event.at_ms).toISOString()">
              {{ timestamp(event.at_ms) }}
            </time>
            <span>{{ eventLabel(event) }}</span>
            <span v-if="event.status || event.outcome">
              {{ outcomeLabel(event.status ?? event.outcome ?? "") }}
            </span>
            <code v-if="event.code">{{ event.code }}</code>
            <code v-if="event.call_id">Call {{ event.call_id }}</code>
            <code v-if="event.task_id">Task {{ event.task_id }}</code>
          </li>
        </ol>
        <Button
          v-if="nextAfter !== null"
          variant="text"
          :disabled="timelineLoading"
          @click="emit('loadMore')"
        >
          {{ timelineLoading ? "正在读取…" : "后续过程" }}
        </Button>
      </details>
    </template>
    <div v-else-if="!runId" class="selection-empty">
      <Heading :level="2" variant="headline" size="small">
        选择一条执行记录
      </Heading>
    </div>
  </div>
</template>

<style scoped>
.ai-run-summary {
  container-type: inline-size;
  min-inline-size: 0;
}

.ai-run-facts {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: var(--md-sys-spacing-16);
  margin: 0;
}

.ai-run-facts > div {
  display: grid;
  gap: var(--md-sys-spacing-4);
  min-inline-size: 0;
}

.ai-run-facts dt {
  color: var(--md-sys-color-on-surface-variant);
}

.ai-run-facts dd {
  margin: 0;
}

@container (min-width: 24rem) {
  .ai-run-facts {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@container (min-width: 44rem) {
  .ai-run-facts {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }
}

.ai-run-step-heading,
.ai-run-tool-heading {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--md-sys-spacing-8) var(--md-sys-spacing-16);
}

.ai-run-delivery {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--md-sys-spacing-8);
}

.ai-run-delivery code {
  overflow-wrap: anywhere;
  color: var(--md-sys-color-on-surface-variant);
}

.ai-run-settings-link,
.ai-run-call-link a {
  color: var(--md-sys-color-primary);
}

.ai-run-flow {
  max-inline-size: 72rem;
}

.ai-run-stage {
  margin: 0;
  padding-inline-start: var(--md-sys-spacing-16);
  border-inline-start: 2px solid var(--md-sys-color-outline-variant);
}

.ai-run-step,
.ai-run-tool {
  min-inline-size: 0;
  padding: var(--md-sys-spacing-16);
  border: 1px solid var(--md-sys-color-outline-variant);
  border-radius: var(--md-sys-shape-corner-small);
}

.ai-run-step-heading > span {
  color: var(--md-sys-color-on-surface-variant);
}

.ai-run-material-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: var(--md-sys-spacing-8);
}

.ai-run-technical {
  padding-block-start: var(--md-sys-spacing-16);
  border-block-start: 1px solid var(--md-sys-color-outline-variant);
}

.ai-run-technical summary {
  cursor: pointer;
}

.ai-run-technical ol {
  display: grid;
  gap: var(--md-sys-spacing-8);
  padding-inline-start: var(--md-sys-spacing-24);
}

.ai-run-technical li {
  display: flex;
  flex-wrap: wrap;
  gap: var(--md-sys-spacing-8);
  align-items: baseline;
  overflow-wrap: anywhere;
}

.ai-run-technical code {
  overflow-wrap: anywhere;
  color: var(--md-sys-color-on-surface-variant);
}

@media (max-width: 1199.98px) {
  .ai-run-material-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
@media (max-width: 839.98px) {
  .ai-run-material-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
