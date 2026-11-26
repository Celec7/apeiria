<script setup lang="ts">
import { onMounted, onScopeDispose, ref } from "vue";
import { useApplication } from "@/shared/application";
import { HttpError } from "@/shared/http";
import { createWebChatConversationsApi } from "./conversations-api";
import type { Conversation } from "./state";
import {
  createAgentSettingsApi,
  type AgentSettingsView,
} from "@/features/agent/public";
import { Button } from "@/components/yam3x/button";
import { Dialog } from "@/components/yam3x/dialog";
import { FormField } from "@/components/yam3x/form-field";
import { Heading } from "@/components/yam3x/heading";
import { Icon } from "@/components/yam3x/icon";
import { InlineMessage } from "@/components/yam3x/inline-message";
import ChatThread from "./ChatThread.vue";
import { EntityAvatar } from "@/features/messaging/public";
const props = defineProps<{ conversation: Conversation }>();
const emit = defineEmits<{ changed: [conversation: Conversation] }>();
const app = useApplication(),
  conversationsApi = createWebChatConversationsApi(app),
  agentApi = createAgentSettingsApi(app);
const agent = ref<AgentSettingsView>();
const lifetime = new AbortController();
async function readAgent() {
  try {
    agent.value = await agentApi.read(lifetime.signal);
  } catch {
    if (!lifetime.signal.aborted) agent.value = undefined;
  }
}
const metaOpen = ref(false),
  metaAction = ref<"rename" | "archive" | "restore">("rename"),
  metaName = ref(""),
  metaBusy = ref(false),
  metaError = ref(""),
  metaUnknown = ref(false),
  metaObserved = ref<Conversation>();
let metaTarget: Conversation | undefined;
function openMeta(action: "rename" | "archive" | "restore") {
  if (metaUnknown.value) {
    metaOpen.value = true;
    return;
  }
  metaAction.value = action;
  metaTarget = props.conversation;
  metaName.value = metaTarget.name;
  metaError.value = "";
  metaUnknown.value = false;
  metaObserved.value = undefined;
  metaOpen.value = true;
}
async function changeMeta(check = false) {
  if (!metaTarget || metaBusy.value) return;
  metaBusy.value = true;
  metaError.value = "";
  try {
    const value = check
      ? await conversationsApi.read(metaTarget.id, lifetime.signal)
      : metaAction.value === "rename"
        ? await conversationsApi.rename(
            metaTarget.id,
            metaName.value,
            lifetime.signal,
          )
        : metaAction.value === "archive"
          ? await conversationsApi.archive(metaTarget.id, lifetime.signal)
          : await conversationsApi.restore(metaTarget.id, lifetime.signal);
    if (lifetime.signal.aborted) return;
    emit("changed", value);
    if (check) {
      metaObserved.value = value;
      metaUnknown.value = false;
    } else metaOpen.value = false;
  } catch (failure) {
    if (!lifetime.signal.aborted) {
      metaUnknown.value =
        metaUnknown.value ||
        !(failure instanceof HttpError) ||
        failure.status === 0 ||
        failure.status >= 500;
      metaError.value = metaUnknown.value
        ? "修改结果未确认，请读取原对话核对，不会自动重发。"
        : failure instanceof Error
          ? failure.message
          : "修改未完成";
    }
  } finally {
    if (!lifetime.signal.aborted) metaBusy.value = false;
  }
}
onMounted(readAgent);
onScopeDispose(() => lifetime.abort());
</script>
<template>
  <div class="chat-detail-top">
    <div class="conversation-header">
      <div class="conversation-heading">
        <Button
          class="conversation-back"
          variant="text"
          href="#/messages"
          aria-label="返回会话目录"
          ><template #icon><Icon name="arrow_back" /></template
        ></Button>
        <EntityAvatar
          class="conversation-avatar conversation-avatar--header"
          icon="forum"
        />
        <div class="conversation-heading-text">
          <Heading
            :level="2"
            variant="title"
            size="medium"
            class="conversation-title"
            :title="conversation.name"
            >{{ conversation.name }}</Heading
          >
          <p class="conversation-subtitle">
            <span>WebChat</span><span aria-hidden="true"> · </span
            ><span>{{ conversation.kind === "private" ? "私聊" : "群聊" }}</span
            ><template v-if="conversation.archived"
              ><span aria-hidden="true"> · </span><span>已归档</span></template
            >
          </p>
        </div>
      </div>
      <div class="conversation-actions">
        <Button variant="text" @click="openMeta('rename')">改名</Button>
        <Button
          variant="text"
          @click="openMeta(conversation.archived ? 'restore' : 'archive')"
          >{{ conversation.archived ? "恢复对话" : "归档" }}</Button
        >
      </div>
    </div>
  </div>
  <ChatThread
    :key="conversation.id"
    :conversation="conversation"
    :track-replies="
      agent?.running_settings?.enabled ?? agent?.settings.enabled ?? false
    "
  />
  <Dialog
    v-model:open="metaOpen"
    :title="
      metaAction === 'rename'
        ? '修改对话名称'
        : metaAction === 'archive'
          ? '归档此对话？'
          : '恢复此对话？'
    "
    :dismiss-on-escape="!metaBusy"
    :dismiss-on-click-outside="!metaBusy"
  >
    <p v-if="metaTarget && metaAction !== 'rename'" class="preserved-text">
      {{ metaTarget.name }}
    </p>
    <form
      id="webchat-metadata"
      class="content-flow dialog-fields"
      @submit.prevent="changeMeta()"
    >
      <FormField
        v-if="metaAction === 'rename'"
        float-label="always"
        label="名称"
        width="100%"
        ><input
          v-model="metaName"
          name="conversation-name"
          autocomplete="off"
          required
          maxlength="128"
          :disabled="metaBusy || metaUnknown || !!metaObserved"
      /></FormField>
      <p v-else class="type-body-medium">
        {{
          metaAction === "archive"
            ? "保留历史与分发结果，停止接纳新输入。已开始的插件处理仍可完成。"
            : "恢复原对话，允许新输入，不重放历史消息。"
        }}
      </p>
      <InlineMessage v-if="metaError" tone="error" announcement="polite">{{
        metaError
      }}</InlineMessage>
      <p v-if="metaObserved" class="type-body-medium preserved-text">
        当前名称：{{ metaObserved.name }}　{{
          metaObserved.archived ? "已归档" : "使用中"
        }}
      </p>
    </form>
    <template #actions
      ><Button variant="text" :disabled="metaBusy" @click="metaOpen = false"
        >关闭</Button
      ><Button
        v-if="metaUnknown"
        variant="text"
        :disabled="metaBusy"
        @click="changeMeta(true)"
        >读取对话</Button
      ><Button
        v-else-if="!metaObserved"
        type="submit"
        form="webchat-metadata"
        variant="text"
        :disabled="metaBusy"
        >{{
          metaAction === "rename"
            ? "保存名称"
            : metaAction === "archive"
              ? "归档"
              : "恢复"
        }}</Button
      ></template
    >
  </Dialog>
</template>
