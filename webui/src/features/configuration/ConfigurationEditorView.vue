<script setup lang="ts">
import { Heading } from "@/components/yam3x/heading";
import { Button } from "@/components/yam3x/button";
import { Tabs } from "@/components/yam3x/tabs";
import YamlEditor from "./YamlEditor.vue";
import { InlineMessage } from "@/components/yam3x/inline-message";
import { EmptyState } from "@/components/yam3x/empty-state";
import { LoadingIndicator } from "@/components/yam3x/loading-indicator";
import SchemaField from "./SchemaField.vue";
import { type Value } from "./schema";
import type { ConfigurationEditor } from "./useConfigurationEditor";

const props = withDefaults(
  defineProps<{ editor: ConfigurationEditor; yamlAction?: boolean }>(),
  { yamlAction: false },
);
const {
  whole,
  visibleProperties,
  hiddenProperties,
  noConfiguration,
  title,
  baseline,
  values,
  source,
  mode,
  busy,
  error,
  notice,
  blocked,
  observed,
  issues,
  invalid,
  version,
  dirty,
  fieldIssues,
  formSchema,
  tabs,
  load,
  check,
  switchMode,
  save,
  reconcile,
  rebase,
  adoptObserved,
  discard,
  invalidField,
} = props.editor;
</script>

<template>
  <section
    class="configuration-editor"
    :class="{ 'configuration-editor--yaml': mode === 'yaml' }"
    :aria-label="title"
  >
    <InlineMessage
      v-if="error && !blocked"
      tone="error"
      announcement="polite"
      data-error-summary
      tabindex="-1"
    >
      {{ error }}
      <template v-if="!baseline" #actions>
        <Button variant="text" @click="load">重试</Button>
      </template>
    </InlineMessage>
    <LoadingIndicator v-if="busy && !baseline" aria-label="读取配置" />
    <InlineMessage v-if="notice" tone="info" announcement="polite">{{
      notice
    }}</InlineMessage>
    <InlineMessage v-if="baseline?.error" tone="warning" announcement="off">{{
      baseline.error
    }}</InlineMessage>
    <InlineMessage
      v-if="baseline?.registered === false"
      tone="warning"
      announcement="off"
      >模块尚未登记</InlineMessage
    >

    <EmptyState
      v-if="noConfiguration"
      title="暂无配置项"
      :heading-level="2"
      align="start"
    />
    <template v-else-if="baseline">
      <InlineMessage
        v-if="blocked || observed"
        tone="warning"
        announcement="polite"
      >
        {{ error || "文件版本已变更" }}
        <template v-if="!observed" #actions>
          <Button variant="text" :disabled="busy" @click="reconcile"
            >读取版本</Button
          >
        </template>
      </InlineMessage>
      <section
        v-if="observed"
        class="content-flow-small"
        aria-label="当前文件版本"
      >
        <Heading :level="2" variant="title" size="medium">当前文件版本</Heading>
        <pre class="source-preview">{{ observed.source }}</pre>
        <div class="filter-row">
          <Button variant="outlined" :disabled="busy" @click="adoptObserved"
            >采用文件</Button
          >
          <Button variant="text" :disabled="busy" @click="rebase"
            >保留草稿</Button
          >
        </div>
      </section>

      <form class="configuration-editor-form" @submit.prevent="save">
        <template v-if="yamlAction">
          <div v-if="mode === 'form'" class="configuration-editor-panel">
            <SchemaField
              :key="version"
              :schema="formSchema"
              :root="formSchema"
              :value="values"
              :label="title"
              path=""
              :disabled="busy"
              :issues="fieldIssues"
              :draft-errors="invalid"
              :hidden-properties="hiddenProperties"
              :visible-properties="visibleProperties"
              @change="values = ($event || {}) as Record<string, Value>"
              @invalid="invalidField"
            />
          </div>
          <YamlEditor
            v-else
            v-model="source"
            label="模块 YAML"
            :disabled="busy"
          />
        </template>
        <template v-else>
          <Tabs
            v-if="tabs.length > 1"
            :items="tabs"
            :model-value="mode"
            variant="secondary"
            layout="scrollable"
            label="编辑方式"
            @update:model-value="switchMode"
          >
            <template #panel="{ item, selected }">
              <div v-if="selected" class="configuration-editor-panel">
                <SchemaField
                  v-if="item.value === 'form'"
                  :key="version"
                  :schema="formSchema"
                  :root="formSchema"
                  :value="values"
                  :label="title"
                  path=""
                  :disabled="busy"
                  :issues="fieldIssues"
                  :draft-errors="invalid"
                  :hidden-properties="hiddenProperties"
                  :visible-properties="visibleProperties"
                  @change="values = ($event || {}) as Record<string, Value>"
                  @invalid="invalidField"
                />
                <YamlEditor
                  v-else
                  v-model="source"
                  :label="whole ? '完整 YAML' : '模块 YAML'"
                  :disabled="busy"
                />
              </div>
            </template>
          </Tabs>
          <YamlEditor
            v-else
            v-model="source"
            :label="whole ? '完整 YAML' : '模块 YAML'"
            :disabled="busy"
          />
        </template>
        <ul
          v-if="issues.length && mode === 'yaml'"
          class="content-flow-small"
          aria-label="配置校验问题"
        >
          <li v-for="(issue, index) in issues" :key="index">
            {{
              [issue.target.section, issue.target.module, ...issue.path]
                .filter((item) => item !== null)
                .join(".")
            }}：{{ issue.code }}
          </li>
        </ul>
        <InlineMessage v-if="whole && dirty" tone="warning" announcement="off"
          >保存将替换完整配置文件</InlineMessage
        >
        <div class="editor-actions">
          <span v-if="dirty && !blocked && !observed" role="status"
            >未保存</span
          >
          <div class="filter-row">
            <Button
              v-if="dirty && !blocked && !observed"
              variant="text"
              :disabled="busy"
              @click="discard"
              >放弃修改</Button
            >
            <Button
              v-if="yamlAction && !whole && mode === 'form'"
              variant="text"
              :disabled="busy"
              @click="switchMode('yaml')"
              >模块 YAML</Button
            >
            <Button
              v-if="
                yamlAction &&
                !whole &&
                mode === 'yaml' &&
                baseline.values !== null
              "
              variant="text"
              :disabled="busy"
              @click="switchMode('form')"
              >返回表单</Button
            >
            <Button
              v-if="!blocked && !observed"
              variant="outlined"
              :disabled="busy"
              @click="check"
              >校验</Button
            >
            <Button
              v-if="
                dirty && !blocked && !observed && baseline.registered !== false
              "
              type="submit"
              :disabled="busy"
            >
              {{ busy ? "正在保存" : "保存" }}
            </Button>
          </div>
        </div>
      </form>
    </template>
  </section>
</template>

<style scoped>
.configuration-editor,
.configuration-editor-form {
  display: grid;
  gap: var(--md-sys-spacing-16);
  min-inline-size: 0;
}
.configuration-editor:not(.configuration-editor--yaml) {
  max-inline-size: 48rem;
}
.configuration-editor-panel {
  padding-block: var(--md-sys-spacing-16) var(--md-sys-spacing-8);
  padding-inline: var(--md-sys-spacing-4);
}
</style>
