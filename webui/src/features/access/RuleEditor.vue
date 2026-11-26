<script setup lang="ts">
import { computed, onScopeDispose, ref, watch } from "vue";
import { useApplication } from "@/shared/application";
import { createAccessApi } from "@/features/access/api";
import { useEditor } from "@/shared/drafts";
import { focusFirstInvalid } from "@/shared/lib/focus";
import { useRevisionDraft } from "@/shared/revision";
import { Heading } from "@/components/yam3x/heading";
import { Button } from "@/components/yam3x/button";
import { FormField } from "@/components/yam3x/form-field";
import { Select } from "@/components/yam3x/select";
import { Option } from "@/components/yam3x/option";
import { List, ExpandableListItem } from "@/components/yam3x/list";
import { Icon } from "@/components/yam3x/icon";
import { InlineMessage } from "@/components/yam3x/inline-message";
import ScopeFields from "./ScopeFields.vue";
import SubjectPicker from "./SubjectPicker.vue";
import {
  copyRules,
  describeScope,
  emptyScope,
  equalRules,
  scopeError,
  selectRules,
  type Decision,
  type Policy,
  type Rule,
  type Scope,
} from "./types";
const props = defineProps<{
  plugin: string | null;
  initial: Policy;
  displayName?: string;
}>();
const emit = defineEmits<{ committed: [value: Policy] }>();
const app = useApplication();
const accessApi = createAccessApi(app);
const snapshot = ref(props.initial);
const rules = ref(copyRules(selectRules(props.initial, props.plugin)));
const selected = ref("");
const busy = ref(false),
  error = ref(""),
  notice = ref("");
const revision = useRevisionDraft<Policy>();
const { blocked, observed } = revision;
const title = computed(() =>
  props.plugin === null ? "全部插件规则" : props.displayName || props.plugin,
);
const dirty = computed(
  () => !equalRules(rules.value, selectRules(snapshot.value, props.plugin)),
);
const paused = computed(
  () => props.plugin !== null && snapshot.value.paused.includes(props.plugin),
);
const lifetime = new AbortController();
let intent: "pause" | "rules" | undefined;
const context = ref<Scope>(emptyScope());
const previewPlugin = ref(props.plugin || "");
const previewOpen = ref(false);
const decision = ref<Decision>();
const previewBusy = ref(false),
  previewError = ref("");
let previewController = new AbortController(),
  previewGeneration = 0;
const reasons: Record<Decision["reason"], string> = {
  paused: "插件已暂停",
  allow: "命中允许规则",
  deny: "命中拒绝规则",
  default: "未命中限制，默认通过",
  unresolved: "身份信息不足，潜在拒绝规则无法排除",
};
function clearPreview() {
  previewGeneration++;
  previewController.abort();
  previewController = new AbortController();
  decision.value = undefined;
  previewBusy.value = false;
  previewError.value = "";
}
watch(previewOpen, (open) => {
  if (!open) clearPreview();
});
watch([context, previewPlugin, () => snapshot.value.revision], clearPreview, {
  deep: true,
  flush: "sync",
});
function updateSnapshot(value: Policy) {
  snapshot.value = value;
  emit("committed", value);
}
function adopt(value: Policy) {
  updateSnapshot(value);
  rules.value = copyRules(selectRules(value, props.plugin));
  revision.reset();
  intent = undefined;
  selected.value = "";
}
function discard() {
  rules.value = copyRules(selectRules(snapshot.value, props.plugin));
  error.value = "";
  selected.value = "";
}
function add() {
  const rule: Rule = {
    id: crypto.randomUUID(),
    plugin: props.plugin,
    action: "deny",
    scope: emptyScope(),
  };
  rules.value = [...rules.value, rule];
  selected.value = rule.id;
  notice.value = "";
}
function update(id: string, change: Partial<Pick<Rule, "action" | "scope">>) {
  rules.value = rules.value.map((rule) =>
    rule.id === id ? { ...rule, ...change } : rule,
  );
  notice.value = "";
}
function remove(id: string) {
  rules.value = rules.value.filter((rule) => rule.id !== id);
  if (selected.value === id) selected.value = "";
}
async function write(
  paused: string[],
  values: Rule[],
  kind: "pause" | "rules",
): Promise<boolean> {
  if (busy.value || blocked.value) return false;
  busy.value = true;
  error.value = "";
  notice.value = "";
  intent = kind;
  try {
    const value = await accessApi.savePolicy(
      {
        paused,
        rules: values,
        expected_revision: snapshot.value.revision,
      },
      lifetime.signal,
    );
    if (lifetime.signal.aborted) return false;
    updateSnapshot(value);
    intent = undefined;
    if (kind === "rules")
      rules.value = copyRules(selectRules(value, props.plugin));
    notice.value =
      kind === "rules"
        ? "规则已保存，立即用于后续事件判定。"
        : dirty.value
          ? "暂停状态已保存，规则草稿未提交。"
          : "暂停状态已保存。";
    return true;
  } catch (failure) {
    if (!lifetime.signal.aborted) {
      const conflicting = revision.conflict(failure);
      const unconfirmed = revision.unconfirmed(failure);
      error.value =
        conflicting || unconfirmed
          ? `${failure instanceof Error ? failure.message : "结果未确认"}。请先读取策略核对，不会自动重发。`
          : failure instanceof Error
            ? failure.message
            : "策略未保存";
    }
    return false;
  } finally {
    if (!lifetime.signal.aborted) busy.value = false;
  }
}
async function save(): Promise<boolean> {
  if (!dirty.value) return !blocked.value;
  if (rules.value.some((rule) => scopeError(rule.scope))) {
    error.value = "有缺少平台命名空间的规则，请先修正。";
    void focusFirstInvalid();
    return false;
  }
  return write(
    snapshot.value.paused,
    [
      ...snapshot.value.rules.filter((rule) => rule.plugin !== props.plugin),
      ...copyRules(rules.value),
    ],
    "rules",
  );
}
async function pause() {
  if (props.plugin === null) return;
  const values = paused.value
    ? snapshot.value.paused.filter((name) => name !== props.plugin)
    : [...snapshot.value.paused, props.plugin];
  await write(values, snapshot.value.rules, "pause");
}
async function read(discardDraft = false) {
  if (busy.value) return;
  busy.value = true;
  error.value = "";
  try {
    const value = await accessApi.readPolicy(lifetime.signal);
    if (lifetime.signal.aborted) return;
    if (discardDraft) {
      adopt(value);
      notice.value = "已采用当前保存策略，未重新提交任何操作。";
    } else if (
      intent === "rules" &&
      equalRules(selectRules(value, props.plugin), rules.value)
    ) {
      adopt(value);
      notice.value = "已核对：当前保存规则与草稿一致。";
    } else if (
      intent === "pause" &&
      equalRules(
        selectRules(value, props.plugin),
        selectRules(snapshot.value, props.plugin),
      )
    ) {
      updateSnapshot(value);
      revision.reset();
      intent = undefined;
      notice.value = "已读取实际暂停状态，当前规则草稿仍保留。";
    } else revision.observe(value);
  } catch (failure) {
    if (!lifetime.signal.aborted)
      error.value = failure instanceof Error ? failure.message : "策略无法读取";
  } finally {
    if (!lifetime.signal.aborted) busy.value = false;
  }
}
function adoptObserved() {
  revision.adoptObserved((value) => {
    adopt(value);
    error.value = "";
    notice.value = "已采用当前保存策略。";
  });
}
function rebase() {
  revision.rebase((value) => {
    updateSnapshot(value);
    intent = undefined;
    error.value = "";
    notice.value = "草稿已保留；以读取到的版本为基准，请检查后手动保存。";
  });
}
async function preview() {
  if (
    !context.value.platform ||
    !context.value.bot ||
    !previewPlugin.value ||
    scopeError(context.value)
  ) {
    previewError.value = "请填写判定插件、平台和原生 Bot ID，并检查身份条件。";
    return;
  }
  clearPreview();
  const current = previewGeneration;
  previewBusy.value = true;
  const revision = snapshot.value.revision;
  try {
    const result = await accessApi.preview(
      previewPlugin.value,
      context.value,
      previewController.signal,
    );
    if (
      !lifetime.signal.aborted &&
      current === previewGeneration &&
      snapshot.value.revision === revision
    ) {
      if (result.revision === revision) decision.value = result;
      else previewError.value = "保存策略的版本已变更，请重新读取后再判定。";
    }
  } catch (failure) {
    if (
      !lifetime.signal.aborted &&
      current === previewGeneration &&
      !previewController.signal.aborted
    )
      previewError.value =
        failure instanceof Error ? failure.message : "判定无法读取";
  } finally {
    if (!lifetime.signal.aborted && current === previewGeneration)
      previewBusy.value = false;
  }
}
useEditor({
  get title() {
    return title.value;
  },
  dirty: () => dirty.value,
  save,
  discard,
});
onScopeDispose(() => {
  lifetime.abort();
  previewController.abort();
});
</script>
<template>
  <section class="content-flow" :aria-label="title">
    <div class="content-flow-small module-heading">
      <Heading :level="2" variant="headline" size="small">{{ title }}</Heading>
      <p
        v-if="plugin && displayName"
        class="type-body-medium color-on-surface-variant"
      >
        {{ plugin }}
      </p>
      <p class="type-body-medium">
        暂停优先于所有规则。未暂停时，允许优先于拒绝，未命中默认通过；不会提升
        NoneBot 原生权限。
      </p>
    </div>
    <InlineMessage
      v-if="error"
      tone="error"
      announcement="polite"
      data-error-summary
      tabindex="-1"
      >{{ error }}</InlineMessage
    >
    <InlineMessage v-if="notice" tone="info" announcement="polite">{{
      notice
    }}</InlineMessage>
    <div class="section-toolbar">
      <span class="type-label-large">保存版本 {{ snapshot.revision }}</span
      ><Button variant="text" :disabled="busy" @click="read(true)">{{
        dirty ? "放弃重读" : "重读策略"
      }}</Button>
    </div>
    <section
      v-if="plugin !== null"
      class="section-toolbar"
      aria-label="暂停响应"
    >
      <div class="content-flow-small">
        <Heading :level="3" variant="title" size="medium">{{
          paused ? "响应已暂停" : "响应未暂停"
        }}</Heading>
      </div>
      <Button variant="outlined" :disabled="busy || blocked" @click="pause">{{
        paused ? "恢复响应" : "暂停响应"
      }}</Button>
    </section>
    <InlineMessage v-if="plugin === null" tone="info"
      >以下规则适用于全部插件。各插件的规则也参与同一次判定。</InlineMessage
    >
    <InlineMessage v-if="blocked" tone="warning" announcement="polite"
      ><div class="content-flow-small">
        <p>写操作已暂停，规则草稿仍保留。</p>
        <div>
          <Button variant="text" :disabled="busy" @click="read()"
            >读取策略</Button
          >
        </div>
      </div></InlineMessage
    >
    <section
      v-if="observed"
      class="content-flow-small"
      aria-label="当前保存策略"
    >
      <Heading :level="3" variant="title" size="medium"
        >读取到的版本 {{ observed.revision }}</Heading
      >
      <p class="type-body-medium">
        {{
          plugin !== null
            ? observed.paused.includes(plugin)
              ? "此插件响应已暂停。"
              : "此插件响应未暂停。"
            : "全部插件规则"
        }}
      </p>
      <pre class="source-preview type-body-medium">{{
        JSON.stringify(selectRules(observed, plugin), null, 2)
      }}</pre>
      <div class="filter-row">
        <Button variant="outlined" :disabled="busy" @click="adoptObserved"
          >采用文件</Button
        ><Button variant="text" :disabled="busy" @click="rebase"
          >保留草稿</Button
        >
      </div>
    </section>
    <section class="content-flow-small" aria-label="作用域规则">
      <div class="section-toolbar">
        <Heading :level="3" variant="title" size="large">作用域规则</Heading
        ><Button variant="outlined" :disabled="busy" @click="add"
          >添加规则</Button
        >
      </div>
      <p v-if="!rules.length" class="type-body-medium color-on-surface-variant">
        {{
          plugin === null
            ? "未配置全插件规则。"
            : "此插件没有单独的规则；仍受全插件规则约束。"
        }}
      </p>
      <List variant="segmented"
        ><ExpandableListItem
          v-for="rule in rules"
          :key="rule.id"
          :open="selected === rule.id"
          :disabled="busy"
          leading-type="icon"
          @update:open="
            selected = $event ? rule.id : selected === rule.id ? '' : selected
          "
          ><template #leading
            ><Icon
              :name="
                rule.action === 'allow' ? 'check_circle' : 'block'
              " /></template
          >{{ rule.action === "allow" ? "允许" : "拒绝"
          }}<template #supporting-text>{{ describeScope(rule.scope) }}</template
          ><template #items
            ><div
              v-if="selected === rule.id"
              role="listitem"
              class="rule-fields content-flow"
            >
              <FormField float-label="always" label="匹配时" width="100%"
                ><Select
                  :model-value="rule.action"
                  :disabled="busy"
                  @update:model-value="
                    update(rule.id, { action: $event as Rule['action'] })
                  "
                  ><Option value="allow" label="允许" /><Option
                    value="deny"
                    label="拒绝" /></Select></FormField
              ><SubjectPicker
                :scope="rule.scope"
                :disabled="busy"
                @select="update(rule.id, { scope: $event })"
              /><ScopeFields
                :model-value="rule.scope"
                :disabled="busy"
                @update:model-value="update(rule.id, { scope: $event })"
              />
              <div class="section-toolbar">
                <span class="type-label-medium preserved-text"
                  >规则 ID：{{ rule.id }}</span
                ><Button
                  variant="text"
                  :disabled="busy"
                  @click="remove(rule.id)"
                  >移除规则</Button
                >
              </div>
            </div></template
          ></ExpandableListItem
        ></List
      >
    </section>
    <div class="editor-actions">
      <span class="type-label-large" role="status">{{
        dirty ? "规则有未保存的修改" : "规则与读取版本一致"
      }}</span>
      <div class="filter-row">
        <Button variant="text" :disabled="busy || !dirty" @click="discard"
          >放弃修改</Button
        ><Button :disabled="busy || blocked || !dirty" @click="save">{{
          busy ? "正在处理…" : "保存规则"
        }}</Button>
      </div>
    </div>
    <List>
      <ExpandableListItem v-model:open="previewOpen" leading-type="icon">
        <template #leading><Icon name="policy" /></template>
        核对已保存策略
        <template #supporting-text
          >选择实际身份，查看当前保存规则的判定结果。</template
        >
        <template #items>
          <div
            v-if="previewOpen"
            role="listitem"
            class="rule-fields content-flow"
          >
            <div>
              <SubjectPicker
                :scope="context"
                :disabled="previewBusy"
                @select="context = $event"
              />
            </div>
            <form class="content-flow" @submit.prevent="preview">
              <FormField
                float-label="always"
                v-if="plugin === null"
                label="判定插件的完整模块名"
                width="100%"
                ><input
                  v-model="previewPlugin"
                  name="access-preview-plugin"
                  autocomplete="off"
                  autocapitalize="none"
                  spellcheck="false"
                  required
                  maxlength="256"
                  :disabled="previewBusy" /></FormField
              ><ScopeFields v-model="context" context :disabled="previewBusy" />
              <div>
                <Button
                  type="submit"
                  variant="outlined"
                  :disabled="previewBusy"
                  >{{ previewBusy ? "正在判定…" : "核对策略" }}</Button
                >
              </div>
            </form>
            <InlineMessage
              v-if="previewError"
              tone="error"
              announcement="polite"
              >{{ previewError }}</InlineMessage
            ><InlineMessage
              v-if="decision"
              :tone="decision.allowed ? 'info' : 'warning'"
              announcement="polite"
              ><p>
                {{
                  decision.allowed ? "Access 允许通过" : "Access 阻止响应"
                }}：{{ reasons[decision.reason] }}。
              </p>
              <p class="type-body-medium">
                策略版本 {{ decision.revision
                }}{{
                  decision.rules.length
                    ? ` · 规则 ${decision.rules.join("、")}`
                    : ""
                }}
              </p></InlineMessage
            >
          </div>
        </template>
      </ExpandableListItem>
    </List>
  </section>
</template>
