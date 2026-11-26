<script setup lang="ts">
import { computed, onMounted, onScopeDispose, ref, watch } from "vue";
import { useApplication } from "@/shared/application";
import { createMarkdown } from "@/shared/lib/markdown";
import { Button } from "@/components/yam3x/button";
import { Card } from "@/components/yam3x/card";
import { Descriptions } from "@/components/yam3x/descriptions";
import { Dialog } from "@/components/yam3x/dialog";
import { EmptyState } from "@/components/yam3x/empty-state";
import { FormField } from "@/components/yam3x/form-field";
import { Heading } from "@/components/yam3x/heading";
import { Icon } from "@/components/yam3x/icon";
import { InlineMessage } from "@/components/yam3x/inline-message";
import { ListOption, SelectionList } from "@/components/yam3x/list";
import { LinearProgressIndicator } from "@/components/yam3x/progress-indicator";
import { Select, type SelectOption } from "@/components/yam3x/select";
import {
  createUpdateApi,
  UPDATE_ID,
  UPDATE_TOKEN,
} from "./update-api";
import {
  phaseLabels,
  shortCommit,
  terminalPhases,
  type Progress,
  type Reference,
  type ReleaseCatalog,
  type ReleaseEntry,
  type Snapshot,
  type UpdateChannel,
  type UpdateRecord,
} from "./update";

const app = useApplication();
const api = createUpdateApi(app);
const markdown = createMarkdown();
const commitDate = new Intl.DateTimeFormat("zh-CN", { dateStyle: "medium" });
const catalogDate = new Intl.DateTimeFormat("zh-CN", {
  dateStyle: "short",
  timeStyle: "short",
});
const devTarget = "refs/remotes/origin/main";
const channelOptions: SelectOption[] = [
  { value: "stable", label: "stable（GitHub Release）" },
  { value: "dev", label: "dev（Git commit）" },
];
const steps = [
  { phase: "prepared", label: "准备" },
  { phase: "applying", label: "切换源码" },
  { phase: "verifying", label: "验证实例" },
  { phase: "committed", label: "完成" },
] as const;

const channel = ref<UpdateChannel>("stable");
const target = ref("");
const snapshot = ref<Snapshot>();
const references = ref<Reference[]>([]);
const catalog = ref<ReleaseCatalog>();
const record = ref<UpdateRecord>();
const progress = ref<Progress>();
const loading = ref(false);
const checking = ref(false);
const previewing = ref(false);
const applying = ref(false);
const error = ref("");
const identity = ref("");
const token = ref("");
const polling = ref(false);
const pollFailures = ref(0);
const confirmOpen = ref(false);
let timer: ReturnType<typeof setTimeout> | undefined;
let reloadTimer: ReturnType<typeof setTimeout> | undefined;
const lifetime = new AbortController();

const supported = computed(() => app.instance.value?.updates_supported !== false);
const busy = computed(
  () => loading.value || checking.value || previewing.value || applying.value,
);
const terminal = computed(() =>
  progress.value ? Boolean(terminalPhases[progress.value.phase]) : false,
);
const currentPhase = computed(() =>
  progress.value
    ? phaseLabels[progress.value.phase]
    : record.value
      ? phaseLabels[record.value.phase]
      : "",
);
const stepIndex = computed(() =>
  steps.findIndex((step) => step.phase === progress.value?.phase),
);
const showSteps = computed(() => stepIndex.value >= 0);
const selectedRelease = computed(() =>
  catalog.value?.releases.find((item) => item.tag === target.value),
);
const devReference = computed(() =>
  references.value.find((item) => item.name === "refs/remotes/origin/main"),
);
const devHint = computed(() =>
  devReference.value
    ? `提交 ${shortCommit(devReference.value.object_id)}`
    : "",
);
const releaseOptions = computed(() => catalog.value?.releases ?? []);
const catalogUpdated = computed(() =>
  catalog.value?.fetched_at
    ? catalogDate.format(new Date(catalog.value.fetched_at * 1000))
    : "",
);
const notesHtml = computed(() =>
  selectedRelease.value?.notes
    ? markdown.render(selectedRelease.value.notes)
    : "",
);
const channelModel = computed({
  get: () => channel.value,
  set: (value: string | string[] | null) => {
    if (value === "stable" || value === "dev") channel.value = value;
  },
});
const targetModel = computed({
  get: () => target.value,
  set: (value: string | string[] | null) => {
    target.value = typeof value === "string" ? value : "";
  },
});
const currentItems = computed(() => {
  const items = [
    {
      key: "current",
      label: "当前版本",
      value: catalog.value?.current ?? "未读取",
    },
  ];
  if (
    snapshot.value &&
    !catalog.value?.current.includes(shortCommit(snapshot.value.head))
  )
    items.push({
      key: "commit",
      label: "提交",
      value: shortCommit(snapshot.value.head),
    });
  items.push(
    { key: "branch", label: "分支", value: snapshot.value?.branch ?? "—" },
    {
      key: "changes",
      label: "本地改动",
      value: snapshot.value ? `${snapshot.value.changes.length} 项` : "未读取",
    },
  );
  return items;
});
const currentColumns = computed(
  () => Math.min(currentItems.value.length, 4) as 1 | 2 | 3 | 4,
);
const previewItems = computed(() => {
  const value = record.value;
  if (!value) return [];
  return [
    {
      key: "target",
      label: "目标",
      value: targetLabel(value.target_ref),
    },
    { key: "channel", label: "通道", value: value.channel },
    {
      key: "source",
      label: "源码",
      value: `${shortCommit(value.preview.source.head)} → ${shortCommit(
        value.preview.target.id,
      )}`,
    },
    {
      key: "commits",
      label: "提交差异",
      value: `目标多 ${value.preview.incoming}，当前多 ${value.preview.outgoing}`,
    },
    {
      key: "frontend",
      label: "前端",
      value: value.frontend_kind === "release" ? "Release 资产" : "源码构建",
    },
  ];
});
const hasDetail = computed(
  () =>
    Boolean(record.value) ||
    channel.value === "dev" ||
    Boolean(selectedRelease.value),
);
const confirmDescription = computed(() =>
  record.value ? `目标 ${targetLabel(record.value.target_ref)}` : "",
);

function targetLabel(value: string): string {
  return value
    .replace(/^refs\/tags\//, "")
    .replace(/^refs\/remotes\//, "")
    .replace(/^refs\/heads\//, "");
}

function stableTarget(value: ReleaseCatalog | undefined): string {
  return value?.recommended ?? value?.releases[0]?.tag ?? "";
}

function releaseDate(release: ReleaseEntry): string {
  return commitDate.format(new Date(release.commit.timestamp * 1000));
}

watch(channel, (value) => {
  target.value =
    value === "stable"
      ? stableTarget(catalog.value)
      : devReference.value
        ? devTarget
        : "";
});

watch(devReference, (reference) => {
  if (channel.value === "dev")
    target.value = reference ? devTarget : "";
});

watch(
  catalog,
  (value) => {
    if (channel.value !== "stable") return;
    const tags = value?.releases.map((release) => release.tag) ?? [];
    if (!target.value || !tags.includes(target.value))
      target.value = stableTarget(value);
  },
  { immediate: true },
);

async function load() {
  loading.value = true;
  error.value = "";
  const status = app.refresh(lifetime.signal).catch(() => undefined);
  try {
    const [nextSnapshot, refs, releases] = await Promise.all([
      api.readSnapshot(lifetime.signal),
      api.readReferences(lifetime.signal),
      api.readReleases(false, lifetime.signal),
    ]);
    await status;
    snapshot.value = nextSnapshot;
    references.value = refs;
    catalog.value = releases;
  } catch (failure) {
    error.value = message(failure, "无法读取当前更新状态");
  } finally {
    loading.value = false;
  }
}

async function check() {
  checking.value = true;
  error.value = "";
  try {
    catalog.value = await api.checkReleases(false, lifetime.signal);
    references.value = await api
      .readReferences(lifetime.signal)
      .catch(() => references.value);
  } catch (failure) {
    error.value = message(failure, "无法检查 stable release");
  } finally {
    checking.value = false;
  }
}

async function preview() {
  if (!target.value || previewing.value) return;
  previewing.value = true;
  error.value = "";
  try {
    const value = await api.preview(target.value, channel.value, lifetime.signal);
    record.value = value.record;
    identity.value = value.record.id;
    token.value = value.token;
    sessionStorage.setItem(UPDATE_ID, value.record.id);
    sessionStorage.setItem(UPDATE_TOKEN, value.token);
  } catch (failure) {
    error.value = message(failure, "预览失败");
  } finally {
    previewing.value = false;
  }
}

async function requestApply() {
  if (!record.value) return;
  if (!app.instance.value) {
    try {
      await app.refresh(lifetime.signal);
    } catch {
      error.value = "当前实例身份不可用，请刷新后重试";
      return;
    }
  }
  if (!app.instance.value) {
    error.value = "当前实例身份不可用，请刷新后重试";
    return;
  }
  confirmOpen.value = true;
}

async function apply() {
  confirmOpen.value = false;
  const value = record.value;
  const instance = app.instance.value;
  if (!value || !instance) return;
  applying.value = true;
  error.value = "";
  try {
    await api.apply(value.id, instance.instance_id, lifetime.signal);
  } catch (failure) {
    error.value = message(failure, "更新请求结果未确认；正在尝试读取状态");
  } finally {
    applying.value = false;
    startPolling();
  }
}

function resetPreview() {
  record.value = undefined;
  identity.value = "";
  token.value = "";
  progress.value = undefined;
  pollFailures.value = 0;
  sessionStorage.removeItem(UPDATE_ID);
  sessionStorage.removeItem(UPDATE_TOKEN);
  error.value = "";
}

function startPolling() {
  if (!identity.value || !token.value || polling.value) return;
  polling.value = true;
  void poll();
}

async function poll() {
  timer = undefined;
  if (!identity.value || !token.value) {
    polling.value = false;
    return;
  }
  try {
    const value = await api.progress(identity.value, token.value);
    progress.value = value;
    pollFailures.value = 0;
    error.value = "";
    if (terminalPhases[value.phase]) {
      sessionStorage.removeItem(UPDATE_ID);
      sessionStorage.removeItem(UPDATE_TOKEN);
      polling.value = false;
      if (value.phase === "committed")
        reloadTimer = setTimeout(() => location.reload(), 1200);
      return;
    }
  } catch {
    // The application or updater may be between listeners; retry without giving up.
    pollFailures.value += 1;
  }
  timer = setTimeout(() => void poll(), 1000);
}

function message(value: unknown, fallback: string): string {
  return value instanceof Error && value.message ? value.message : fallback;
}

function reloadPage() {
  location.reload();
}

onMounted(() => {
  if (!supported.value) return;
  const storedId = sessionStorage.getItem(UPDATE_ID);
  const storedToken = sessionStorage.getItem(UPDATE_TOKEN);
  if (storedId && storedToken) {
    identity.value = storedId;
    token.value = storedToken;
    startPolling();
    return;
  }
  void load();
});

onScopeDispose(() => {
  lifetime.abort();
  if (timer) clearTimeout(timer);
  if (reloadTimer) clearTimeout(reloadTimer);
});
</script>

<template>
  <section
    class="maintenance-system content-flow"
    aria-label="应用更新"
    :aria-busy="busy || polling"
  >
    <InlineMessage v-if="!supported" tone="warning" announcement="polite">
      当前目录不是 Git 工作区，更新入口不可用。
    </InlineMessage>

    <template v-else>
      <InlineMessage
        v-if="error"
        tone="error"
        announcement="polite"
        title="操作未完成"
      >
        {{ error }}
        <template v-if="!snapshot" #actions>
          <Button variant="text" :disabled="loading" @click="load">重试</Button>
        </template>
      </InlineMessage>

      <Card v-if="snapshot || catalog" variant="filled">
        <template #content>
          <div class="content-flow-small">
            <div class="section-toolbar update-summary-toolbar">
              <Heading :level="2" variant="title" size="medium"
                >当前状态</Heading
              >
              <FormField
                v-if="!progress && !polling"
                float-label="always"
                label="更新通道"
                class="update-channel"
                width="100%"
              >
                <Select
                  v-model="channelModel"
                  :options="channelOptions"
                  :disabled="busy || Boolean(record)"
                />
              </FormField>
            </div>
            <Descriptions
              :columns="currentColumns"
              layout="stacked"
              :items="currentItems"
            >
              <template #value="{ item }">
                <span
                  :class="{ 'update-current-value': item.key === 'current' }"
                  >{{ item.value }}</span
                >
              </template>
            </Descriptions>
          </div>
        </template>
      </Card>

      <Card
        v-if="progress || polling || (identity && !record)"
        variant="outlined"
      >
        <template #content>
          <section class="content-flow-small" aria-label="更新进度">
            <Heading :level="2" variant="title" size="medium"
              >更新进度</Heading
            >
            <p class="type-body-medium" role="status" aria-live="polite">
              {{ currentPhase || "正在读取更新状态" }}
            </p>
            <ol v-if="showSteps" class="update-steps" aria-label="更新阶段">
              <li
                v-for="(step, index) in steps"
                :key="step.phase"
                :class="{
                  'update-step--done': index < stepIndex,
                  'update-step--current': index === stepIndex,
                }"
                :aria-current="index === stepIndex ? 'step' : undefined"
                :aria-label="`${step.label}${
                  index < stepIndex
                    ? '，已完成'
                    : index === stepIndex
                      ? '，当前'
                      : ''
                }`"
              >
                <span class="update-step-marker" aria-hidden="true">{{
                  index < stepIndex ? "✓" : index + 1
                }}</span>
                <span>{{ step.label }}</span>
              </li>
            </ol>
            <LinearProgressIndicator
              v-if="!terminal"
              mode="indeterminate"
              aria-label="更新进行中"
            />
            <InlineMessage
              v-if="pollFailures >= 3 && !terminal"
              tone="warning"
              announcement="polite"
            >
              更新状态连接中断，正在重试。
            </InlineMessage>
            <InlineMessage
              v-if="progress?.phase === 'committed'"
              tone="success"
              announcement="polite"
            >
              更新完成，正在重新加载。
            </InlineMessage>
            <InlineMessage
              v-else-if="progress?.phase === 'rolled_back'"
              tone="warning"
              announcement="polite"
            >
              已回滚，应用已恢复到更新前版本。
            </InlineMessage>
            <InlineMessage
              v-else-if="progress?.phase === 'failed'"
              tone="error"
              announcement="polite"
              title="更新未完成"
            >
              更新与回滚均需人工处理，请查看日志。
            </InlineMessage>
            <InlineMessage
              v-if="progress?.error"
              tone="error"
              announcement="polite"
            >
              {{ progress.error }}
            </InlineMessage>
            <pre
              v-if="progress?.logs.length"
              class="update-logs type-body-small"
              tabindex="0"
              aria-label="更新日志"
              >{{ progress.logs.join("\n") }}</pre
            >
            <div
              v-if="
                progress?.phase === 'rolled_back' ||
                progress?.phase === 'failed'
              "
              class="action-row"
            >
              <Button variant="outlined" @click="reloadPage"
                >重新加载</Button
              >
            </div>
          </section>
        </template>
      </Card>

      <div
        v-else
        class="update-workbench"
        :class="{
          'update-workbench--single': !hasDetail,
          'update-workbench--reviewing': Boolean(record),
        }"
      >
        <Card class="update-target-panel" variant="outlined">
          <template #content>
            <div class="content-flow-small">
              <template v-if="channel === 'stable'">
                <div class="section-toolbar">
                  <Heading :level="2" variant="title" size="medium"
                    >可用版本</Heading
                  >
                  <div class="update-list-tools">
                    <span
                      v-if="catalogUpdated"
                      class="type-body-small color-on-surface-variant"
                      >更新于 {{ catalogUpdated }}</span
                    >
                    <Button
                      v-if="releaseOptions.length"
                      type="button"
                      variant="outlined"
                      :disabled="busy || Boolean(record)"
                      @click="check"
                    >
                      <template #icon><Icon name="restart_alt" /></template>
                      {{ checking ? "检查中…" : "检查更新" }}
                    </Button>
                  </div>
                </div>

                <LinearProgressIndicator
                  v-if="loading"
                  mode="indeterminate"
                  aria-label="读取更新状态"
                />
                <InlineMessage
                  v-if="catalog?.refresh_error"
                  tone="error"
                  announcement="polite"
                >
                  {{ catalog.refresh_error }}
                </InlineMessage>
                <InlineMessage
                  v-else-if="catalog?.stale"
                  tone="warning"
                  announcement="polite"
                >
                  版本列表可能已过期，请检查更新。
                </InlineMessage>

                <SelectionList
                  v-if="releaseOptions.length"
                  v-model="targetModel"
                  label="可用版本"
                  class="update-release-list"
                  :disabled="busy || Boolean(record)"
                >
                  <ListOption
                    v-for="release in releaseOptions"
                    :key="release.tag"
                    :value="release.tag"
                    :disabled="busy || Boolean(record)"
                  >
                    <span class="update-release-title">
                      {{ release.version }}
                      <span
                        v-if="release.tag === catalog?.recommended"
                        class="update-badge update-badge--recommended"
                        >推荐</span
                      >
                      <span
                        v-if="release.version === catalog?.current"
                        class="update-badge"
                        >当前</span
                      >
                      <span
                        v-if="release.prerelease"
                        class="update-badge update-badge--prerelease"
                        >预发布</span
                      >
                    </span>
                    <template #supporting-text>
                      <span class="update-release-meta">
                        <span>提交 {{ shortCommit(release.commit.id) }}</span>
                        <span>{{ releaseDate(release) }}</span>
                      </span>
                    </template>
                  </ListOption>
                </SelectionList>

                <EmptyState
                  v-else-if="catalog && !loading"
                  title="暂无可安装版本"
                  description="检查更新后重试。"
                  icon="cloud_download"
                >
                  <template #actions>
                    <Button
                      type="button"
                      variant="outlined"
                      :disabled="busy"
                      @click="check"
                      >{{ checking ? "检查中…" : "检查更新" }}</Button
                    >
                  </template>
                </EmptyState>
              </template>

              <template v-else>
                <Heading :level="2" variant="title" size="medium"
                  >开发版本</Heading
                >
                <FormField
                  v-if="devReference"
                  float-label="always"
                  label="目标分支"
                  width="100%"
                  :hint="devHint"
                >
                  <input
                    :value="targetLabel(devTarget)"
                    readonly
                    aria-readonly="true"
                  />
                </FormField>
                <InlineMessage v-else tone="warning" announcement="polite">
                  未找到 origin/main，请检查远端分支后重试。
                </InlineMessage>
              </template>
            </div>
          </template>
        </Card>

        <Card
          v-if="record"
          class="update-detail-panel"
          variant="filled"
        >
          <template #content>
            <div class="content-flow-small">
              <div class="update-detail-heading">
                <Heading :level="2" variant="title" size="medium"
                  >更新预览</Heading
                >
                <div class="action-row">
                  <Button
                    variant="text"
                    :disabled="applying"
                    @click="resetPreview"
                    >重新选择</Button
                  >
                  <Button
                    :disabled="applying || record.phase !== 'prepared'"
                    @click="requestApply"
                    >{{ applying ? "正在提交…" : "确认更新" }}</Button
                  >
                </div>
              </div>
              <p class="type-body-small color-on-surface-variant">
                确认后停服并重启
              </p>
              <Descriptions
                :columns="1"
                layout="inline"
                :items="previewItems"
              />
              <InlineMessage
                v-if="record.error"
                tone="error"
                announcement="polite"
              >
                {{ record.error }}
              </InlineMessage>
            </div>
          </template>
        </Card>

        <Card
          v-else-if="channel === 'stable' && selectedRelease"
          class="update-detail-panel"
          variant="filled"
        >
          <template #content>
            <div class="content-flow-small">
              <div class="update-detail-heading">
                <Heading :level="2" variant="title" size="medium"
                  >{{ selectedRelease.version }}</Heading
                >
                <Button
                  :disabled="busy || !target"
                  @click="preview"
                  >{{ previewing ? "预览中…" : "预览更新" }}</Button
                >
              </div>
              <p class="update-release-meta type-body-small color-on-surface-variant">
                <span>提交 {{ shortCommit(selectedRelease.commit.id) }}</span>
                <span>{{ releaseDate(selectedRelease) }}</span>
              </p>
              <p class="type-body-small color-on-surface-variant">
                确认后停服并重启
              </p>
              <div class="update-detail-notes content-flow-small">
                <Heading :level="3" variant="title" size="small"
                  >版本说明</Heading
                >
                <!-- Only the fixed Markdown parser owns this HTML; raw source is never assigned here. -->
                <div
                  v-if="notesHtml"
                  class="markdown-content type-body-small update-notes"
                  tabindex="0"
                  aria-label="版本说明"
                  v-html="notesHtml"
                />
                <p v-else class="type-body-small color-on-surface-variant">
                  暂无版本说明。
                </p>
              </div>
            </div>
          </template>
        </Card>

        <Card
          v-else-if="channel === 'dev'"
          class="update-detail-panel"
          variant="filled"
        >
          <template #content>
            <div class="content-flow-small">
              <div class="update-detail-heading">
                <Heading :level="2" variant="title" size="medium"
                  >开发构建</Heading
                >
                <Button
                  :disabled="busy || !target"
                  @click="preview"
                  >{{ previewing ? "预览中…" : "预览更新" }}</Button
                >
              </div>
              <p class="type-body-small color-on-surface-variant">
                从远端源码构建 webui，需要 Node 和 pnpm。
              </p>
              <p class="type-body-small color-on-surface-variant">
                确认后停服并重启
              </p>
            </div>
          </template>
        </Card>
      </div>
    </template>

    <Dialog
      v-model:open="confirmOpen"
      title="确认更新"
      :description="confirmDescription || undefined"
    >
      <p class="type-body-medium">
        应用将停止服务，切换到目标源码并重启。失败时会尝试自动回滚。
      </p>
      <template #actions>
        <Button variant="text" @click="confirmOpen = false">取消</Button>
        <Button @click="apply">确认更新</Button>
      </template>
    </Dialog>
  </section>
</template>

<style scoped>
.update-current-value {
  font: var(--md-sys-typescale-title-medium-font);
  letter-spacing: var(--md-sys-typescale-title-medium-tracking);
  font-variant-numeric: tabular-nums;
}
.update-summary-toolbar {
  align-items: flex-start;
}
.update-release-meta {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: var(--md-sys-spacing-4) var(--md-sys-spacing-12);
}
.update-release-meta span:first-child {
  font-variant-numeric: tabular-nums;
}
.update-channel {
  inline-size: 100%;
  max-inline-size: 20rem;
}
.update-workbench {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(20rem, 1fr);
  gap: var(--md-sys-spacing-24);
  align-items: start;
}
.update-workbench--single {
  grid-template-columns: minmax(0, 1fr);
}
.update-target-panel,
.update-detail-panel {
  min-inline-size: 0;
}
.update-list-tools {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--md-sys-spacing-8);
}
.update-release-list {
  max-block-size: min(28rem, 55dvh);
  overflow: auto;
}
.update-release-title {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--md-sys-spacing-8);
}
.update-badge {
  display: inline-flex;
  align-items: center;
  min-block-size: 1.25rem;
  padding-inline: var(--md-sys-spacing-8);
  border: 1px solid var(--md-sys-color-outline-variant);
  border-radius: var(--md-sys-shape-corner-small);
  color: var(--md-sys-color-on-surface-variant);
  font: var(--md-sys-typescale-label-small-font);
  letter-spacing: var(--md-sys-typescale-label-small-tracking);
}
.update-badge--recommended {
  border-color: var(--md-sys-color-primary);
  color: var(--md-sys-color-primary);
}
.update-badge--prerelease {
  border-color: var(--md-sys-color-tertiary);
  color: var(--md-sys-color-tertiary);
}
.update-detail-notes {
  padding-block-start: var(--md-sys-spacing-16);
  border-block-start: 1px solid var(--md-sys-color-outline-variant);
}
.update-detail-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: var(--md-sys-spacing-8);
}
.update-notes {
  max-block-size: 8rem;
  overflow: auto;
}
.update-notes :deep(:is(h1, h2, h3, h4, h5, h6)) {
  margin: 0;
  font: var(--md-sys-typescale-title-small-font);
  letter-spacing: var(--md-sys-typescale-title-small-tracking);
}
.update-steps {
  display: flex;
  flex-wrap: wrap;
  gap: var(--md-sys-spacing-12) var(--md-sys-spacing-24);
  margin: 0;
  padding: 0;
  list-style: none;
}
.update-steps li {
  display: flex;
  align-items: center;
  gap: var(--md-sys-spacing-8);
  color: var(--md-sys-color-on-surface-variant);
  font: var(--md-sys-typescale-label-large-font);
  letter-spacing: var(--md-sys-typescale-label-large-tracking);
}
.update-step-marker {
  display: grid;
  place-items: center;
  inline-size: 1.5rem;
  block-size: 1.5rem;
  border: 1px solid var(--md-sys-color-outline);
  border-radius: 50%;
  font: var(--md-sys-typescale-label-small-font);
}
.update-step--done .update-step-marker {
  border-color: var(--md-sys-color-primary);
  background: var(--md-sys-color-primary);
  color: var(--md-sys-color-on-primary);
}
.update-step--current {
  color: var(--md-sys-color-on-surface);
}
.update-step--current .update-step-marker {
  border-color: var(--md-sys-color-primary);
  color: var(--md-sys-color-primary);
}
.update-logs {
  margin: 0;
  padding: var(--md-sys-spacing-16);
  border-radius: var(--md-sys-shape-corner-medium);
  background: var(--md-sys-color-surface-container-low);
  max-block-size: 20rem;
  overflow: auto;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
@media (max-width: 1199.98px) {
  .update-workbench {
    grid-template-columns: minmax(0, 1fr);
  }
  .update-workbench--reviewing .update-target-panel {
    display: none;
  }
}
</style>
