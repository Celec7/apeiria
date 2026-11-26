<script setup lang="ts">
import { computed } from "vue";
import type { ModelChoice, ModelRef } from "@/features/agent/types";
import { Select, type SelectOption } from "@/components/yam3x/select";

type SelectionMode = "required" | "follow" | "optional";
const FOLLOW_MODEL = "follow";

const props = defineProps<{
  choices: ModelChoice[];
  mode: SelectionMode;
  disabled?: boolean;
}>();
const model = defineModel<ModelRef | null>({ required: true });
const options = computed<SelectOption[]>(() => [
  ...(props.mode === "follow"
    ? [{ value: FOLLOW_MODEL, label: "跟随回复模型" }]
    : [
        {
          value: "",
          label: props.mode === "required" ? "选择回复模型" : "关闭",
          ...(props.mode === "required" ? { disabled: true } : {}),
        },
      ]),
  ...props.choices.map((choice) => ({
    value: choice.value,
    label: choice.available ? choice.label : `${choice.label}（未启用）`,
    disabled: !choice.available,
  })),
]);
const selection = computed({
  get: () =>
    model.value
      ? JSON.stringify([model.value.supplier, model.value.model])
      : props.mode === "follow"
        ? FOLLOW_MODEL
        : "",
  set: (value: string) => {
    if (value === FOLLOW_MODEL && props.mode === "follow") {
      model.value = null;
      return;
    }
    if (value === "" && props.mode !== "follow") {
      model.value = null;
      return;
    }
    const choice = props.choices.find((item) => item.value === value);
    if (!choice) {
      if (props.mode !== "follow") model.value = null;
      return;
    }
    const [supplier, modelId] = JSON.parse(choice.value) as [string, string];
    model.value = { supplier, model: modelId };
  },
});
</script>

<template>
  <Select v-model="selection" :options="options" searchable :disabled="disabled" />
</template>
