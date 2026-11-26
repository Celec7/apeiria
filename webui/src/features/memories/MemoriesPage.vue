<script setup lang="ts">
import { onMounted, onScopeDispose, ref } from "vue";
import { Button } from "@/components/yam3x/button";
import { Chip } from "@/components/yam3x/chips";
import { Descriptions } from "@/components/yam3x/descriptions";
import { Dialog } from "@/components/yam3x/dialog";
import { EmptyState } from "@/components/yam3x/empty-state";
import { InlineMessage } from "@/components/yam3x/inline-message";
import { List, ListItem } from "@/components/yam3x/list";
import { HttpError } from "@/shared/http";
import { useApplication } from "@/shared/application";
import { createMemoriesApi, type Memory } from "@/features/memories/api";
import { formatTime } from "@/shared/lib/format";

const app = useApplication();
const memoriesApi = createMemoriesApi(app);
const memories = ref<Memory[]>([]);
const nextAfter = ref<string | null>(null);
const selected = ref<Memory>();
const loading = ref(false);
const busy = ref(false);
const error = ref("");
const notice = ref("");
const writeUncertain = ref(false);
const dialogOpen = ref(false);
const lifetime = new AbortController();

async function readPage(reset = false) {
  if (loading.value || (reset && busy.value)) return;
  loading.value = true;
  error.value = "";
  try {
    const cursor = reset ? null : nextAfter.value;
    const page = await memoriesApi.readPage(cursor, lifetime.signal);
    if (lifetime.signal.aborted) return;
    if (reset) memories.value = page.items;
    else memories.value.push(...page.items);
    nextAfter.value = page.next_after;
    if (reset) writeUncertain.value = false;
  } catch (failure) {
    if (!lifetime.signal.aborted)
      error.value = failure instanceof Error ? failure.message : "记忆无法读取";
  } finally {
    if (!lifetime.signal.aborted) loading.value = false;
  }
}

function askForget(memory: Memory) {
  selected.value = memory;
  dialogOpen.value = true;
  error.value = "";
}

async function forget() {
  const memory = selected.value;
  if (!memory || busy.value || writeUncertain.value) return;
  busy.value = true;
  error.value = "";
  notice.value = "";
  try {
    await memoriesApi.erase(memory.id, lifetime.signal);
    if (lifetime.signal.aborted) return;
    memories.value = memories.value.filter((item) => item.id !== memory.id);
    dialogOpen.value = false;
    selected.value = undefined;
    notice.value = "记忆已擦除，该条目不会再被重建。";
  } catch (failure) {
    if (lifetime.signal.aborted) return;
    if (failure instanceof HttpError && failure.status === 404) {
      dialogOpen.value = false;
      selected.value = undefined;
      busy.value = false;
      await readPage(true);
      error.value = "这条记忆已不存在，已重新读取当前列表。";
    } else {
      dialogOpen.value = false;
      selected.value = undefined;
      writeUncertain.value = true;
      error.value =
        failure instanceof Error
          ? `${failure.message}。请重新读取确认删除结果。`
          : "删除结果未确认，请重新读取确认。";
    }
  } finally {
    if (!lifetime.signal.aborted) busy.value = false;
  }
}

onMounted(() => void readPage(true));
onScopeDispose(() => lifetime.abort());
</script>

<template>
  <div class="memory-admin content-flow">
    <header class="section-toolbar">
      <Button
        :disabled="loading || busy"
        variant="text"
        @click="readPage(true)"
      >
        {{ writeUncertain ? "核对删除" : "重新读取" }}
      </Button>
    </header>
    <InlineMessage v-if="error" tone="error" announcement="polite">{{
      error
    }}</InlineMessage>
    <InlineMessage v-if="notice" tone="info">{{ notice }}</InlineMessage>
    <EmptyState
      v-if="!memories.length && !loading && !error"
      title="暂无记忆"
    />
    <List v-if="memories.length" variant="segmented">
      <ListItem v-for="memory in memories" :key="memory.id" class="memory-row">
        {{ memory.assertion }}
        <template #supporting-text>
          <div class="content-flow-small">
            <div class="filter-row">
              <Chip>{{
                memory.scope === "personal"
                  ? "个人"
                  : `会话 #${memory.channel_id}`
              }}</Chip>
              <Chip>{{
                memory.subject.kind === "group" ? "群主体" : "个人主体"
              }}</Chip>
              <Chip>{{
                memory.attribution === "direct" ? "本人陈述" : "转述"
              }}</Chip>
              <Chip>{{ memory.currency === "current" ? "当前" : "历史" }}</Chip>
            </div>
            <Descriptions
              :columns="2"
              :items="[
                {
                  key: 'subject',
                  label: '主体',
                  value: `${memory.subject.platform}:${memory.subject.id}`,
                },
                { key: 'audience', label: '可见范围', value: memory.audience },
                {
                  key: 'start',
                  label: '生效时间',
                  value: formatTime(memory.valid_from_ms),
                },
                ...(memory.valid_until_ms == null
                  ? []
                  : [
                      {
                        key: 'end',
                        label: '失效时间',
                        value: formatTime(memory.valid_until_ms),
                      },
                    ]),
              ]"
            />
            <p v-for="evidence in memory.evidence" :key="evidence.reference.id">
              来源 #{{ evidence.reference.id }}：{{ evidence.excerpt }}
            </p>
          </div>
        </template>
        <template #trailing>
          <Button
            variant="text"
            :disabled="busy"
            @click.stop="askForget(memory)"
          >
            删除
          </Button>
        </template>
      </ListItem>
    </List>
    <Button
      v-if="nextAfter"
      variant="outlined"
      :disabled="loading || busy"
      @click="readPage()"
    >
      {{ loading ? "正在读取…" : "读取更多" }}
    </Button>
    <Dialog
      v-model:open="dialogOpen"
      title="删除这条记忆？"
      description="正文、证据与向量会一起清除，该条记忆标识不会再出现；消息原文不受影响。"
      :dismiss-on-escape="!busy"
      :dismiss-on-click-outside="!busy"
    >
      <div class="dialog-actions">
        <Button variant="text" :disabled="busy" @click="dialogOpen = false">
          保留
        </Button>
        <Button variant="filled" :disabled="busy" @click="forget">
          {{ busy ? "正在删除…" : "删除记忆" }}
        </Button>
      </div>
    </Dialog>
  </div>
</template>
