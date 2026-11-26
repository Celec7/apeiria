<script setup lang="ts">
import { computed, onScopeDispose, ref, watch } from "vue";
import { useApplication } from "@/shared/application";
import { Button } from "@/components/yam3x/button";
import { Checkbox } from "@/components/yam3x/checkbox";
import { Chip } from "@/components/yam3x/chips";
import { Descriptions } from "@/components/yam3x/descriptions";
import { FormField } from "@/components/yam3x/form-field";
import { Heading } from "@/components/yam3x/heading";
import { Icon } from "@/components/yam3x/icon";
import { InlineMessage } from "@/components/yam3x/inline-message";
import { Select, type SelectOption } from "@/components/yam3x/select";
import ModelPickerDialog from "@/features/models/ModelPickerDialog.vue";
import { createModelsRuntimeApi } from "@/features/models/runtimeApi";
import type {
  ModelSettingsEntry,
  ModelTestResult,
  Protocol,
  SupplierPreset,
  SupplierSettings,
} from "@/features/models/types";

const props = defineProps<{
  supplierId: string;
  presets: SupplierPreset[];
  credentialConfigured: boolean;
  secret: string;
  credentialCleared: boolean;
  busy: boolean;
  canReadSupplier: boolean;
  canTest: boolean;
  connectionErrors?: Partial<Record<"name" | "base_url", string>>;
}>();
const supplier = defineModel<SupplierSettings>("supplier", { required: true });
const emit = defineEmits<{
  "update:secret": [value: string];
  "clear-secret": [];
  "restore-secret": [];
  "token-limit-error": [value: string];
  "preset-applied": [];
  "add-models": [modelIds: string[]];
  "remove-supplier": [];
}>();
const app = useApplication();
const runtimeApi = createModelsRuntimeApi(app);
const selectedPreset = ref("");
const nameInput = ref<HTMLInputElement>();
const addressInput = ref<HTMLInputElement>();
const pickerOpen = ref(false);
const testingModel = ref("");
const testResult = ref<ModelTestResult>();
const testError = ref("");
const lifetime = new AbortController();
let supplierGeneration = 0;
let testGeneration = 0;
const presetOptions = computed<SelectOption[]>(() => [
  { value: "", label: "自定义连接" },
  ...props.presets.map((preset) => ({
    value: preset.id,
    label: `${preset.name} (${protocolLabel(preset.protocol)})`,
  })),
]);
const existingIds = computed(() =>
  Object.values(supplier.value.models).map((model) => model.id),
);

watch([() => props.supplierId, () => supplier.value], () => {
  supplierGeneration++;
  selectedPreset.value = "";
  testingModel.value = "";
  testResult.value = undefined;
  testError.value = "";
});

/** Return a readable name for a supported model protocol. */
function protocolLabel(protocol: Protocol): string {
  return {
    chat_completions: "OpenAI Chat Completions",
    responses: "OpenAI Responses",
    anthropic_messages: "Anthropic Messages",
  }[protocol];
}

/** Apply a saved supplier preset to the current draft. */
function usePreset(id: string): void {
  const preset = props.presets.find((item) => item.id === id);
  if (!preset) return;
  supplier.value.name = preset.name;
  supplier.value.base_url = preset.base_url;
  supplier.value.protocol = preset.protocol;
  emit("preset-applied");
}

/** Apply a preset only when the select value is a single preset ID. */
function selectPreset(value: string | string[] | null): void {
  if (typeof value === "string") usePreset(value);
}

/** Forward model IDs chosen from the catalog to the settings owner. */
function addModels(ids: string[]): void {
  emit("add-models", ids);
  pickerOpen.value = false;
}

/** Remove one model from the supplier draft. */
function removeModel(key: string): void {
  delete supplier.value.models[key];
  testResult.value = undefined;
  testError.value = "";
}

/** Apply a safe per-model token limit or report invalid input to the owner. */
function updateTokenLimit(
  model: ModelSettingsEntry,
  field: "context_window" | "max_output_tokens",
  event: Event,
): void {
  const input = event.target as HTMLInputElement;
  if (!input.value) {
    model[field] = null;
    emit("token-limit-error", "");
    return;
  }
  const value = Number(input.value);
  if (!Number.isSafeInteger(value) || value < 1) {
    emit("token-limit-error", "Token 限制必须是正整数。");
    return;
  }
  model[field] = value;
  emit("token-limit-error", "");
}

/** Test one model and show a result only for the current supplier. */
async function testModel(key: string): Promise<void> {
  if (!props.canTest || props.busy) return;
  const currentSupplierGeneration = supplierGeneration;
  const currentTestGeneration = ++testGeneration;
  testingModel.value = key;
  testResult.value = undefined;
  testError.value = "";
  try {
    const result = await runtimeApi.testModel(
      { supplier: props.supplierId, model: key },
      lifetime.signal,
    );
    if (
      !lifetime.signal.aborted &&
      currentSupplierGeneration === supplierGeneration &&
      currentTestGeneration === testGeneration
    )
      testResult.value = result;
  } catch (failure) {
    if (
      !lifetime.signal.aborted &&
      currentSupplierGeneration === supplierGeneration &&
      currentTestGeneration === testGeneration
    )
      testError.value =
        failure instanceof Error ? failure.message : "连接测试失败";
  } finally {
    if (
      !lifetime.signal.aborted &&
      currentSupplierGeneration === supplierGeneration &&
      currentTestGeneration === testGeneration
    )
      testingModel.value = "";
  }
}

onScopeDispose(() => lifetime.abort());
defineExpose({
  focusName: () => nameInput.value?.focus(),
  focusField: (field: "name" | "base_url") =>
    (field === "name" ? nameInput.value : addressInput.value)?.focus(),
});
</script>

<template>
  <div class="supplier-editor">
    <section class="content-flow-small supplier-connection">
      <header class="section-toolbar">
        <Heading :level="2" variant="title" size="large">供应商连接</Heading>
        <Checkbox
          v-model="supplier.enabled"
          label="启用供应商"
          :disabled="busy"
        />
      </header>
      <FormField
        v-if="presets.length"
        float-label="always"
        label="从模板填入"
        width="100%"
      >
        <Select
          v-model="selectedPreset"
          :options="presetOptions"
          searchable
          :disabled="busy"
          @update:model-value="selectPreset"
        />
      </FormField>
      <div class="supplier-field-pair">
        <FormField
          float-label="always"
          label="名称"
          width="100%"
          :error="connectionErrors?.name"
        >
          <input
            ref="nameInput"
            v-model="supplier.name"
            name="supplier-name"
            maxlength="128"
            autocomplete="off"
            :disabled="busy"
          />
        </FormField>
        <FormField float-label="always" label="协议" width="100%">
          <Select
            v-model="supplier.protocol"
            :options="[
              { value: 'chat_completions', label: 'OpenAI Chat Completions' },
              { value: 'responses', label: 'OpenAI Responses' },
              { value: 'anthropic_messages', label: 'Anthropic Messages' },
            ]"
            :disabled="busy"
          />
        </FormField>
      </div>
      <FormField
        float-label="always"
        label="服务地址"
        width="100%"
        :error="connectionErrors?.base_url"
      >
        <input
          ref="addressInput"
          v-model="supplier.base_url"
          type="url"
          name="supplier-base-url"
          autocomplete="url"
          :disabled="busy"
        />
      </FormField>
      <FormField
        float-label="always"
        label="Rerank 兼容端点（可选）"
        width="100%"
      >
        <input
          v-model="supplier.rerank_endpoint"
          type="url"
          name="supplier-rerank-endpoint"
          placeholder="Cohere v2"
          autocomplete="url"
          :disabled="busy"
        />
      </FormField>
      <div class="supplier-field-pair supplier-credentials">
        <FormField
          float-label="always"
          :label="credentialConfigured ? '替换密钥' : '密钥'"
          width="100%"
        >
          <input
            :value="secret"
            type="password"
            name="supplier-secret"
            autocomplete="new-password"
            :disabled="busy"
            @input="
              emit('update:secret', ($event.target as HTMLInputElement).value)
            "
          />
        </FormField>
        <div class="filter-row">
          <Chip>
            {{
              credentialCleared
                ? "保存后清除"
                : secret
                  ? "新密钥待保存"
                  : credentialConfigured
                    ? "已设置"
                    : "未设置"
            }}
          </Chip>
          <Button
            v-if="credentialConfigured && !credentialCleared"
            variant="text"
            :disabled="busy"
            @click="emit('clear-secret')"
          >
            清除
          </Button>
          <Button
            v-else-if="credentialConfigured && credentialCleared"
            variant="text"
            :disabled="busy"
            @click="emit('restore-secret')"
          >
            撤销清除
          </Button>
        </div>
      </div>
    </section>

    <section class="content-flow-small supplier-models">
      <header class="section-toolbar">
        <Heading :level="2" variant="title" size="large">供应商模型</Heading>
        <Button
          variant="filled-tonal"
          :disabled="busy"
          @click="pickerOpen = true"
        >
          <template #icon><Icon name="add" /></template>添加模型
        </Button>
      </header>
      <ul
        v-if="existingIds.length"
        class="supplier-model-list"
        role="list"
        aria-label="供应商模型"
      >
        <li
          v-for="(model, key) in supplier.models"
          :key="key"
          class="supplier-model"
        >
          <div class="section-toolbar">
            <Checkbox
              v-model="model.enabled"
              class="supplier-model-toggle"
              :label="model.id"
              :disabled="busy"
            />
            <div class="filter-row">
              <Button
                v-if="canTest && model.enabled"
                variant="text"
                :disabled="busy || testingModel === key"
                :aria-label="`${testingModel === key ? '测试中' : '测试'} ${model.id}`"
                @click="testModel(key)"
              >
                {{ testingModel === key ? "测试中" : "测试" }}
              </Button>
              <Button
                variant="text"
                :disabled="busy"
                :aria-label="`移除 ${model.id}`"
                @click="removeModel(key)"
              >
                移除
              </Button>
            </div>
          </div>
          <Descriptions
            v-if="key !== model.id"
            :columns="1"
            :items="[{ key: 'local-id', label: '本地标识', value: key }]"
          />
          <div class="supplier-field-pair">
            <FormField
              float-label="always"
              label="上下文容量（tokens）"
              width="100%"
            >
              <input
                :value="model.context_window ?? ''"
                :name="`${model.id}-context-window`"
                type="number"
                min="1"
                step="1"
                inputmode="numeric"
                placeholder="使用目录值"
                :disabled="busy"
                :aria-label="`${model.id} 上下文容量（tokens）`"
                @input="updateTokenLimit(model, 'context_window', $event)"
              />
            </FormField>
            <FormField
              float-label="always"
              label="最大输出（tokens）"
              width="100%"
            >
              <input
                :value="model.max_output_tokens ?? ''"
                :name="`${model.id}-max-output-tokens`"
                type="number"
                min="1"
                step="1"
                inputmode="numeric"
                placeholder="使用目录值"
                :disabled="busy"
                :aria-label="`${model.id} 最大输出（tokens）`"
                @input="updateTokenLimit(model, 'max_output_tokens', $event)"
              />
            </FormField>
          </div>
        </li>
      </ul>
      <p v-else class="type-body-medium">暂无模型</p>
      <InlineMessage
        v-if="testResult"
        tone="success"
        announcement="polite"
        title="连接正常"
      >
        {{ testResult.text || "模型已响应。" }}
        <Descriptions
          :columns="2"
          :items="[
            {
              key: 'input',
              label: '输入 Token',
              value: testResult.usage.input_tokens ?? '—',
            },
            {
              key: 'output',
              label: '输出 Token',
              value: testResult.usage.output_tokens ?? '—',
            },
            {
              key: 'call',
              label: '调用编号',
              value: testResult.call_id,
              fullWidth: true,
            },
          ]"
        />
      </InlineMessage>
      <InlineMessage v-if="testError" tone="error" announcement="polite">{{
        testError
      }}</InlineMessage>
    </section>
    <footer class="supplier-footer">
      <Button
        variant="text"
        aria-label="移除供应商"
        :disabled="busy"
        @click="emit('remove-supplier')"
      >
        移除
      </Button>
    </footer>
  </div>

  <ModelPickerDialog
    v-model:open="pickerOpen"
    :supplier-id="supplierId"
    :protocol="supplier.protocol"
    :existing-ids="existingIds"
    :can-read-supplier="canReadSupplier"
    @add="addModels"
  />
</template>

<style scoped>
.supplier-editor {
  container: supplier-editor / inline-size;
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: var(--md-sys-spacing-24);
  min-inline-size: 0;
}
.supplier-connection,
.supplier-models {
  gap: var(--md-sys-spacing-16);
}
.supplier-field-pair {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: var(--md-sys-spacing-12);
}
.supplier-model-list {
  display: grid;
  gap: var(--md-sys-spacing-12);
  margin: 0;
  padding: 0;
  list-style: none;
}
.supplier-model {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: var(--md-sys-spacing-12);
  padding: var(--md-sys-spacing-12) var(--md-sys-spacing-16)
    var(--md-sys-spacing-16);
  border-radius: var(--md-sys-shape-corner-large);
  background: var(--md-sys-color-surface-container-low);
}
.supplier-model-toggle {
  min-inline-size: 0;
  overflow-wrap: anywhere;
}
.supplier-footer {
  display: flex;
  justify-content: flex-end;
  border-block-start: 1px solid var(--md-sys-color-outline-variant);
  padding-block-start: var(--md-sys-spacing-8);
}
@container supplier-editor (min-width: 32rem) {
  .supplier-field-pair {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: var(--md-sys-spacing-16);
  }
  .supplier-credentials {
    align-items: center;
  }
}
</style>
