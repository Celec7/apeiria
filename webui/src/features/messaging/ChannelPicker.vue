<script setup lang="ts">
import { computed, onScopeDispose, ref, watch } from "vue";
import { useApplication } from "@/shared/application";
import { createMessagingChannelsApi } from "./channels-api";
import type { ChannelDirectoryQuery } from "./channels-api";
import { Dialog } from "@/components/yam3x/dialog";
import { Button } from "@/components/yam3x/button";
import { Chip } from "@/components/yam3x/chips";
import { FormField } from "@/components/yam3x/form-field";
import { SelectionList, ListOption } from "@/components/yam3x/list";
import { InlineMessage } from "@/components/yam3x/inline-message";
import { address, kinds, type Channel } from "./types";
defineProps<{ disabled?: boolean }>();
const emit = defineEmits<{ select: [channel: Channel] }>();
const app = useApplication(),
  channelsApi = createMessagingChannelsApi(app),
  open = ref(false),
  busy = ref(false),
  more = ref(false),
  error = ref("");
const platform = ref(""),
  bot = ref(""),
  target = ref(""),
  items = ref<Channel[]>([]),
  selected = ref<string | string[] | null>(null);
const chosen = computed(() =>
  items.value.find((channel) => String(channel.id) === selected.value),
);
let controller = new AbortController(),
  generation = 0,
  applied: ChannelDirectoryQuery = {};
async function read(next = false) {
  if (busy.value) return;
  controller.abort();
  controller = new AbortController();
  const own = ++generation;
  busy.value = true;
  error.value = "";
  const filters: ChannelDirectoryQuery = next
    ? applied
    : {
        ...(platform.value ? { platform: platform.value } : {}),
        ...(bot.value ? { bot: bot.value } : {}),
        ...(target.value ? { target: target.value } : {}),
      };
  const lastId = next ? items.value.at(-1)?.id : undefined;
  try {
    const values = await channelsApi.readDirectory(
      {
        ...filters,
        limit: 50,
        ...(lastId === undefined ? {} : { after: lastId }),
      },
      controller.signal,
    );
    if (own !== generation || !open.value) return;
    if (values.some((value) => !Number.isSafeInteger(value.id)))
      throw new Error("会话标识超出界面可准确表示的范围");
    items.value = next ? [...items.value, ...values] : values;
    more.value = values.length === 50;
    applied = filters;
    if (!next) selected.value = null;
  } catch (failure) {
    if (own === generation && !controller.signal.aborted)
      error.value = failure instanceof Error ? failure.message : "会话无法读取";
  } finally {
    if (own === generation) busy.value = false;
  }
}
function stop() {
  generation++;
  controller.abort();
  busy.value = false;
}
watch(
  [platform, bot, target],
  () => {
    stop();
    items.value = [];
    selected.value = null;
    more.value = false;
  },
  { flush: "sync" },
);
watch(open, (value) => {
  if (value) void read();
  else {
    stop();
    items.value = [];
    selected.value = null;
  }
});
function choose() {
  if (chosen.value) {
    emit("select", chosen.value);
    open.value = false;
  }
}
onScopeDispose(stop);
</script>
<template>
  <Button variant="outlined" :disabled="disabled" @click="open = true"
    >选择会话</Button
  >
  <Dialog v-model:open="open" title="选择会话"
    ><div class="content-flow">
      <form class="content-flow" @submit.prevent="read()">
        <div class="scope-fields">
          <FormField float-label="always" label="平台（精确）" width="100%"
            ><input
              v-model="platform"
              name="channel-platform"
              autocomplete="off"
              autocapitalize="none"
              spellcheck="false"
              maxlength="64"
          /></FormField>
          <FormField float-label="always" label="Bot ID（精确）" width="100%"
            ><input
              v-model="bot"
              name="channel-bot"
              autocomplete="off"
              autocapitalize="none"
              spellcheck="false"
              maxlength="256"
          /></FormField>
        </div>
        <FormField float-label="always" label="目标 ID（精确）" width="100%"
          ><input
            v-model="target"
            name="channel-target"
            autocomplete="off"
            autocapitalize="none"
            spellcheck="false"
            maxlength="512"
        /></FormField>
        <div>
          <Button variant="text" type="submit" :disabled="busy"
            >筛选会话</Button
          >
        </div>
      </form>
      <InlineMessage v-if="error" tone="error" announcement="polite">{{
        error
      }}</InlineMessage>
      <p v-if="busy" class="type-body-medium" role="status">正在读取会话…</p>
      <p v-if="!busy && !items.length && !error" class="type-body-medium">
        没有符合条件的会话。
      </p>
      <SelectionList v-if="items.length" v-model="selected" label="消息会话"
        ><ListOption
          v-for="channel in items"
          :key="channel.id"
          :value="String(channel.id)"
          >{{ channel.target }}
          <template #supporting-text>
            <span class="filter-row">
              <Chip>{{ kinds[channel.kind] }}</Chip>
              <span class="preserved-text">{{ address(channel) }}</span>
            </span>
          </template>
        </ListOption></SelectionList
      >
      <div v-if="more">
        <Button variant="text" :disabled="busy" @click="read(true)"
          >更多会话</Button
        >
      </div>
      <p v-if="chosen" class="type-body-medium preserved-text">
        {{ address(chosen) }}
      </p>
    </div>
    <template #actions
      ><Button variant="text" @click="open = false">取消</Button
      ><Button variant="text" :disabled="!chosen || busy" @click="choose"
        >使用会话</Button
      ></template
    ></Dialog
  >
</template>
