<script setup lang="ts">
import { computed, onScopeDispose, ref } from "vue";
import { useApplication } from "@/shared/application";
import {
  Descriptions,
  type DescriptionItem,
} from "@/components/yam3x/descriptions";
import { Heading } from "@/components/yam3x/heading";
import { Button } from "@/components/yam3x/button";
import { InlineMessage } from "@/components/yam3x/inline-message";
import { type Message, type Observation } from "./types";
import { createMessageObservationsApi } from "./message-observations-api";
const props = defineProps<{ message: Message; headingLevel?: 3 | 4 }>();
const app = useApplication();
const observationsApi = createMessageObservationsApi(app);
const observations = ref<Observation[]>(),
  busy = ref(false),
  error = ref(""),
  segmentsOpen = ref(false);
const lifetime = new AbortController();
async function raw(id: number) {
  if (busy.value) return;
  busy.value = true;
  error.value = "";
  try {
    const result = await observationsApi.read(id, lifetime.signal);
    if (!lifetime.signal.aborted) observations.value = result;
  } catch (failure) {
    if (!lifetime.signal.aborted)
      error.value =
        failure instanceof Error ? failure.message : "原始观察无法读取";
  } finally {
    if (!lifetime.signal.aborted) busy.value = false;
  }
}
onScopeDispose(() => lifetime.abort());
const states = {
  complete: "已完整解释",
  partial: "仅部分可解释",
  unsupported: "尚不支持解释",
};
const origins = {
  human: "人类",
  plugin: "插件",
  ai: "AI",
  system: "系统",
  unknown: "未知",
};
function withFullWidth(items: DescriptionItem[]) {
  return items.map((item) => ({
    ...item,
    fullWidth:
      item.fullWidth ??
      (item.value !== undefined &&
        item.value !== null &&
        String(item.value).length > 24),
  }));
}
const deliveryFacts = computed<DescriptionItem[]>(() => {
  const message = props.message;
  const names = [
    { key: "senderName", label: "名称", value: message.sender_name },
    { key: "nickname", label: "昵称", value: message.sender_nickname },
    { key: "role", label: "平台角色", value: message.platform_role },
    { key: "title", label: "头衔", value: message.sender_title },
    { key: "plugin", label: "来源插件", value: message.origin.plugin },
  ].filter(
    ({ value }) => value !== undefined && value !== null && value !== "",
  );
  const recipient = message.recipient;
  return withFullWidth([
    { key: "sender", label: "发送主体", value: message.sender },
    ...(message.sender_kind === "user"
      ? []
      : [
          {
            key: "senderKind",
            label: "主体类型",
            value: message.sender_kind,
          },
        ]),
    ...(message.sender_bot_confirmed
      ? [
          {
            key: "identity",
            label: "身份确认",
            value: "官方确认 Bot",
          },
        ]
      : []),
    ...(recipient
      ? [
          { key: "recipient", label: "接收目标", value: recipient.id },
          { key: "recipientType", label: "目标类型", value: recipient.kind },
          ...(recipient.name && recipient.name !== recipient.id
            ? [
                {
                  key: "recipientName",
                  label: "目标名称",
                  value: recipient.name,
                },
              ]
            : []),
        ]
      : []),
    ...(message.origin.kind === "human"
      ? []
      : [
          {
            key: "origin",
            label: "内容来源",
            value: origins[message.origin.kind],
          },
        ]),
    ...names,
  ]);
});
const identityFacts = computed<DescriptionItem[]>(() =>
  withFullWidth([
    { key: "id", label: "消息标识", value: props.message.id },
    {
      key: "external",
      label: "平台标识",
      value: props.message.external_id || "未知",
    },
    ...(props.message.origin.ref
      ? [
          {
            key: "reference",
            label: "来源标识",
            value: props.message.origin.ref,
          },
        ]
      : []),
    ...(props.message.reply_to
      ? [{ key: "reply", label: "平台引用", value: props.message.reply_to }]
      : []),
  ]),
);
</script>
<template>
  <div class="message-detail-sections">
    <section class="message-detail-card">
      <Heading
        class="message-detail-card-title"
        :level="headingLevel || 4"
        variant="title"
        size="small"
        >投递</Heading
      >
      <Descriptions
        :items="deliveryFacts"
        :columns="1"
        layout="inline"
        :heading-level="headingLevel || 4"
      />
    </section>
    <section class="message-detail-card">
      <Heading
        class="message-detail-card-title"
        :level="headingLevel || 4"
        variant="title"
        size="small"
        >标识</Heading
      >
      <Descriptions
        :items="identityFacts"
        :columns="1"
        layout="inline"
        :heading-level="headingLevel || 4"
      />
    </section>
    <section class="message-detail-card">
      <Heading
        class="message-detail-card-title"
        :level="headingLevel || 4"
        variant="title"
        size="small"
        >原始</Heading
      >
      <div class="message-detail-subsection">
        <p class="message-detail-label type-label-large">内容解释</p>
        <dl class="module-facts type-body-medium">
          <div>
            <dt>提及</dt>
            <dd class="preserved-text">
              <p v-if="message.content.mentions.state !== 'complete'">
                {{ states[message.content.mentions.state] }}
              </p>
              <p
                v-for="(mention, index) in message.content.mentions.value"
                :key="index"
              >
                {{ mention.kind }}　{{ mention.target || "全部"
                }}{{ mention.namespace ? `　${mention.namespace}` : ""
                }}{{
                  mention.path.length ? `　段 ${mention.path.join(".")}` : ""
                }}
              </p>
              <p v-if="!message.content.mentions.value.length">未提取到提及</p>
            </dd>
          </div>
          <div>
            <dt>引用</dt>
            <dd class="preserved-text">
              <p v-if="message.content.reply.state !== 'complete'">
                {{ states[message.content.reply.state] }}
              </p>
              <p v-if="message.content.reply.value">
                {{ message.content.reply.value.namespace }}　{{
                  message.content.reply.value.target
                }}　{{ message.content.reply.value.channel.platform }}
              </p>
              <p v-else-if="message.content.reply.state === 'complete'">
                未提取到引用
              </p>
            </dd>
          </div>
          <div>
            <dt>媒体</dt>
            <dd>
              <template v-if="message.content.media.value.length">
                {{ message.content.media.value.length }} 项
              </template>
              <template v-else-if="message.content.media.state === 'complete'">
                未提取到媒体
              </template>
              <template v-else>
                {{ states[message.content.media.state] }}
              </template>
            </dd>
          </div>
        </dl>
        <p
          v-if="
            Object.values(message.content).some((trait) => trait.issues.length)
          "
          class="type-body-medium color-on-surface-variant"
        >
          部分原生消息段无法完整解释，请结合原生消息段核对。
        </p>
      </div>
      <div class="message-detail-subsection">
        <div class="section-toolbar">
          <p class="message-detail-label type-label-large">原生消息段</p>
          <Button
            variant="text"
            :aria-label="segmentsOpen ? '收起原生消息段' : '查看原生消息段'"
            @click="segmentsOpen = !segmentsOpen"
            >{{ segmentsOpen ? "收起" : "查看" }}</Button
          >
        </div>
        <pre v-if="segmentsOpen" class="source-preview type-body-small">{{
          JSON.stringify(message.segments, null, 2)
        }}</pre>
      </div>
      <div class="message-detail-subsection">
        <div class="section-toolbar">
          <p class="message-detail-label type-label-large">原始观察</p>
          <Button variant="text" :disabled="busy" @click="raw(message.id)">{{
            busy ? "正在读取…" : "读取"
          }}</Button>
        </div>
        <InlineMessage v-if="error" tone="error" announcement="polite">{{
          error
        }}</InlineMessage>
        <p v-if="observations?.length === 0" class="type-body-medium">
          未保存原始观察。
        </p>
        <div
          v-for="observation in observations"
          :key="observation.kind"
          class="message-detail-observation"
        >
          <p class="message-detail-label type-label-large">
            {{ observation.kind === "event" ? "平台事件" : "API 调用" }}
          </p>
          <p v-if="observation.omitted" class="type-body-medium">
            {{
              observation.omitted === "size"
                ? "原始观察超过大小限制，未保留正文。"
                : "原始观察无法编码，未保留正文。"
            }}
          </p>
          <pre v-else class="source-preview type-body-small">{{
            JSON.stringify(observation.payload, null, 2)
          }}</pre>
        </div>
      </div>
    </section>
  </div>
</template>

<style scoped>
.message-detail-sections {
  display: grid;
  gap: var(--md-sys-spacing-12);
}
.message-detail-card {
  display: grid;
  gap: var(--md-sys-spacing-8);
  min-inline-size: 0;
  padding: var(--md-sys-spacing-12);
  border-radius: var(--md-sys-shape-corner-medium);
  background: var(--md-sys-color-surface-container);
}
.message-detail-card-title {
  margin: 0;
}
.message-detail-card :deep(.yam3x-descriptions) {
  --yam3x-descriptions-gap: var(--md-sys-spacing-8);
}
.message-detail-card
  :deep(.yam3x-descriptions--inline .yam3x-descriptions__item--full) {
  grid-template-columns: minmax(0, 1fr);
  gap: var(--md-sys-spacing-4);
}
.message-detail-subsection {
  display: grid;
  gap: var(--md-sys-spacing-4);
  min-inline-size: 0;
}
.message-detail-subsection + .message-detail-subsection {
  padding-block-start: var(--md-sys-spacing-8);
  border-block-start: 1px solid var(--md-sys-color-outline-variant);
}
.message-detail-label {
  margin: 0;
  color: var(--md-sys-color-on-surface-variant);
}
.message-detail-observation {
  display: grid;
  gap: var(--md-sys-spacing-4);
}
.message-detail-card :deep(.source-preview) {
  max-block-size: none;
  overflow: visible;
}
</style>
