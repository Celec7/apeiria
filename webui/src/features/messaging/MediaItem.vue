<script setup lang="ts">
import { onScopeDispose, ref } from "vue";
import { useApplication } from "@/shared/application";
import { formatNumber } from "@/shared/lib/format";
import {
  attachmentContentUrl,
  createAttachmentsApi,
} from "@/features/messaging/attachments-api";
import { Button } from "@/components/yam3x/button";
import { Chip } from "@/components/yam3x/chips";
import { InlineMessage } from "@/components/yam3x/inline-message";
import ImagePreviewDialog from "./ImagePreviewDialog.vue";
import type { Attachment, Media } from "./types";
const props = defineProps<{ media: Media; message: number }>();
const app = useApplication();
const attachmentsApi = createAttachmentsApi(app);
const file = ref<Attachment>(),
  busy = ref(false),
  error = ref("");
const previewOpen = ref(false);
const lifetime = new AbortController();
async function obtain() {
  if (busy.value) return;
  busy.value = true;
  error.value = "";
  try {
    const value =
      props.media.source === "attachment" && props.media.id
        ? await attachmentsApi.read(props.media.id, lifetime.signal)
        : await attachmentsApi.cacheMessageMedia(
            props.message,
            props.media.path,
            lifetime.signal,
          );
    if (!lifetime.signal.aborted) file.value = value;
  } catch (failure) {
    if (!lifetime.signal.aborted)
      error.value = failure instanceof Error ? failure.message : "附件不可用";
  } finally {
    if (!lifetime.signal.aborted) busy.value = false;
  }
}
onScopeDispose(() => lifetime.abort());
const names = {
  image: "图片",
  voice: "语音",
  audio: "音频",
  video: "视频",
  file: "文件",
};
</script>
<template>
  <div class="content-flow-small">
    <div class="section-toolbar">
      <span class="filter-row preserved-text">
        {{ media.name || names[media.kind] }}
        <Chip>{{
          media.source === "attachment" ? "已存附件" : "平台引用"
        }}</Chip>
      </span>
      <Button v-if="!file" variant="text" :disabled="busy" @click="obtain">{{
        busy
          ? "正在读取…"
          : media.source === "attachment"
            ? "读取附件"
            : "获取附件"
      }}</Button>
      <div v-else class="filter-row">
        <Button
          variant="text"
          :href="attachmentContentUrl(file.id)"
          download
          :aria-label="`下载 ${file.name}`"
          >下载附件</Button
        >
      </div>
    </div>
    <div v-if="file" class="filter-row">
      <Chip>{{ file.media_type }}</Chip>
      <Chip>{{ formatNumber(file.size) }} 字节</Chip>
    </div>
    <InlineMessage v-if="error" tone="error" announcement="polite">{{
      error
    }}</InlineMessage>
    <template v-if="file && file.media_type.startsWith('image/')">
      <button
        type="button"
        class="media-thumbnail"
        aria-label="查看图片"
        @click="previewOpen = true"
      >
        <img
          :src="attachmentContentUrl(file.id)"
          :alt="file.name"
          width="640"
          height="480"
          loading="lazy"
          decoding="async"
          @error="error = '图片无法读取，请重新读取附件核对。'"
        />
      </button>
      <ImagePreviewDialog
        v-model:open="previewOpen"
        :src="attachmentContentUrl(file.id)"
        :name="file.name"
      />
    </template>
  </div>
</template>
