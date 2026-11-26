<script setup lang="ts">
import { ref, watch } from "vue";
import { Icon } from "@/components/yam3x/icon";
const props = defineProps<{ src?: string | null; icon: string }>();
const failed = ref(false);
watch(
  () => props.src,
  () => {
    failed.value = false;
  },
);
</script>
<template>
  <span class="entity-avatar" aria-hidden="true">
    <img
      v-if="src && !failed"
      :src="src"
      alt=""
      loading="lazy"
      decoding="async"
      referrerpolicy="no-referrer"
      @error="failed = true"
    />
    <Icon v-else :name="icon" />
  </span>
</template>
<style scoped>
.entity-avatar {
  display: grid;
  place-items: center;
  overflow: hidden;
  border-radius: 50%;
  background: var(--md-sys-color-primary-container);
  color: var(--md-sys-color-on-primary-container);
}
.entity-avatar img {
  inline-size: 100%;
  block-size: 100%;
  object-fit: cover;
}
.entity-avatar .yam3x-icon {
  --yam3x-icon-size: 22px;
}
</style>
