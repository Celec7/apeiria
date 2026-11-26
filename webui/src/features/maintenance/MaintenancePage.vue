<script setup lang="ts">
import { useRoute } from "vue-router";
import UpdatePanel from "./UpdatePanel.vue";
import AdvancedSettings from "./AdvancedSettings.vue";

const route = useRoute();
</script>

<template>
  <UpdatePanel v-if="route.params.section === 'system'" />
  <AdvancedSettings v-else />
</template>
