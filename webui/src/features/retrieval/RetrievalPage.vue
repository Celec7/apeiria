<script setup lang="ts">
import { computed, onMounted, onScopeDispose, ref, watch } from "vue";
import { Button } from "@/components/yam3x/button";
import { Descriptions } from "@/components/yam3x/descriptions";
import { FormField } from "@/components/yam3x/form-field";
import { Heading } from "@/components/yam3x/heading";
import { InlineMessage } from "@/components/yam3x/inline-message";
import { LinearProgressIndicator } from "@/components/yam3x/progress-indicator";
import { Select, type SelectOption } from "@/components/yam3x/select";
import { useApplication } from "@/shared/application";
import {
  createRetrievalApi,
  type EmbeddingIndexStatus,
  type RetrievalChannel,
} from "@/features/retrieval/api";

const app = useApplication();
const retrievalApi = createRetrievalApi(app);
const channels = ref<RetrievalChannel[]>([]);
const nextAfter = ref<number | null>(null);
const selectedChannel = ref("");
const status = ref<EmbeddingIndexStatus>();
const channelsLoading = ref(false);
const statusLoading = ref(false);
const busy = ref(false);
const error = ref("");
const notice = ref("");
const lifetime = new AbortController();
const selected = computed(() =>
  channels.value.find((item) => String(item.id) === selectedChannel.value),
);
const channelOptions = computed<SelectOption[]>(() =>
  channels.value.map((channel) => ({
    value: String(channel.id),
    label: `#${channel.id} · ${channel.platform} · ${channel.kind} · ${channel.target}`,
  })),
);
const coverage = computed(() => {
  if (!status.value?.source_count)
    return status.value?.history_complete ? 100 : 0;
  return Math.round(
    ((status.value.indexed_count ?? 0) / status.value.source_count) * 100,
  );
});

async function loadChannels(append = false) {
  if (channelsLoading.value || (append && nextAfter.value === null)) return;
  channelsLoading.value = true;
  error.value = "";
  try {
    const cursor = append ? nextAfter.value : null;
    const page = await retrievalApi.readChannels(cursor, lifetime.signal);
    if (lifetime.signal.aborted) return;
    channels.value = append ? [...channels.value, ...page.items] : page.items;
    nextAfter.value = page.next_after;
    if (!selectedChannel.value && channels.value.length)
      selectedChannel.value = String(channels.value[0]!.id);
  } catch (failure) {
    if (!lifetime.signal.aborted)
      error.value =
        failure instanceof Error ? failure.message : "频道列表无法读取";
  } finally {
    if (!lifetime.signal.aborted) channelsLoading.value = false;
  }
}

async function readStatus() {
  if (!selectedChannel.value || statusLoading.value) return;
  statusLoading.value = true;
  error.value = "";
  try {
    const value = await retrievalApi.readIndexStatus(
      Number(selectedChannel.value),
      lifetime.signal,
    );
    if (!lifetime.signal.aborted) status.value = value;
  } catch (failure) {
    if (!lifetime.signal.aborted)
      error.value =
        failure instanceof Error ? failure.message : "索引状态无法读取";
  } finally {
    if (!lifetime.signal.aborted) statusLoading.value = false;
  }
}

async function indexNextPage() {
  if (!selectedChannel.value || busy.value) return;
  busy.value = true;
  error.value = "";
  notice.value = "";
  try {
    const page = await retrievalApi.indexNextPage(
      Number(selectedChannel.value),
      lifetime.signal,
    );
    if (lifetime.signal.aborted) return;
    status.value = page.embedding;
    notice.value = page.vectors_indexed
      ? `已为 ${page.vectors_indexed} 条消息准备向量。`
      : "本批索引已处理；关键词历史和待索引数量已更新。";
  } catch (failure) {
    if (!lifetime.signal.aborted)
      error.value =
        failure instanceof Error ? failure.message : "索引操作未完成";
  } finally {
    if (!lifetime.signal.aborted) busy.value = false;
  }
}

watch(selectedChannel, () => {
  status.value = undefined;
  notice.value = "";
  void readStatus();
});
onMounted(() => void loadChannels());
onScopeDispose(() => lifetime.abort());
</script>

<template>
  <section
    class="retrieval-page content-flow"
    aria-labelledby="retrieval-heading"
  >
    <header class="section-toolbar">
      <div class="content-flow-small">
        <Heading id="retrieval-heading" :level="2" variant="title" size="large">
          检索
        </Heading>
      </div>
      <Button
        variant="text"
        :disabled="channelsLoading || statusLoading || busy"
        @click="selectedChannel ? readStatus() : loadChannels()"
      >
        {{ channelsLoading || statusLoading ? "正在读取…" : "重新读取" }}
      </Button>
    </header>

    <InlineMessage v-if="error" tone="error" announcement="polite">
      {{ error }}
    </InlineMessage>
    <InlineMessage v-if="notice" tone="success" announcement="polite">
      {{ notice }}
    </InlineMessage>

    <FormField label="频道" float-label="always" width="100%">
      <Select
        v-model="selectedChannel"
        :options="channelOptions"
        searchable
        :disabled="channelsLoading || busy || !channels.length"
      />
    </FormField>

    <p v-if="channelsLoading && !channels.length" role="status">
      正在读取频道…
    </p>
    <p v-else-if="!channels.length && !error" class="type-body-medium">
      还没有可检索的频道消息。
    </p>
    <Button
      v-if="nextAfter !== null"
      variant="outlined"
      :disabled="channelsLoading || busy"
      @click="loadChannels(true)"
    >
      {{ channelsLoading ? "正在读取…" : "更多频道" }}
    </Button>

    <template v-if="selected && status">
      <section class="retrieval-summary content-flow-small" aria-live="polite">
        <Heading :level="3" variant="title" size="medium">索引状态</Heading>
        <div class="retrieval-metrics">
          <p>
            <strong>{{
              status.history_complete ? "已回填历史" : "历史回填未完成"
            }}</strong>
            <span>{{ status.source_count }} 条消息已进入关键词索引</span>
          </p>
          <p v-if="status.embedding_enabled && status.indexed_count !== null">
            <strong
              >{{ status.indexed_count }} / {{ status.source_count }}</strong
            >
            <span>向量已准备</span>
          </p>
          <p v-else-if="!status.embedding_enabled">
            <strong>关键词检索可用</strong>
          </p>
          <p v-else>
            <strong>向量存储未就绪</strong>
            <span>检查 sqlite-vec 可选依赖后重试</span>
          </p>
        </div>
        <LinearProgressIndicator
          v-if="status.embedding_enabled && status.indexed_count !== null"
          :value="coverage"
          :max="100"
          aria-label="向量索引覆盖"
        />
        <Descriptions
          v-if="status.model"
          :columns="2"
          :items="[
            { key: 'model', label: '当前模型', value: status.model },
            ...(status.pending_count === null
              ? []
              : [
                  {
                    key: 'pending',
                    label: '待处理',
                    value: `${status.pending_count} 条`,
                  },
                ]),
          ]"
        />
      </section>

      <div class="retrieval-actions">
        <Button
          variant="filled"
          :disabled="busy || statusLoading"
          @click="indexNextPage"
        >
          {{ busy ? "正在索引…" : "继续索引" }}
        </Button>
      </div>
    </template>
  </section>
</template>

<style scoped>
.retrieval-metrics {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 16rem), 1fr));
  gap: 1rem 2rem;
}

.retrieval-metrics p {
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
  margin: 0;
}

.retrieval-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 1rem;
}

.retrieval-actions p {
  margin: 0;
}
</style>
