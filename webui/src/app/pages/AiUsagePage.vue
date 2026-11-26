<script setup lang="ts">
import { onMounted, ref } from "vue";
import { Button } from "@/components/yam3x/button";
import { InlineMessage } from "@/components/yam3x/inline-message";
import type { DateRangeValue } from "@/components/yam3x/date-picker";
import { useApplication } from "@/shared/application";
import { useResource } from "@/shared/composables/useResource";
import { createModelsApi } from "@/features/models/api";
import ModelsHistory from "@/features/models/ModelsHistory.vue";
import AiDailyObservations from "@/features/agent/AiDailyObservations.vue";

const today = new Date().toISOString().slice(0, 10);
const range = ref<DateRangeValue>({
  start: new Date(Date.now() - 29 * 86_400_000).toISOString().slice(0, 10),
  end: today,
});
const app = useApplication();
const modelsApi = createModelsApi(app);
const {
  value: settingsView,
  loading,
  error,
  reload,
} = useResource((signal) => modelsApi.readSettings(signal), {
  errorMessage: "模型设置无法读取",
});

onMounted(() => void reload());

function applyRange(value: DateRangeValue) {
  range.value = value;
}
</script>

<template>
  <section class="models-usage-page content-flow">
    <InlineMessage v-if="error" tone="error" announcement="polite">{{
      error
    }}</InlineMessage>
    <p v-if="loading" role="status" class="type-body-medium">
      正在读取模型设置…
    </p>
    <Button v-if="error" variant="text" :disabled="loading" @click="reload">
      重试
    </Button>
    <template v-if="settingsView">
      <ModelsHistory
        :settings="settingsView.settings"
        :active="true"
        @applied="applyRange"
      />
    </template>
    <AiDailyObservations :start="range.start" :end="range.end" />
  </section>
</template>
