<script setup lang="ts">
import { ref } from "vue";
import { Button } from "@/components/yam3x/button";
import { Dialog } from "@/components/yam3x/dialog";
const props = defineProps<{ src: string; name: string | null }>();
const open = defineModel<boolean>("open", { default: false });
const failed = ref(false);
const aspect = ref(16 / 9);
function loaded(event: Event) {
  const image = event.currentTarget as HTMLImageElement;
  if (image.naturalWidth > 0 && image.naturalHeight > 0)
    aspect.value = image.naturalWidth / image.naturalHeight;
}
</script>
<template>
  <Dialog
    v-model:open="open"
    class="image-preview-dialog"
    :title="props.name || '图片预览'"
    show-close-button
    close-label="关闭图片预览"
  >
    <img
      v-if="!failed"
      class="image-preview"
      :style="{ '--image-aspect': aspect }"
      :src="props.src"
      :alt="props.name || '图片'"
      width="1280"
      height="720"
      decoding="async"
      @load="loaded"
      @error="failed = true"
    />
    <p v-else class="type-body-medium">图片无法读取。</p>
    <template #actions>
      <Button
        variant="text"
        :href="props.src"
        download
        :aria-label="`下载 ${props.name || '图片'}`"
        >下载图片</Button
      >
    </template>
  </Dialog>
</template>
