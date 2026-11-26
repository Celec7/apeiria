<script setup lang="ts">
import { equal } from "@/shared/lib/equal";
import { ref, watch } from "vue";
import { FormField } from "@/components/yam3x/form-field";
import { safe, type Value } from "./schema";
const props = withDefaults(
  defineProps<{
    value?: Value;
    label: string;
    hint?: string;
    disabled?: boolean;
  }>(),
  { value: undefined },
);
const emit = defineEmits<{
  change: [value: Value];
  invalid: [message: string];
}>();
const source = ref(
  props.value === undefined ? "" : JSON.stringify(props.value, null, 2),
);
const error = ref("");
watch(
  () => props.value,
  (value) => {
    try {
      if (equal(JSON.parse(source.value), value)) return;
    } catch {
      /* A replaced field discards its incomplete local JSON. */
    }
    source.value = value === undefined ? "" : JSON.stringify(value, null, 2);
    error.value = "";
    emit("invalid", "");
  },
  { deep: true },
);
function update(event: Event) {
  source.value = (event.target as HTMLTextAreaElement).value;
  try {
    const value: Value = JSON.parse(source.value);
    if (!safe(value)) throw new Error("精度");
    error.value = "";
    emit("invalid", "");
    emit("change", value);
  } catch {
    error.value = "请输入有效 JSON；超出浏览器精度的整数请在模块 YAML 中编辑。";
    emit("invalid", error.value);
  }
}
</script>
<template>
  <FormField
    float-label="always"
    :label="`${label}（JSON）`"
    width="100%"
    :hint="hint"
    :error="error"
  >
    <textarea
      :value="source"
      :name="`${label}-json`"
      :disabled="disabled"
      rows="5"
      autocomplete="off"
      spellcheck="false"
      @input="update"
    />
    <template v-if="$slots.hint" #hint><slot name="hint" /></template>
  </FormField>
</template>
