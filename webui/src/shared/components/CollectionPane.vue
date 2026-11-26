<script setup lang="ts">
import { computed, onMounted, onScopeDispose, ref } from "vue";
import { SplitPane } from "@/components/yam3x/split-pane";
import { useWindowLayout } from "@/shared/layout";

const props = defineProps<{
  selected: boolean;
  label: string;
  single?: boolean;
}>();
const { desktop } = useWindowLayout();
const host = ref<HTMLElement>();
const enoughSpace = ref(true);
const width = ref(32);
const dual = computed(
  () => !props.single && desktop.value && enoughSpace.value,
);
let observer: ResizeObserver | undefined;

function measure() {
  if (!host.value) return;
  const rootFontSize = Number.parseFloat(
    getComputedStyle(document.documentElement).fontSize,
  );
  enoughSpace.value = host.value.clientWidth >= 38 * rootFontSize;
}

onMounted(() => {
  measure();
  observer = new ResizeObserver(measure);
  if (host.value) observer.observe(host.value);
  observer.observe(document.documentElement);
  window.addEventListener("resize", measure);
});

onScopeDispose(() => {
  observer?.disconnect();
  window.removeEventListener("resize", measure);
});
</script>

<template>
  <section
    ref="host"
    class="collection-layout"
    :class="{ 'collection-layout--dual': dual }"
  >
    <slot name="header" :dual="dual" />
    <SplitPane
      v-model="width"
      class="collection-split"
      content-height
      :label="label"
      :value-text="`目录 ${width}%，详情 ${100 - width}%`"
      :min="26"
      :max="54"
      :detents="[26, 32, 42, 54]"
    >
      <template #start>
        <div class="collection-surface" :hidden="!dual && selected">
          <slot name="directory" :dual="dual" />
        </div>
      </template>
      <template #end>
        <div class="collection-surface" :hidden="!dual && !selected">
          <slot name="detail" :dual="dual" />
        </div>
      </template>
    </SplitPane>
  </section>
</template>

<style scoped>
.collection-layout,
.collection-surface {
  display: grid;
  gap: var(--md-sys-spacing-16);
  min-inline-size: 0;
  align-content: start;
}
.collection-surface[hidden] {
  display: none;
}
.collection-layout--dual .collection-surface {
  padding-inline: var(--md-sys-spacing-4);
  padding-block-end: var(--md-sys-spacing-8);
}
.collection-split :deep(.yam3x-split-pane__handle) {
  display: none;
}
.collection-split :deep(.yam3x-split-pane__separator)::before {
  position: absolute;
  inset-block: 0;
  inset-inline-start: 50%;
  inline-size: 1px;
  background: var(--md-sys-color-outline-variant);
  content: "";
  pointer-events: none;
  transform: translateX(-50%);
}
</style>
