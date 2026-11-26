<script setup lang="ts">
import { nextTick, onMounted, onScopeDispose, ref, watch } from "vue";
import type { editor } from "monaco-editor/editor";
import { Button } from "@/components/yam3x/button";
import { FormField } from "@/components/yam3x/form-field";
import { InlineMessage } from "@/components/yam3x/inline-message";

const props = defineProps<{
  modelValue: string;
  label: string;
  disabled?: boolean;
}>();
const emit = defineEmits<{ "update:modelValue": [value: string] }>();
const host = ref<HTMLElement>();
const fallback = ref<HTMLTextAreaElement>();
const ready = ref(false);
const loading = ref(false);
const error = ref(false);
let alive = true;
let instance: editor.IStandaloneCodeEditor | undefined;
let model: editor.ITextModel | undefined;
let changes: { dispose(): void } | undefined;
let themeObserver: MutationObserver | undefined;

/** Create a view for the current draft without taking ownership of saving it. */
async function load() {
  if (loading.value || instance || !alive) return;
  loading.value = true;
  error.value = false;
  try {
    const { monaco } = await import("./monaco");
    if (!alive || !host.value) return;
    const focused = document.activeElement === fallback.value;
    const selection = focused
      ? [fallback.value!.selectionStart, fallback.value!.selectionEnd]
      : undefined;
    model = monaco.editor.createModel(props.modelValue, "yaml");
    model.updateOptions({ tabSize: 2, insertSpaces: true });
    instance = monaco.editor.create(host.value, {
      model,
      ariaLabel: props.label,
      readOnly: props.disabled,
      automaticLayout: true,
      minimap: { enabled: false },
      lineNumbers: "on",
      scrollBeyondLastLine: false,
      scrollbar: { alwaysConsumeMouseWheel: false },
      wordWrap: "on",
      fontSize: 14,
      tabSize: 2,
      insertSpaces: true,
      detectIndentation: false,
      padding: { top: 12, bottom: 12 },
      fixedOverflowWidgets: true,
    });
    changes = instance.onDidChangeModelContent(() => {
      const value = model!.getValue();
      if (value !== props.modelValue) emit("update:modelValue", value);
    });
    const applyTheme = () =>
      monaco.editor.setTheme(
        document.documentElement.dataset.theme === "dark" ? "vs-dark" : "vs",
      );
    applyTheme();
    themeObserver = new MutationObserver(applyTheme);
    themeObserver.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["data-theme"],
    });
    ready.value = true;
    await nextTick();
    if (alive) {
      instance?.layout();
      if (selection) {
        const start = model!.getPositionAt(selection[0]!);
        const end = model!.getPositionAt(selection[1]!);
        instance?.setSelection(
          new monaco.Range(
            start.lineNumber,
            start.column,
            end.lineNumber,
            end.column,
          ),
        );
        instance?.focus();
      }
    }
  } catch {
    ready.value = false;
    changes?.dispose();
    instance?.dispose();
    model?.dispose();
    themeObserver?.disconnect();
    instance = undefined;
    model = undefined;
    if (alive) error.value = true;
  } finally {
    if (alive) loading.value = false;
  }
}
watch(
  () => props.modelValue,
  (value) => {
    if (model && model.getValue() !== value) model.setValue(value);
  },
);
watch(
  () => props.disabled,
  (value) => instance?.updateOptions({ readOnly: !!value }),
);
watch(
  () => props.label,
  (value) => instance?.updateOptions({ ariaLabel: value }),
);
onMounted(load);
onScopeDispose(() => {
  alive = false;
  themeObserver?.disconnect();
  changes?.dispose();
  instance?.dispose();
  model?.dispose();
});
</script>
<template>
  <section class="content-flow-small" :aria-label="label">
    <div ref="host" v-show="ready" class="yaml-editor-surface" />
    <p v-if="ready" class="type-label-medium color-on-surface-variant">
      Ctrl/⌘+F 搜索 · Ctrl/⌘+M 切换 Tab 键行为
    </p>
    <template v-if="!ready">
      <p v-if="loading" role="status" class="type-body-medium">
        正在加载编辑器…
      </p>
      <InlineMessage v-if="error" tone="warning" announcement="polite"
        >代码编辑器未能加载，仍可编辑原文。<Button variant="text" @click="load"
          >重试加载</Button
        ></InlineMessage
      >
      <FormField float-label="always" label="YAML 原文" width="100%">
        <textarea
          ref="fallback"
          :value="modelValue"
          name="yaml"
          :disabled="disabled"
          rows="18"
          autocomplete="off"
          spellcheck="false"
          @input="
            emit(
              'update:modelValue',
              ($event.target as HTMLTextAreaElement).value,
            )
          "
        />
      </FormField>
    </template>
  </section>
</template>
