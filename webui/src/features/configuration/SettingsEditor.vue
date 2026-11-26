<script setup lang="ts">
import ConfigurationEditorView from "./ConfigurationEditorView.vue";
import { useConfigurationEditor } from "./useConfigurationEditor";

const props = defineProps<{
  section: string;
  module?: string;
  displayName?: string;
  visibleProperties?: string[];
  hiddenProperties?: string[];
  focusField?: string;
  yamlAction?: boolean;
}>();

const editor = useConfigurationEditor({
  section: () => props.section,
  module: () => props.module,
  displayName: () => props.displayName,
  visibleProperties: () => props.visibleProperties,
  hiddenProperties: () => props.hiddenProperties,
  focusField: () => props.focusField,
});
</script>

<template>
  <ConfigurationEditorView :editor="editor" :yaml-action="yamlAction" />
</template>
