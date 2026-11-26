<script setup lang="ts">
import { computed } from "vue";
import { markdown } from "./markdown";
const props = defineProps<{ source: string }>();
const content = computed(() => markdown(props.source));
</script>
<template>
  <!-- Only the fixed Markdown parser owns this HTML; raw source is never assigned here. -->
  <div class="markdown-content type-body-medium" v-html="content" />
</template>
