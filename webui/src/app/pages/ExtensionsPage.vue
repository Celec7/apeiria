<script setup lang="ts">
import { useRoute } from "vue-router";
import ExtensionListPage from "@/features/extensions/ExtensionListPage.vue";
import StorePage from "@/features/extensions/StorePage.vue";
import AccessPage from "@/features/access/AccessPage.vue";

const route = useRoute();
</script>
<template>
  <ExtensionListPage
    v-if="route.params.section === 'plugins'"
    key="plugins"
    kind="plugin"
  />
  <ExtensionListPage
    v-else-if="route.params.section === 'adapters'"
    key="adapters"
    kind="adapter"
  />
  <StorePage v-else-if="route.params.section === 'store'" />
  <AccessPage v-else />
</template>
