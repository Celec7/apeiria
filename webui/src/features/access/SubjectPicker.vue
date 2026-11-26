<script setup lang="ts">
import { computed, onScopeDispose, ref, watch } from "vue";
import { useApplication } from "@/shared/application";
import { createAccessApi } from "@/features/access/api";
import { Dialog } from "@/components/yam3x/dialog";
import { FormField } from "@/components/yam3x/form-field";
import { RadioGroup, RadioButton } from "@/components/yam3x/radio-group";
import { SelectionList, ListOption } from "@/components/yam3x/list";
import { Button } from "@/components/yam3x/button";
import { InlineMessage } from "@/components/yam3x/inline-message";
import { subjectScope, describeScope, type Scope, type Subject } from "./types";
const props = defineProps<{ scope?: Scope; disabled?: boolean }>();
const emit = defineEmits<{ select: [scope: Scope] }>();
const app = useApplication();
const accessApi = createAccessApi(app);
const open = ref(false),
  busy = ref(false),
  searched = ref(false);
const kind = ref<"user" | "channel">("user"),
  query = ref(""),
  platform = ref(""),
  bot = ref("");
const items = ref<Subject[]>([]),
  selected = ref<string | null>(null),
  more = ref(false),
  error = ref("");
let controller = new AbortController(),
  generation = 0,
  alive = true;
const identity = (subject: Subject) =>
  JSON.stringify([
    subject.type,
    subject.platform,
    subject.bot,
    subject.kind,
    subject.parent,
    subject.id,
  ]);
const current = computed(() =>
  items.value.find((item) => identity(item) === selected.value),
);
function cancel() {
  generation++;
  controller.abort();
  controller = new AbortController();
  busy.value = false;
}
function review() {
  cancel();
  platform.value = props.scope?.platform || "";
  bot.value = props.scope?.bot || "";
  query.value = "";
  selected.value = null;
  items.value = [];
  searched.value = false;
  error.value = "";
  more.value = false;
  open.value = true;
}
watch(
  [kind, query, platform, bot],
  () => {
    cancel();
    items.value = [];
    selected.value = null;
    searched.value = false;
    more.value = false;
    error.value = "";
  },
  { flush: "sync" },
);
watch(open, (value) => {
  if (!value) cancel();
});
async function search() {
  cancel();
  const current = generation;
  busy.value = true;
  error.value = "";
  searched.value = true;
  try {
    const result = await accessApi.readSubjects(
      {
        kind: kind.value,
        query: query.value,
        ...(platform.value ? { platform: platform.value } : {}),
        ...(bot.value ? { bot: bot.value } : {}),
      },
      controller.signal,
    );
    if (alive && current === generation && open.value) {
      items.value = result.items;
      more.value = result.more;
      selected.value = null;
    }
  } catch (failure) {
    if (alive && current === generation && !controller.signal.aborted)
      error.value =
        failure instanceof Error ? failure.message : "本地记录无法读取";
  } finally {
    if (alive && current === generation) busy.value = false;
  }
}
function choose() {
  if (current.value) {
    emit("select", subjectScope(current.value));
    open.value = false;
  }
}
onScopeDispose(() => {
  alive = false;
  cancel();
});
</script>
<template>
  <Button variant="text" :disabled="disabled" @click="review">选择对象</Button>
  <Dialog
    v-model:open="open"
    title="选择本地已知对象"
    description="选择会替换当前这一组作用域条件，不保存策略；记录不代表对象目前仍可达。"
  >
    <div class="content-flow dialog-fields">
      <form class="content-flow-small" @submit.prevent="search">
        <RadioGroup v-model="kind" label="对象类型"
          ><RadioButton value="user">用户</RadioButton
          ><RadioButton value="channel">会话</RadioButton></RadioGroup
        ><FormField float-label="always" label="名称或 ID" width="100%"
          ><input
            v-model="query"
            type="search"
            name="subject-query"
            autocomplete="off"
            autocapitalize="none"
            spellcheck="false"
            maxlength="256"
        /></FormField>
        <div class="scope-fields">
          <FormField float-label="always" label="限定平台" width="100%"
            ><input
              v-model="platform"
              name="subject-platform"
              autocomplete="off"
              autocapitalize="none"
              spellcheck="false"
              maxlength="64" /></FormField
          ><FormField float-label="always" label="限定 Bot" width="100%"
            ><input
              v-model="bot"
              name="subject-bot"
              autocomplete="off"
              autocapitalize="none"
              spellcheck="false"
              maxlength="256"
          /></FormField>
        </div>
        <div>
          <Button type="submit" variant="outlined" :disabled="busy">{{
            busy ? "正在搜索…" : "搜索记录"
          }}</Button>
        </div>
      </form>
      <InlineMessage v-if="error" tone="error" announcement="polite">{{
        error
      }}</InlineMessage>
      <p v-if="!searched" class="type-body-medium">
        使用当前筛选搜索本地历史，不会查询平台资料。
      </p>
      <p v-else-if="!busy && !items.length && !error" class="type-body-medium">
        没有匹配记录，可以返回手动填写。
      </p>
      <InlineMessage v-if="more" tone="info"
        >还有更多结果，请缩小搜索范围。</InlineMessage
      >
      <SelectionList v-if="items.length" v-model="selected" label="本地已知对象"
        ><ListOption
          v-for="item in items"
          :key="identity(item)"
          :value="identity(item)"
          >{{ item.name || item.id
          }}<template #supporting-text
            >{{ item.platform }} · Bot {{ item.bot }} · ID
            {{ item.id }}</template
          ></ListOption
        ></SelectionList
      >
      <p v-if="current" class="preserved-text type-body-medium">
        将使用：{{ describeScope(subjectScope(current)) }}
      </p>
    </div>
    <template #actions
      ><Button variant="text" @click="open = false">取消</Button
      ><Button variant="text" :disabled="!current || busy" @click="choose"
        >使用范围</Button
      ></template
    >
  </Dialog>
</template>
