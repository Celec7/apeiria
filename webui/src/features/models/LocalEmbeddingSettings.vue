<script setup lang="ts">
import { computed, onMounted, onScopeDispose, ref, watch } from "vue";
import { useApplication } from "@/shared/application";
import { useResource } from "@/shared/composables/useResource";
import { Button } from "@/components/yam3x/button";
import { Checkbox } from "@/components/yam3x/checkbox";
import { Descriptions } from "@/components/yam3x/descriptions";
import { FormField } from "@/components/yam3x/form-field";
import { InlineMessage } from "@/components/yam3x/inline-message";
import { LoadingIndicator } from "@/components/yam3x/loading-indicator";
import { Select, type SelectOption } from "@/components/yam3x/select";
import { createModelsRuntimeApi } from "@/features/models/runtimeApi";
import type {
  EmbeddingSettings,
  EmbeddingPreparation,
} from "@/features/models/types";

const props = defineProps<{ busy: boolean; canPrepare: boolean }>();
const settings = defineModel<EmbeddingSettings>("settings", { required: true });
const app = useApplication();
const runtimeApi = createModelsRuntimeApi(app);
const {
  value: availableModels,
  loading,
  error: catalogError,
  reload,
} = useResource((signal) => runtimeApi.readEmbeddingModels(signal), {
  errorMessage: "本地模型目录无法读取",
});
const preparation = ref<EmbeddingPreparation>();
const preparationError = ref("");
const preparing = ref(false);
const lifetime = new AbortController();
let modelGeneration = 0;
const modelOptions = computed<SelectOption[]>(() => [
  { value: "", label: "选择模型" },
  ...(availableModels.value?.map((item) => ({
    value: item.model,
    label: `${item.model}${item.quantized ? "（INT8）" : ""}`,
  })) ?? []),
]);
const selectedOption = computed(() =>
  availableModels.value?.find((item) => item.model === settings.value.model),
);
const modelId = computed({
  get: () => settings.value.model ?? "",
  set: (value: string | string[] | null) => {
    settings.value.model = typeof value === "string" && value ? value : null;
  },
});

watch(
  () => settings.value.model,
  () => {
    modelGeneration++;
    preparation.value = undefined;
    preparationError.value = "";
  },
);

async function prepare(): Promise<void> {
  if (!props.canPrepare || preparing.value) return;
  const generation = modelGeneration;
  preparing.value = true;
  preparation.value = undefined;
  preparationError.value = "";
  try {
    const result = await runtimeApi.prepareEmbedding(lifetime.signal);
    if (!lifetime.signal.aborted && generation === modelGeneration)
      preparation.value = result;
  } catch (failure) {
    if (!lifetime.signal.aborted && generation === modelGeneration)
      preparationError.value =
        failure instanceof Error ? failure.message : "本地模型准备失败";
  } finally {
    if (!lifetime.signal.aborted) preparing.value = false;
  }
}

onMounted(() => void reload());
onScopeDispose(() => lifetime.abort());
</script>

<template>
  <div class="content-flow-small">
    <Checkbox
      v-model="settings.enabled"
      label="启用本地检索"
      :disabled="busy"
    />
    <FormField
      v-if="availableModels?.length"
      float-label="always"
      label="Embedding 模型"
      width="100%"
    >
      <Select
        v-model="modelId"
        :options="modelOptions"
        searchable
        :disabled="busy || loading || preparing"
      />
    </FormField>
    <LoadingIndicator v-if="loading" aria-label="读取本地模型目录" />
    <InlineMessage v-if="catalogError" tone="error" announcement="polite">
      {{ catalogError }}
      <template #actions>
        <Button variant="text" :disabled="loading" @click="reload">
          重新读取
        </Button>
      </template>
    </InlineMessage>
    <p
      v-else-if="availableModels && !availableModels.length && !loading"
      class="type-body-medium"
    >
      暂无可选模型
    </p>
    <Descriptions
      v-if="selectedOption && !preparation"
      :columns="2"
      :items="[
        {
          key: 'dimensions',
          label: '向量维数',
          value: `${selectedOption.dimensions} 维`,
        },
        {
          key: 'size',
          label: '文件体积',
          value: `${selectedOption.file_size_gb} GB`,
        },
      ]"
    />
    <div v-if="canPrepare || preparing">
      <Button variant="filled-tonal" :disabled="preparing" @click="prepare">
        {{ preparing ? "准备中" : "准备模型" }}
      </Button>
    </div>
    <InlineMessage
      v-if="preparation"
      tone="success"
      announcement="polite"
      title="本地模型已准备并验证"
    >
      <Descriptions
        :columns="2"
        :items="[
          {
            key: 'model',
            label: '模型',
            value: preparation.model,
            fullWidth: true,
          },
          {
            key: 'dimensions',
            label: '向量维数',
            value: `${preparation.dimensions} 维`,
          },
          {
            key: 'engine',
            label: '运行引擎',
            value: `FastEmbed ${preparation.engine_version}`,
          },
        ]"
      />
    </InlineMessage>
    <InlineMessage v-if="preparationError" tone="error" announcement="polite">
      {{ preparationError }}
    </InlineMessage>
    <p
      v-if="
        !canPrepare && settings.enabled && settings.model && !busy && !preparing
      "
      class="type-body-medium"
    >
      保存并应用后可准备模型
    </p>
  </div>
</template>
