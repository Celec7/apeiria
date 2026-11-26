<script setup lang="ts">
import { computed, onScopeDispose, ref, watch } from "vue";
import { useApplication } from "@/shared/application";
import { formatNumber } from "@/shared/lib/format";
import { createAttachmentsApi } from "@/features/messaging/public";
import { Dialog } from "@/components/yam3x/dialog";
import { SelectionList, ListOption } from "@/components/yam3x/list";
import { Button } from "@/components/yam3x/button";
import { Chip } from "@/components/yam3x/chips";
import { InlineMessage } from "@/components/yam3x/inline-message";
import type { Attachment } from "@/features/messaging/public";
const props = defineProps<{ disabled?: boolean; excluded: string[] }>();
const emit = defineEmits<{ select: [file: Attachment] }>();
const app = useApplication();
const attachmentsApi = createAttachmentsApi(app);
const open = ref(false),
  busy = ref(false),
  more = ref(false),
  error = ref("");
const files = ref<Attachment[]>([]),
  selected = ref<string | string[] | null>(null);
const current = computed(() =>
  files.value.find((file) => file.id === selected.value),
);
let controller = new AbortController(),
  after: string | null = null,
  generation = 0;
async function read(next = false) {
  if (busy.value) return;
  controller.abort();
  controller = new AbortController();
  const own = ++generation;
  busy.value = true;
  error.value = "";
  const cursor = next ? (after ?? undefined) : undefined;
  try {
    const page = await attachmentsApi.readDirectory(
      { source: "upload", limit: 50, ...(cursor ? { after: cursor } : {}) },
      controller.signal,
    );
    if (own !== generation || !open.value) return;
    files.value = next ? [...files.value, ...page.items] : page.items;
    after = page.after;
    more.value = page.after !== null;
    if (!next) selected.value = null;
  } catch (failure) {
    if (own === generation && !controller.signal.aborted)
      error.value = failure instanceof Error ? failure.message : "附件无法读取";
  } finally {
    if (own === generation) busy.value = false;
  }
}
watch(open, (value) => {
  if (value) void read();
  else {
    generation++;
    controller.abort();
    busy.value = false;
    after = null;
    files.value = [];
    selected.value = null;
    error.value = "";
  }
});
function show() {
  open.value = true;
}
function choose() {
  if (current.value && !props.excluded.includes(current.value.id)) {
    emit("select", current.value);
    open.value = false;
  }
}
onScopeDispose(() => {
  generation++;
  controller.abort();
});
</script>
<template>
  <slot name="trigger" :show="show" :disabled="disabled"
    ><Button variant="text" :disabled="disabled" @click="show"
      >已有附件</Button
    ></slot
  >
  <Dialog v-model:open="open" title="选择已有附件">
    <div class="content-flow">
      <div>
        <Button variant="text" :disabled="busy" @click="read()"
          >刷新列表</Button
        >
      </div>
      <InlineMessage v-if="error" tone="error" announcement="polite">{{
        error
      }}</InlineMessage>
      <p v-if="busy" class="type-body-medium" role="status">正在读取附件…</p>
      <p v-if="!busy && !files.length && !error" class="type-body-medium">
        还没有已存附件。
      </p>
      <SelectionList v-if="files.length" v-model="selected" label="已存附件">
        <ListOption
          v-for="file in files"
          :key="file.id"
          :value="file.id"
          :disabled="excluded.includes(file.id)"
          >{{ file.name }}
          <template #supporting-text>
            <span class="filter-row">
              <Chip>{{ file.media_type }}</Chip>
              <Chip>{{ formatNumber(file.size) }} 字节</Chip>
              <Chip v-if="excluded.includes(file.id)">已在草稿</Chip>
            </span>
          </template>
        </ListOption>
      </SelectionList>
      <div v-if="more">
        <Button variant="text" :disabled="busy" @click="read(true)"
          >更多附件</Button
        >
      </div>
      <p v-if="current" class="type-label-medium preserved-text">
        {{ current.id }}
      </p>
    </div>
    <template #actions
      ><Button variant="text" @click="open = false">取消</Button
      ><Button
        variant="text"
        :disabled="!current || busy || excluded.includes(current.id)"
        @click="choose"
        >加入草稿</Button
      ></template
    >
  </Dialog>
</template>
