<script setup lang="ts">
import { computed, nextTick, onScopeDispose, ref, watch } from "vue";
import { useRoute, useRouter, type LocationQueryRaw } from "vue-router";
import { useApplication } from "@/shared/application";
import {
  createAgentObservationsApi,
  type RunMaterialTarget,
} from "@/features/agent/observations-api";
import { Button } from "@/components/yam3x/button";
import { InlineMessage } from "@/components/yam3x/inline-message";
import type { RunMaterialChunk } from "@/features/agent/types";

const props = defineProps<{
  label: string;
  target: RunMaterialTarget;
}>();
const app = useApplication();
const observationsApi = createAgentObservationsApi(app);
const route = useRoute();
const router = useRouter();
const root = ref<HTMLElement>();
const chunks = ref<string[]>([]);
const state = ref<RunMaterialChunk["state"]>();
const total = ref<number>();
const nextOffset = ref<number>();
const expiresAt = ref<number>();
const format = ref("");
const busy = ref(false);
const error = ref(false);
const currentOffset = ref(0);
let controller: AbortController | undefined;
let generation = 0;
const materialName = computed(() => props.target.material);
const materialKey = computed(() =>
  [
    props.target.kind,
    props.target.runId,
    props.target.stepId,
    props.target.kind === "tool" ? props.target.callId : "",
    props.target.material,
  ].join(":"),
);
const selected = computed(
  () =>
    route.query.step === props.target.stepId &&
    route.query.material === materialName.value &&
    String(route.query.call ?? "") ===
      (props.target.kind === "tool" ? props.target.callId : ""),
);

function clearMaterial(): void {
  controller?.abort();
  generation++;
  chunks.value = [];
  state.value = undefined;
  total.value = undefined;
  nextOffset.value = undefined;
  expiresAt.value = undefined;
  format.value = "";
  busy.value = false;
  error.value = false;
  currentOffset.value = 0;
}

async function readNext(): Promise<void> {
  if (busy.value) return;
  controller?.abort();
  const request = new AbortController();
  controller = request;
  const current = ++generation;
  busy.value = true;
  error.value = false;
  try {
    const chunk = await observationsApi.readMaterial(
      props.target,
      nextOffset.value ?? 0,
      64 * 1024,
      request.signal,
    );
    if (request.signal.aborted || current !== generation) return;
    state.value = chunk.state;
    total.value = chunk.total ?? undefined;
    nextOffset.value = chunk.next_offset ?? undefined;
    expiresAt.value = chunk.expires_at_ms ?? undefined;
    format.value = chunk.format ?? "";
    currentOffset.value = chunk.offset;
    if (chunk.text !== null) chunks.value.push(chunk.text);
  } catch {
    if (!request.signal.aborted && current === generation) error.value = true;
  } finally {
    if (!request.signal.aborted && current === generation) busy.value = false;
  }
}

async function openMaterial(): Promise<void> {
  if (!selected.value) {
    const query: LocationQueryRaw = {
      ...route.query,
      step: props.target.stepId,
      material: materialName.value,
    };
    if (props.target.kind === "tool") query.call = props.target.callId;
    else delete query.call;
    await router.push({ path: route.path, query }).catch(() => undefined);
  }
  if (selected.value) await readNext();
}

function stateText(value: RunMaterialChunk["state"] | undefined): string {
  return (
    {
      available: "材料已读取",
      expired: "材料已过期",
      missing: "材料无法核实",
      not_recorded: "没有记录此材料",
    }[value ?? "not_recorded"] ?? "材料状态未知"
  );
}

function expiresText(value: number): string {
  return new Intl.DateTimeFormat("zh-CN", {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(value);
}

watch(materialKey, clearMaterial);
watch(
  selected,
  async (value) => {
    if (!value) {
      clearMaterial();
      return;
    }
    await nextTick();
    root.value?.scrollIntoView({ block: "center" });
  },
  { flush: "post" },
);

onScopeDispose(() => {
  generation++;
  controller?.abort();
  chunks.value = [];
});
</script>

<template>
  <section
    ref="root"
    class="run-material content-flow-small"
    :data-selected="selected || undefined"
  >
    <header>
      <strong>{{ label }}</strong>
      <span v-if="state" class="type-body-small color-on-surface-variant">
        {{ stateText(state) }}<template v-if="format"> · {{ format }}</template>
      </span>
    </header>
    <p v-if="error" class="run-material-error" role="alert">
      无法读取材料。可以重试同一内容。
    </p>
    <InlineMessage v-else-if="state && state !== 'available'" tone="info">
      {{ stateText(state) }}
    </InlineMessage>
    <pre v-if="chunks.length">{{ chunks.join("") }}</pre>
    <p v-if="expiresAt" class="type-body-small color-on-surface-variant">
      保留至 {{ expiresText(expiresAt) }}
    </p>
    <Button
      v-if="
        !state || (state === 'available' && nextOffset !== undefined) || error
      "
      variant="text"
      :disabled="busy"
      @click="openMaterial"
    >
      {{
        busy
          ? "正在读取…"
          : error
            ? "重试读取"
            : state
              ? `继续读取（${(nextOffset ?? currentOffset).toLocaleString("zh-CN")} / ${(total ?? 0).toLocaleString("zh-CN")} 字节）`
              : `查看${label}`
      }}
    </Button>
  </section>
</template>

<style scoped>
.run-material {
  min-inline-size: 0;
  padding: var(--md-sys-spacing-16);
  border: 1px solid var(--md-sys-color-outline-variant);
  border-radius: var(--md-sys-shape-corner-small);
}

.run-material[data-selected="true"] {
  border-color: var(--md-sys-color-primary);
}

.run-material > header {
  display: grid;
  gap: var(--md-sys-spacing-4);
}

.run-material pre {
  max-block-size: 24rem;
  margin: 0;
  overflow: auto;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  color: var(--md-sys-color-on-surface);
  font: inherit;
}

.run-material-error {
  color: var(--md-sys-color-error);
}
</style>
