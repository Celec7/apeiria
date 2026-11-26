<script setup lang="ts">
import { computed, onMounted, onScopeDispose, ref, watch } from "vue";
import { RouterLink, useRoute, useRouter } from "vue-router";
import { useApplication } from "@/shared/application";
import { createAgentPersonasApi } from "@/features/agent/personas-api";
import type {
  Persona,
  PersonaDraft,
  PersonaSelection,
} from "@/features/agent/personas-api";
import { useEditor } from "@/shared/drafts";
import { focusFirstInvalid } from "@/shared/lib/focus";
import { Button } from "@/components/yam3x/button";
import { FormField } from "@/components/yam3x/form-field";
import { Heading } from "@/components/yam3x/heading";
import { InlineMessage } from "@/components/yam3x/inline-message";
import { List, ListAction } from "@/components/yam3x/list";
import { HttpError } from "@/shared/http";
import { createIdRetention } from "@/shared/idRetention";
import { equal } from "@/shared/lib/equal";

interface PendingCreate {
  operationId: string;
  draft: PersonaDraft;
}

const OPERATION_STORAGE_KEY = "apeiria.ai.persona-create-operation";
const operationRetention = createIdRetention(
  OPERATION_STORAGE_KEY,
  sessionStorage,
  {
    load: "无法读取人格创建标识。",
    store: "无法保存人格创建标识，尚未提交创建。",
    clear: "无法清除本地人格创建标识。",
  },
  (value) =>
    /^[a-f\d]{8}-[a-f\d]{4}-[a-f\d]{4}-[a-f\d]{4}-[a-f\d]{12}$/i.test(value),
);
const app = useApplication();
const personasApi = createAgentPersonasApi(app);
const route = useRoute();
const router = useRouter();
const items = ref<Persona[]>([]);
const nextAfter = ref<string | null>(null);
const defaultSelection = ref<PersonaSelection>();
const baseline = ref<Persona>();
const draft = ref<PersonaDraft>();
const pendingCreate = ref<PendingCreate>();
const loading = ref(true);
const loadingMore = ref(false);
const busy = ref(false);
const blocked = ref(false);
const error = operationRetention.error;
const notice = ref("");
const listError = ref("");
const lifetime = new AbortController();
let detailController: AbortController | undefined;
let detailGeneration = 0;
const selectedId = computed(() => String(route.params.id ?? ""));
const creating = computed(() => route.query.new === "1");
const hasPersonaSelection = computed(
  () => creating.value || !!selectedId.value,
);
const dirty = computed(() =>
  !!draft.value && !!baseline.value
    ? !equal(draft.value, {
        title: baseline.value.title,
        body: baseline.value.body,
      })
    : !!draft.value &&
      creating.value &&
      (!!draft.value.title || !!draft.value.body),
);
const title = computed(() =>
  creating.value ? "新建人格" : selectedId.value ? "编辑人格" : "人格",
);
const isDefault = computed(
  () =>
    !!baseline.value &&
    baseline.value.id === defaultSelection.value?.persona.id,
);

async function readDirectory(append = false): Promise<void> {
  if (loadingMore.value || lifetime.signal.aborted) return;
  loadingMore.value = append;
  loading.value = !append;
  listError.value = "";
  try {
    const result = await personasApi.readDirectory(
      append ? (nextAfter.value ?? undefined) : undefined,
      lifetime.signal,
    );
    if (lifetime.signal.aborted) return;
    items.value = append ? [...items.value, ...result.items] : result.items;
    nextAfter.value = result.next_after;
  } catch (failure) {
    if (!lifetime.signal.aborted)
      listError.value =
        failure instanceof Error ? failure.message : "人格列表无法读取";
  } finally {
    if (!lifetime.signal.aborted) {
      loading.value = false;
      loadingMore.value = false;
    }
  }
}

async function readDefault(): Promise<void> {
  try {
    const result = await personasApi.readDefault(lifetime.signal);
    if (!lifetime.signal.aborted) defaultSelection.value = result;
  } catch (failure) {
    if (!lifetime.signal.aborted)
      error.value =
        failure instanceof Error ? failure.message : "默认人格无法读取";
  }
}

async function readDetail(): Promise<void> {
  const generation = ++detailGeneration;
  detailController?.abort();
  const controller = new AbortController();
  detailController = controller;
  baseline.value = undefined;
  error.value = "";
  notice.value = "";
  blocked.value = false;
  if (creating.value) {
    draft.value = { title: "", body: "" };
    return;
  }
  if (!selectedId.value) {
    draft.value = undefined;
    return;
  }
  try {
    const result = await personasApi.read(selectedId.value, controller.signal);
    if (!controller.signal.aborted && generation === detailGeneration) {
      baseline.value = result;
      draft.value = { title: result.title, body: result.body };
    }
  } catch (failure) {
    if (!controller.signal.aborted && generation === detailGeneration)
      error.value = failure instanceof Error ? failure.message : "人格无法读取";
  }
}

function adoptPersona(value: Persona): void {
  baseline.value = value;
  draft.value = { title: value.title, body: value.body };
  blocked.value = false;
  items.value = items.value.some((item) => item.id === value.id)
    ? items.value.map((item) => (item.id === value.id ? value : item))
    : [value, ...items.value];
}

async function reconcileCreate(operationId: string): Promise<void> {
  busy.value = true;
  error.value = "";
  try {
    const value = await personasApi.readByOperation(
      operationId,
      lifetime.signal,
    );
    if (lifetime.signal.aborted) return;
    operationRetention.clear();
    pendingCreate.value = undefined;
    adoptPersona(value);
    notice.value = "人格创建已确认。";
    await router.replace(`/ai/settings/reply/personas/${value.id}`);
  } catch (failure) {
    if (lifetime.signal.aborted) return;
    if (failure instanceof HttpError && failure.status === 404) {
      error.value = pendingCreate.value
        ? "暂未找到已保存的人格。可以用同一操作标识安全重试。"
        : "没有找到未确认的人格创建结果。列表已保留，可重新创建。";
      if (!pendingCreate.value) {
        operationRetention.clear();
        blocked.value = false;
      } else {
        blocked.value = true;
      }
    } else {
      error.value =
        failure instanceof Error ? failure.message : "人格创建结果无法核对";
      blocked.value = true;
    }
  } finally {
    if (!lifetime.signal.aborted) busy.value = false;
  }
}

async function save(safeRetry = false): Promise<boolean> {
  if (
    !draft.value ||
    busy.value ||
    (blocked.value && !(safeRetry && creating.value && pendingCreate.value))
  )
    return false;
  if (!draft.value.title.trim()) {
    error.value = "请填写人格名称。";
    void focusFirstInvalid();
    return false;
  }
  if (!draft.value.body.trim()) {
    error.value = "请填写人格指令。";
    void focusFirstInvalid();
    return false;
  }
  if (!dirty.value) return true;
  busy.value = true;
  error.value = "";
  notice.value = "";
  try {
    let value: Persona;
    if (creating.value) {
      const operation = pendingCreate.value ?? {
        operationId: crypto.randomUUID(),
        draft: structuredClone(draft.value),
      };
      pendingCreate.value = operation;
      if (!operationRetention.persist(operation.operationId)) return false;
      value = await personasApi.create(
        operation.draft,
        operation.operationId,
        lifetime.signal,
      );
      operationRetention.clear();
      pendingCreate.value = undefined;
      adoptPersona(value);
      notice.value = "人格已创建。";
      await router.replace(`/ai/settings/reply/personas/${value.id}`);
      void readDirectory();
      return true;
    }
    if (!baseline.value) return false;
    value = await personasApi.update(
      baseline.value.id,
      draft.value,
      baseline.value.revision,
      lifetime.signal,
    );
    adoptPersona(value);
    notice.value = "人格指令已保存，后续执行会使用新版本。";
    return true;
  } catch (failure) {
    if (lifetime.signal.aborted) return false;
    error.value =
      failure instanceof Error ? failure.message : "人格保存结果未确认";
    void focusFirstInvalid();
    blocked.value =
      !(failure instanceof HttpError) ||
      failure.status === 0 ||
      failure.status >= 500;
    if (creating.value && pendingCreate.value) blocked.value = true;
    return false;
  } finally {
    if (!lifetime.signal.aborted) busy.value = false;
  }
}

async function setDefault(): Promise<void> {
  if (!baseline.value || !defaultSelection.value || dirty.value || busy.value)
    return;
  busy.value = true;
  error.value = "";
  try {
    const value = await personasApi.setDefault(
      baseline.value.id,
      defaultSelection.value.revision,
      lifetime.signal,
    );
    if (!lifetime.signal.aborted) {
      defaultSelection.value = value;
      notice.value = "已设为全局默认；跟随默认的会话会在后续执行中使用。";
    }
  } catch (failure) {
    if (lifetime.signal.aborted) return;
    const message =
      failure instanceof Error ? failure.message : "默认人格保存结果未确认";
    await readDefault();
    if (defaultSelection.value?.persona.id === baseline.value.id) {
      notice.value = "默认人格已确认更新。";
    } else {
      error.value = message;
    }
  } finally {
    if (!lifetime.signal.aborted) busy.value = false;
  }
}

async function reload(): Promise<void> {
  if (busy.value) return;
  await Promise.all([readDirectory(), readDefault(), readDetail()]);
}

useEditor({
  title: "人格",
  dirty: () => dirty.value,
  save,
  discard: () => {
    if (baseline.value)
      draft.value = { title: baseline.value.title, body: baseline.value.body };
    else if (creating.value) draft.value = { title: "", body: "" };
  },
});

watch(
  () => [route.params.id, route.query.new],
  () => void readDetail(),
  { immediate: true },
);
onMounted(() => {
  void readDirectory();
  void readDefault();
  const operationId = operationRetention.pending.value;
  if (operationId) void reconcileCreate(operationId);
});
onScopeDispose(() => {
  lifetime.abort();
  detailController?.abort();
});
</script>

<template>
  <div class="ai-personas-page content-flow">
    <header class="ai-personas-heading">
      <div>
        <Heading
          id="persona-page-title"
          :level="2"
          variant="headline"
          size="small"
          >{{ title }}</Heading
        >
      </div>
      <div class="ai-personas-actions">
        <RouterLink
          v-if="hasPersonaSelection"
          to="/ai/settings/reply/personas"
          custom
          v-slot="{ href, navigate }"
        >
          <Button
            class="compact-detail-back"
            variant="text"
            :href="href"
            @click="navigate"
          >
            返回列表
          </Button>
        </RouterLink>
        <Button variant="text" :disabled="loading || busy" @click="reload"
          >重新读取</Button
        >
      </div>
    </header>

    <InlineMessage
      v-if="error"
      tone="error"
      announcement="polite"
      data-error-summary
      tabindex="-1"
      >{{ error }}</InlineMessage
    >
    <InlineMessage v-if="notice" tone="info">{{ notice }}</InlineMessage>
    <div
      class="ai-personas-layout"
      :class="{ 'has-selection': hasPersonaSelection }"
    >
      <section class="content-flow-small" aria-labelledby="persona-list-title">
        <div class="ai-personas-subheading">
          <Heading
            id="persona-list-title"
            :level="3"
            variant="title"
            size="medium"
            >人格列表</Heading
          >
          <RouterLink
            :to="{
              path: '/ai/settings/reply/personas',
              query: { new: '1' },
            }"
            custom
            v-slot="{ href, navigate }"
          >
            <Button
              variant="filled-tonal"
              :disabled="busy"
              :href="href"
              @click="navigate"
              >新建</Button
            >
          </RouterLink>
        </div>
        <InlineMessage v-if="listError" tone="error" announcement="polite">{{
          listError
        }}</InlineMessage>
        <p v-if="loading" role="status" class="type-body-medium">
          正在读取人格…
        </p>
        <List v-if="items.length" variant="segmented">
          <RouterLink
            v-for="item in items"
            :key="item.id"
            :to="`/ai/settings/reply/personas/${item.id}`"
            custom
            v-slot="{ href, navigate }"
          >
            <ListAction
              :href="href"
              :aria-current="selectedId === item.id ? 'page' : undefined"
              @click="navigate"
            >
              {{ item.title }}
              <template #supporting-text>{{
                item.id === defaultSelection?.persona.id
                  ? "全局默认"
                  : "可供会话选择"
              }}</template>
            </ListAction>
          </RouterLink>
        </List>
        <p
          v-else-if="!loading && !listError"
          class="type-body-medium color-on-surface-variant"
        >
          还没有人格。
        </p>
        <Button
          v-if="nextAfter"
          variant="text"
          :disabled="loadingMore"
          @click="readDirectory(true)"
        >
          {{ loadingMore ? "正在读取…" : "读取更多" }}
        </Button>
      </section>

      <section
        v-if="creating || selectedId || baseline"
        class="ai-persona-editor content-flow-small"
        aria-labelledby="persona-editor-title"
      >
        <Heading
          id="persona-editor-title"
          :level="3"
          variant="title"
          size="medium"
          >{{
            creating ? "新建人格" : (baseline?.title ?? "正在读取人格…")
          }}</Heading
        >
        <p v-if="selectedId && !baseline && !error" role="status">
          正在读取人格…
        </p>
        <template v-if="draft && (creating || baseline)">
          <FormField float-label="always" label="名称" width="100%">
            <input
              v-model="draft.title"
              name="persona-title"
              autocomplete="off"
              autocapitalize="none"
              spellcheck="false"
              maxlength="128"
              :disabled="busy || blocked"
            />
          </FormField>
          <FormField float-label="always" label="人格指令" width="100%">
            <textarea
              v-model="draft.body"
              name="persona-instructions"
              autocomplete="off"
              maxlength="65536"
              rows="18"
              :disabled="busy || blocked"
            />
          </FormField>
          <details v-if="baseline" class="ai-persona-technical">
            <summary>技术信息</summary>
            <code>{{ baseline.id }} · revision {{ baseline.revision }}</code>
          </details>
          <div class="ai-personas-actions">
            <Button
              v-if="creating"
              variant="filled"
              :disabled="busy || (blocked && !pendingCreate) || !dirty"
              @click="save(!!pendingCreate)"
            >
              {{
                busy
                  ? "正在保存…"
                  : pendingCreate
                    ? "重试创建"
                    : "创建人格"
              }}
            </Button>
            <Button
              v-else
              variant="filled"
              :disabled="busy || blocked || !dirty"
              @click="save()"
              >{{ busy ? "正在保存…" : "保存指令" }}</Button
            >
            <Button v-if="isDefault" variant="filled-tonal" disabled
              >全局默认</Button
            >
            <Button
              v-else-if="baseline"
              variant="filled-tonal"
              :disabled="busy || blocked || dirty"
              @click="setDefault"
              >设为默认</Button
            >
            <Button
              v-if="dirty"
              variant="text"
              :disabled="busy"
              @click="
                draft = baseline
                  ? { title: baseline.title, body: baseline.body }
                  : { title: '', body: '' }
              "
              >取消更改</Button
            >
            <Button
              v-if="blocked && pendingCreate"
              variant="text"
              :disabled="busy"
              @click="reconcileCreate(pendingCreate.operationId)"
              >核对创建</Button
            >
          </div>
        </template>
        <p v-else-if="error" role="status" class="type-body-medium">
          无法读取这条人格。
        </p>
        <p v-else class="type-body-medium color-on-surface-variant">
          选择一个人格查看指令，或新建人格。
        </p>
      </section>
      <section v-else class="selection-empty">
        <p class="type-body-medium color-on-surface-variant">选择一项人格</p>
      </section>
    </div>
  </div>
</template>
