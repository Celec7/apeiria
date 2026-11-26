<script setup lang="ts">
import {
  computed,
  onMounted,
  onScopeDispose,
  ref,
  shallowRef,
  watch,
} from "vue";
import { RouterLink, useRoute, useRouter } from "vue-router";
import { useApplication } from "@/shared/application";
import { HttpError } from "@/shared/http";
import AutocompleteField from "@/shared/components/AutocompleteField.vue";
import { createMessagingChannelsApi } from "@/features/messaging/channels-api";
import type { ChannelDirectoryQuery } from "@/features/messaging/channels-api";
import { createWebChatConversationsApi } from "@/features/webchat/conversations-api";
import type { NewConversation } from "@/features/webchat/conversations-api";
import type { Conversation } from "@/features/webchat/state";
import WebChatConversation from "@/features/webchat/WebChatConversation.vue";
import PendingInput from "@/features/webchat/PendingInput.vue";
import NativeConversation from "@/features/messaging/NativeConversation.vue";
import EntityAvatar from "@/features/messaging/EntityAvatar.vue";
import {
  channelLabel,
  identity,
  kinds,
  type Channel,
  type Kind,
} from "@/features/messaging/types";
import { Button } from "@/components/yam3x/button";
import { Checkbox } from "@/components/yam3x/checkbox";
import { Dialog } from "@/components/yam3x/dialog";
import { EmptyState } from "@/components/yam3x/empty-state";
import { FormField } from "@/components/yam3x/form-field";
import { Heading } from "@/components/yam3x/heading";
import { Icon } from "@/components/yam3x/icon";
import { InlineMessage } from "@/components/yam3x/inline-message";
import { List, ListAction } from "@/components/yam3x/list";
import { LoadingIndicator } from "@/components/yam3x/loading-indicator";
import { Option } from "@/components/yam3x/option";
import { RadioGroup, RadioButton } from "@/components/yam3x/radio-group";
import { Select } from "@/components/yam3x/select";
const app = useApplication(),
  channelsApi = createMessagingChannelsApi(app),
  conversationsApi = createWebChatConversationsApi(app),
  route = useRoute(),
  router = useRouter();
const channels = ref<Channel[]>([]),
  selectedChannel = ref<Channel>();
const knownChannels = shallowRef<Channel[]>([]);
const error = ref(""),
  selectedError = ref(""),
  busy = ref(false),
  selectedBusy = ref(false),
  more = ref(false);
const platform = ref(""),
  bot = ref(""),
  kind = ref<Kind | "any">("any"),
  target = ref(""),
  parent = ref(""),
  noParent = ref(false),
  filtersOpen = ref(false),
  search = ref(""),
  showArchived = ref(false);
let directoryController = new AbortController(),
  selectionController = new AbortController();
let directoryGeneration = 0,
  selectionGeneration = 0,
  alive = true;
const applied = ref<ChannelDirectoryQuery>({});
const id = computed(() => identity(route.params.channel));
const hasSelection = computed(() => route.params.channel !== undefined);
const filtered = computed(() => Object.keys(applied.value).length > 0);
function applyFilters() {
  filtersOpen.value = false;
  void read();
}
const selectedConversation = computed<Conversation | undefined>(() => {
  const channel = selectedChannel.value;
  if (
    !channel ||
    channel.platform !== "webchat" ||
    (channel.kind !== "private" && channel.kind !== "group")
  )
    return undefined;
  return {
    id: channel.target,
    name: channel.display_name || channel.target,
    kind: channel.kind,
    channel_id: channel.id,
    archived: channel.archived === true,
  };
});
const displayedChannels = computed(() => {
  const query = search.value.trim().toLocaleLowerCase();
  return channels.value.filter((channel) => {
    if (!showArchived.value && channel.archived) return false;
    if (!query) return true;
    return [
      channel.display_name,
      channel.target,
      channel.platform,
      channel.bot,
    ].some((value) => value?.toLocaleLowerCase().includes(query));
  });
});
function channelIcon(channel: Channel) {
  return channel.kind === "group" ? "forum" : "chat";
}
function rememberChannels(values: readonly Channel[]) {
  if (!values.length) return;
  const known = new Map(
    knownChannels.value.map((channel) => [channel.id, channel]),
  );
  for (const channel of values) {
    known.delete(channel.id);
    known.set(channel.id, channel);
  }
  knownChannels.value = Array.from(known.values()).slice(-300);
}
function optionsFor(
  field: "platform" | "bot" | "target" | "parent",
  values: readonly Channel[],
) {
  const distinct = new Set(
    values.map((channel) => channel[field]).filter(Boolean),
  );
  return Array.from(distinct)
    .sort()
    .map((value) => ({ value, label: value }));
}
const platformOptions = computed(() =>
  optionsFor("platform", knownChannels.value),
);
const platformChannels = computed(() =>
  platform.value
    ? knownChannels.value.filter(
        (channel) => channel.platform === platform.value,
      )
    : knownChannels.value,
);
const botOptions = computed(() => optionsFor("bot", platformChannels.value));
const sceneChannels = computed(() =>
  platformChannels.value.filter(
    (channel) =>
      (!bot.value || channel.bot === bot.value) &&
      (kind.value === "any" || channel.kind === kind.value),
  ),
);
const targetOptions = computed(() => optionsFor("target", sceneChannels.value));
const parentOptions = computed(() => optionsFor("parent", sceneChannels.value));
async function read(next = false) {
  if (busy.value) return;
  directoryController.abort();
  directoryController = new AbortController();
  const current = ++directoryGeneration;
  busy.value = true;
  error.value = "";
  const filters: ChannelDirectoryQuery = next
    ? applied.value
    : {
        ...(platform.value ? { platform: platform.value } : {}),
        ...(bot.value ? { bot: bot.value } : {}),
        ...(kind.value !== "any" ? { kind: kind.value } : {}),
        ...(target.value ? { target: target.value } : {}),
        ...(noParent.value
          ? { parent: "" }
          : parent.value
            ? { parent: parent.value }
            : {}),
      };
  const lastId = next ? channels.value.at(-1)?.id : undefined;
  try {
    const values = await channelsApi.readDirectory(
      {
        ...filters,
        limit: 50,
        ...(lastId === undefined ? {} : { after: lastId }),
      },
      directoryController.signal,
    );
    if (!alive || current !== directoryGeneration) return;
    if (values.some((value) => !Number.isSafeInteger(value.id)))
      throw new Error("会话游标超出界面可准确表示的范围");
    rememberChannels(values);
    channels.value = next ? [...channels.value, ...values] : values;
    more.value = values.length === 50;
    applied.value = filters;
    if (id.value !== undefined) {
      const currentChannel = channels.value.find(
        (channel) => channel.id === id.value,
      );
      if (currentChannel) selectedChannel.value = currentChannel;
    }
  } catch (failure) {
    if (alive && current === directoryGeneration)
      error.value = failure instanceof Error ? failure.message : "会话无法读取";
  } finally {
    if (alive && current === directoryGeneration) busy.value = false;
  }
}
async function select() {
  selectionController.abort();
  selectionController = new AbortController();
  const current = ++selectionGeneration;
  selectedError.value = "";
  selectedBusy.value = false;
  if (!hasSelection.value) {
    selectedChannel.value = undefined;
    return;
  }
  const channelId = id.value;
  selectedChannel.value = channels.value.find(
    (channel) => channel.id === channelId,
  );
  if (channelId === undefined) {
    selectedError.value = "会话标识无效或超出界面可准确表示的范围。";
    return;
  }
  selectedBusy.value = selectedChannel.value === undefined;
  try {
    const value = await channelsApi.read(channelId, selectionController.signal);
    if (alive && current === selectionGeneration) {
      selectedChannel.value = value;
      rememberChannels([value]);
    }
  } catch (failure) {
    if (alive && current === selectionGeneration)
      selectedError.value =
        failure instanceof Error ? failure.message : "会话无法读取";
  } finally {
    if (alive && current === selectionGeneration) selectedBusy.value = false;
  }
}
function updateConversation(value: Conversation) {
  const channel = selectedChannel.value;
  if (!channel) return;
  selectedChannel.value = {
    ...channel,
    display_name: value.name,
    archived: value.archived,
  };
  const index = channels.value.findIndex((item) => item.id === channel.id);
  if (index >= 0)
    channels.value[index] = {
      ...channels.value[index],
      display_name: value.name,
      archived: value.archived,
    };
}
const createOpen = ref(false),
  createName = ref(""),
  createKind = ref<Conversation["kind"]>("private"),
  createBusy = ref(false),
  createError = ref(""),
  createUnknown = ref(false);
let createInput: NewConversation | undefined;
function openCreate() {
  if (!createUnknown.value) {
    createName.value = "";
    createKind.value = "private";
    createError.value = "";
    createInput = undefined;
  }
  createOpen.value = true;
}
async function create() {
  if (createBusy.value || createUnknown.value) return;
  createInput = {
    id: crypto.randomUUID().replaceAll("-", ""),
    name: createName.value,
    kind: createKind.value,
  };
  createBusy.value = true;
  createError.value = "";
  try {
    const value = await conversationsApi.create(createInput);
    if (!alive) return;
    createOpen.value = false;
    createInput = undefined;
    await read();
    await router.push(`/messages/${value.channel_id}`).catch(() => undefined);
  } catch (failure) {
    if (alive) {
      createUnknown.value =
        !(failure instanceof HttpError) ||
        failure.status === 0 ||
        failure.status >= 500;
      createError.value = createUnknown.value
        ? "创建结果未确认，请读取原对话核对，不会自动重发。"
        : failure instanceof Error
          ? failure.message
          : "创建未完成";
    }
  } finally {
    if (alive) createBusy.value = false;
  }
}
async function checkCreation() {
  if (!createInput || createBusy.value) return;
  createBusy.value = true;
  createError.value = "";
  try {
    const value = await conversationsApi.read(createInput.id);
    if (!alive) return;
    if (value.name !== createInput.name || value.kind !== createInput.kind) {
      createError.value = "该标识存在不同的对话定义，请先查看原对话核对。";
      return;
    }
    createUnknown.value = false;
    createInput = undefined;
    createOpen.value = false;
    await read();
    await router.push(`/messages/${value.channel_id}`).catch(() => undefined);
  } catch (failure) {
    if (alive)
      createError.value =
        failure instanceof Error
          ? `${failure.message}。原创建结果仍未确认。`
          : "创建结果无法核对";
  } finally {
    if (alive) createBusy.value = false;
  }
}
watch(() => route.params.channel, select, { immediate: true });
onMounted(() => read());
onScopeDispose(() => {
  alive = false;
  directoryGeneration++;
  selectionGeneration++;
  directoryController.abort();
  selectionController.abort();
});
</script>
<template>
  <div class="webchat-workspace">
    <PendingInput class="chat-recovery" />
    <div
      class="conversation-workspace"
      :class="{ 'has-selection': hasSelection }"
    >
      <aside class="conversation-directory" aria-label="会话目录">
        <div class="section-toolbar">
          <Heading :level="2" variant="title" size="medium">会话</Heading>
          <Button variant="filled-tonal" @click="openCreate">新建</Button>
        </div>
        <label class="directory-search">
          <Icon name="search" aria-hidden="true" />
          <input
            v-model="search"
            type="search"
            name="conversation-search"
            aria-label="搜索会话"
            placeholder="搜索会话"
            autocomplete="off"
            spellcheck="false"
            maxlength="128"
          />
        </label>
        <div class="section-toolbar">
          <Checkbox v-model="showArchived" label="查看归档" />
          <div class="filter-row">
            <Button
              variant="text"
              :class="{ 'is-active': filtered }"
              @click="filtersOpen = true"
              >筛选</Button
            >
            <Button variant="text" :disabled="busy" @click="read()"
              >刷新</Button
            >
          </div>
        </div>
        <InlineMessage v-if="error" tone="error" announcement="polite">{{
          error
        }}</InlineMessage>
        <LoadingIndicator
          v-if="busy && !channels.length"
          aria-label="读取会话"
        />
        <List v-if="displayedChannels.length" aria-label="会话目录">
          <RouterLink
            v-for="channel in displayedChannels"
            :key="channel.id"
            :to="`/messages/${channel.id}`"
            custom
            v-slot="{ href, navigate }"
          >
            <ListAction
              :href="href"
              leading-type="avatar"
              lines="two"
              :title="channel.display_name || channel.target"
              :aria-current="id === channel.id ? 'page' : undefined"
              @click="navigate"
            >
              <template #leading>
                <EntityAvatar
                  class="conversation-avatar"
                  :src="channel.avatar_url"
                  :icon="channelIcon(channel)"
                />
              </template>
              {{ channelLabel(channel) }}
              <template #supporting-text>
                <dl class="list-row-metadata">
                  <div>
                    <dt class="visually-hidden">平台</dt>
                    <dd>
                      <bdi>{{ channel.platform }}</bdi>
                    </dd>
                  </div>
                  <div>
                    <dt class="visually-hidden">场景类型</dt>
                    <dd>{{ kinds[channel.kind] }}</dd>
                  </div>
                  <div v-if="channel.archived">
                    <dt class="visually-hidden">状态</dt>
                    <dd>已归档</dd>
                  </div>
                </dl>
              </template>
            </ListAction>
          </RouterLink>
        </List>
        <EmptyState
          v-else-if="!busy && !error"
          :title="search || filtered ? '无匹配会话' : '暂无会话'"
          :heading-level="2"
          align="start"
        />
        <Button v-if="more" variant="text" :disabled="busy" @click="read(true)"
          >更多会话</Button
        >
      </aside>
      <section class="conversation-detail chat-detail" aria-label="当前会话">
        <InlineMessage v-if="selectedError" tone="error" announcement="polite">
          {{ selectedError }}
          <template #actions>
            <Button variant="text" @click="select">重试</Button>
          </template>
        </InlineMessage>
        <LoadingIndicator v-if="selectedBusy" aria-label="读取会话详情" />
        <WebChatConversation
          v-if="selectedConversation"
          :key="selectedConversation.id"
          :conversation="selectedConversation"
          @changed="updateConversation"
        />
        <NativeConversation
          v-else-if="selectedChannel"
          :key="selectedChannel.id"
          :channel="selectedChannel"
        />
        <div v-else-if="!hasSelection" class="selection-empty">
          <Heading :level="2" variant="headline" size="small"
            >选择或新建会话</Heading
          >
        </div>
      </section>
    </div>
  </div>
  <Dialog
    v-model:open="filtersOpen"
    class="conversation-filter-dialog"
    title="筛选会话"
    :dismiss-on-escape="!busy"
    :dismiss-on-click-outside="!busy"
  >
    <form
      id="conversation-filters"
      aria-label="会话筛选"
      class="content-flow dialog-fields"
      @submit.prevent="applyFilters"
    >
      <AutocompleteField
        v-model="platform"
        label="平台"
        name="message-platform"
        :options="platformOptions"
        :maxlength="64"
        :disabled="busy"
      />
      <AutocompleteField
        v-model="bot"
        label="机器人 ID"
        name="message-bot"
        :options="botOptions"
        :maxlength="256"
        :disabled="busy"
      />
      <FormField float-label="always" label="场景类型" width="100%">
        <Select v-model="kind" :disabled="busy">
          <Option value="any" label="不限" />
          <Option
            v-for="(label, value) in kinds"
            :key="value"
            :value="value"
            :label="label"
          />
        </Select>
      </FormField>
      <AutocompleteField
        v-model="target"
        label="目标 ID"
        name="message-target"
        :options="targetOptions"
        :maxlength="512"
        :disabled="busy"
      />
      <AutocompleteField
        v-model="parent"
        label="父场景 ID"
        name="message-parent"
        :options="parentOptions"
        :maxlength="512"
        :disabled="busy || noParent"
      />
      <Checkbox v-model="noParent" label="仅无父场景" :disabled="busy" />
    </form>
    <template #actions>
      <Button variant="text" :disabled="busy" @click="filtersOpen = false"
        >取消</Button
      >
      <Button type="submit" form="conversation-filters" :disabled="busy"
        >应用</Button
      >
    </template>
  </Dialog>
  <Dialog
    v-model:open="createOpen"
    title="新建 WebChat 会话"
    :dismiss-on-escape="!createBusy"
    :dismiss-on-click-outside="!createBusy"
  >
    <form
      id="new-webchat-conversation"
      class="content-flow dialog-fields"
      @submit.prevent="create"
    >
      <FormField float-label="always" label="名称" width="100%">
        <input
          v-model="createName"
          name="conversation-name"
          autocomplete="off"
          required
          maxlength="128"
          :disabled="createBusy || createUnknown"
        />
      </FormField>
      <RadioGroup
        v-model="createKind"
        label="模式"
        description="创建后模式固定，不增加额外的模拟身份。"
        :disabled="createBusy || createUnknown"
      >
        <RadioButton value="private">私聊</RadioButton>
        <RadioButton value="group">群聊</RadioButton>
      </RadioGroup>
      <InlineMessage v-if="createError" tone="error" announcement="polite">{{
        createError
      }}</InlineMessage>
      <p
        v-if="createUnknown && createInput"
        class="type-label-medium preserved-text"
      >
        原对话标识：{{ createInput.id }}
      </p>
      <template v-if="createUnknown">
        <p class="type-body-medium">
          放弃核对不会删除可能已创建的对话；重新创建会使用新的标识。
        </p>
        <div>
          <Button
            variant="text"
            :disabled="createBusy"
            @click="
              createUnknown = false;
              createInput = undefined;
              createOpen = false;
            "
            >放弃创建</Button
          >
        </div>
      </template>
    </form>
    <template #actions>
      <Button variant="text" :disabled="createBusy" @click="createOpen = false"
        >关闭</Button
      >
      <Button
        v-if="createUnknown"
        variant="text"
        :disabled="createBusy"
        @click="checkCreation"
        >核对创建</Button
      >
      <Button
        v-else
        variant="text"
        type="submit"
        form="new-webchat-conversation"
        :disabled="createBusy"
        >创建</Button
      >
    </template>
  </Dialog>
</template>
