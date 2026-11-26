<script setup lang="ts">
import type { Drafts } from "@/shared/drafts";
import { Dialog } from "@/components/yam3x/dialog";
import { RadioGroup, RadioButton } from "@/components/yam3x/radio-group";
import { InlineMessage } from "@/components/yam3x/inline-message";
import { Button } from "@/components/yam3x/button";
const props = defineProps<{ drafts: Drafts }>();
const choice = props.drafts.choice;
</script>
<template>
  <Dialog
    :open="drafts.open.value"
    title="处理未保存的修改"
    :description="drafts.editor.value?.title"
    :dismiss-on-escape="!drafts.busy.value"
    :dismiss-on-click-outside="!drafts.busy.value"
    @update:open="!$event && drafts.cancel()"
  >
    <InlineMessage
      v-if="drafts.error.value"
      tone="error"
      announcement="polite"
      >{{ drafts.error.value }}</InlineMessage
    >
    <RadioGroup v-model="choice" label="离开前" :disabled="drafts.busy.value">
      <RadioButton value="save">保存修改</RadioButton>
      <RadioButton value="discard">放弃修改</RadioButton>
    </RadioGroup>
    <template #actions>
      <Button
        variant="text"
        :disabled="drafts.busy.value"
        @click="drafts.cancel"
        >取消离开</Button
      >
      <Button
        variant="text"
        :disabled="drafts.busy.value"
        @click="drafts.confirm"
        >{{
          drafts.busy.value
            ? "正在保存…"
            : drafts.choice.value === "save"
              ? "保存离开"
              : "放弃离开"
        }}</Button
      >
    </template>
  </Dialog>
</template>
