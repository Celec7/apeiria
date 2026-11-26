<script setup lang="ts">
import { computed } from "vue";
import { FormField } from "@/components/yam3x/form-field";
import { Select } from "@/components/yam3x/select";
import { Option } from "@/components/yam3x/option";
import { Checkbox } from "@/components/yam3x/checkbox";
import { InlineMessage } from "@/components/yam3x/inline-message";
import { kindNames, scopeError, type Scope } from "./types";
const props = defineProps<{
  modelValue: Scope;
  context?: boolean;
  disabled?: boolean;
}>();
const emit = defineEmits<{ "update:modelValue": [value: Scope] }>();
const error = computed(() => scopeError(props.modelValue));
function set<K extends keyof Scope>(key: K, value: Scope[K]) {
  emit("update:modelValue", { ...props.modelValue, [key]: value });
}
function text(
  key: "platform" | "bot" | "parent" | "channel" | "user",
  event: Event,
) {
  set(key, (event.target as HTMLInputElement).value || null);
}
</script>
<template>
  <div class="scope-fields content-flow">
    <FormField
      float-label="always"
      label="平台命名空间"
      width="100%"
      hint="如 onebot.v11、onebot.v12.qq、webchat。"
      ><input
        :value="modelValue.platform || ''"
        name="scope-platform"
        autocomplete="off"
        autocapitalize="none"
        spellcheck="false"
        :required="context"
        :disabled="disabled"
        maxlength="128"
        @input="text('platform', $event)"
    /></FormField>
    <FormField
      float-label="always"
      label="原生 Bot ID"
      width="100%"
      :hint="context ? '填写实际观察到的 Bot 标识。' : '留空表示不限定 Bot。'"
      ><input
        :value="modelValue.bot || ''"
        name="scope-bot"
        autocomplete="off"
        autocapitalize="none"
        spellcheck="false"
        :required="context"
        :disabled="disabled"
        maxlength="256"
        @input="text('bot', $event)"
    /></FormField>
    <FormField float-label="always" label="场景类型" width="100%"
      ><Select
        :model-value="modelValue.kind || 'any'"
        :disabled="disabled"
        @update:model-value="
          set(
            'kind',
            !$event || $event === 'any' ? null : ($event as Scope['kind']),
          )
        "
        ><Option
          value="any"
          :label="context ? '未知／未提供' : '不限'" /><Option
          v-for="(label, kind) in kindNames"
          :key="kind"
          :value="kind"
          :label="label" /></Select
    ></FormField>
    <div class="content-flow-small">
      <FormField
        float-label="always"
        label="父场景 ID"
        width="100%"
        :hint="
          context
            ? '留空表示未知，明确不存在请勾选下方选项。'
            : '留空表示不限，明确不存在请勾选下方选项。'
        "
        ><input
          :value="modelValue.parent ?? ''"
          name="scope-parent"
          autocomplete="off"
          autocapitalize="none"
          spellcheck="false"
          :disabled="disabled || modelValue.parent === ''"
          maxlength="512"
          @input="text('parent', $event)" /></FormField
      ><Checkbox
        label="明确无父场景"
        :model-value="modelValue.parent === ''"
        :disabled="disabled"
        @update:model-value="set('parent', $event ? '' : null)"
      />
    </div>
    <FormField
      float-label="always"
      label="原生会话 ID"
      width="100%"
      :hint="context ? '仅填写实际观察到的会话标识。' : '留空表示不限定会话。'"
      ><input
        :value="modelValue.channel || ''"
        name="scope-channel"
        autocomplete="off"
        autocapitalize="none"
        spellcheck="false"
        :disabled="disabled"
        maxlength="512"
        @input="text('channel', $event)"
    /></FormField>
    <FormField
      float-label="always"
      label="原生用户 ID"
      width="100%"
      :hint="context ? '填写原生事件中的用户标识。' : '留空表示不限定用户。'"
      ><input
        :value="modelValue.user || ''"
        name="scope-user"
        autocomplete="off"
        autocapitalize="none"
        spellcheck="false"
        :disabled="disabled"
        maxlength="512"
        @input="text('user', $event)"
    /></FormField>
    <InlineMessage v-if="error" tone="error" announcement="polite">{{
      error
    }}</InlineMessage>
  </div>
</template>
