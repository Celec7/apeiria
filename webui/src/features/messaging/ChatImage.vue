<script setup lang="ts">
import { computed, ref } from "vue";
import { attachmentContentUrl } from "./attachments-api";
import ImagePreviewDialog from "./ImagePreviewDialog.vue";
const props = defineProps<{ id: string; name: string | null }>();
const emit = defineEmits<{ loaded: [] }>();
const failed = ref(false),
  open = ref(false);
const url = computed(() => attachmentContentUrl(props.id));
</script>
<template>
  <figure class="chat-image">
    <button
      v-if="!failed"
      type="button"
      class="chat-image-thumbnail"
      :aria-label="`查看图片${props.name ? ` ${props.name}` : ''}`"
      @click="open = true"
    >
      <img
        :src="url"
        :alt="name || '图片'"
        width="640"
        height="480"
        loading="lazy"
        decoding="async"
        @load="emit('loaded')"
        @error="failed = true"
      />
    </button>
    <div v-else class="content-flow-small">
      <p class="type-body-medium">图片无法读取。</p>
      <a :href="url" download>下载图片</a>
    </div>
    <ImagePreviewDialog v-model:open="open" :src="url" :name="name" />
  </figure>
</template>
