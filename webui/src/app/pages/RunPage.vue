<script setup lang="ts">
import { useRoute } from "vue-router";
import OverviewPage from "./OverviewPage.vue";
import DiagnosticsPage from "@/features/diagnostics/DiagnosticsPage.vue";
import LogsPage from "@/features/logs/LogsPage.vue";
import RunSettingsPanel from "@/features/run/RunSettingsPanel.vue";
const route = useRoute();
</script>
<template>
  <OverviewPage v-if="route.params.section === 'overview'" />
  <LogsPage v-else-if="route.params.section === 'logs'" />
  <DiagnosticsPage v-else-if="route.params.section === 'diagnostics'" />
  <RunSettingsPanel v-else />
</template>
