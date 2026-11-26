<script setup lang="ts">
import { computed, onScopeDispose, ref } from "vue";
import { useApplication } from "@/shared/application";
import type { Restart } from "@/shared/restart";
import { Dialog } from "@/components/yam3x/dialog";
import { Button } from "@/components/yam3x/button";
import { InlineMessage } from "@/components/yam3x/inline-message";
const props = defineProps<{
  restart: Restart;
  beforeRestart: () => Promise<boolean>;
}>();
const app = useApplication();
const open = ref(false);
const busy = ref(false);
const error = ref("");
const lifetime = new AbortController();
const instance = computed(() => app.instance.value);
async function review() {
  if (busy.value) return;
  open.value = true;
  busy.value = true;
  error.value = "";
  try {
    await app.refresh(lifetime.signal);
  } catch (failure) {
    if (!lifetime.signal.aborted)
      error.value = failure instanceof Error ? failure.message : "状态无法读取";
  } finally {
    if (!lifetime.signal.aborted) busy.value = false;
  }
}
async function confirm() {
  if (!instance.value || error.value || busy.value) return;
  const target = instance.value;
  open.value = false;
  if (!(await props.beforeRestart())) return;
  await props.restart.submit(target);
}
onScopeDispose(() => lifetime.abort());
defineExpose({ review });
</script>
<template>
  <Dialog
    v-model:open="open"
    title="重启应用？"
    description="所有机器人连接将短暂中断，已保存的配置与扩展修改将在新实例中生效。"
    :dismiss-on-escape="!restart.busy.value"
    :dismiss-on-click-outside="!restart.busy.value"
  >
    <InlineMessage v-if="error" tone="error" announcement="polite">{{
      error
    }}</InlineMessage>
    <p v-else-if="busy" class="type-body-medium" role="status">
      正在确认当前实例…
    </p>
    <p v-else-if="restart.pending.value" class="type-body-medium">
      已有待确认的重启请求，请检查结果。
    </p>
    <p v-else-if="!instance?.restart_available" class="type-body-medium">
      当前由外部方式启动，请在终端或进程管理器中重启。
    </p>
    <template #actions>
      <Button
        variant="text"
        :disabled="restart.busy.value"
        @click="open = false"
        >取消</Button
      >
      <Button
        variant="text"
        :disabled="
          busy ||
          !!error ||
          !instance?.restart_available ||
          restart.busy.value ||
          !!restart.pending.value
        "
        @click="confirm"
        >重启</Button
      >
    </template>
  </Dialog>
</template>
