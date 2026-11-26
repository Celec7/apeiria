<script setup lang="ts">
import { computed } from "vue";
import { Button } from "@/components/yam3x/button";
import { Card } from "@/components/yam3x/card";
import { Checkbox } from "@/components/yam3x/checkbox";
import { Dialog } from "@/components/yam3x/dialog";
import { Chip, ChipSet } from "@/components/yam3x/chips";
import { FilterChip, FilterChipSet } from "@/components/yam3x/chips";
import { FormField } from "@/components/yam3x/form-field";
import { Heading } from "@/components/yam3x/heading";
import { Icon } from "@/components/yam3x/icon";
import { InlineMessage } from "@/components/yam3x/inline-message";
import { LinearProgressIndicator } from "@/components/yam3x/progress-indicator";
import { Select, type SelectOption } from "@/components/yam3x/select";
import { useApplication } from "@/shared/application";
import { friendlyName } from "./labels";
import { useStoreCatalog } from "./useStoreCatalog";
import { useStoreInstall } from "./useStoreInstall";
import type { StoreItem } from "./types";

const app = useApplication();
const catalog = useStoreCatalog(app);
const {
  api,
  kind,
  query,
  sort,
  installedFirst,
  page,
  result,
  loading,
  loadError,
  label,
  sortOptions,
  items,
  lastPage,
  pages,
  load,
  queueSearch,
  submitSearch,
  changeKind: changeCatalogKind,
  changeSort,
  choosePage,
} = catalog;
const {
  selected,
  detailOpen,
  variant,
  extras,
  availableExtras,
  busy,
  error,
  notice,
  openItem,
  toggleExtra,
  install,
  adopt,
} = useStoreInstall(api, { load, result, pathFor: installedPathFor });

const variantOptions = computed<SelectOption[]>(
  () =>
    selected.value?.variants.map((item) => ({
      value: item.id,
      label: item.label,
    })) || [],
);

function changeKind(value: string | string[] | null): void {
  changeCatalogKind(value);
  selected.value = undefined;
  detailOpen.value = false;
}

function formatUpdated(value?: string | null): string {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleDateString("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  });
}

function installedPathFor(item: StoreItem): string {
  return `/extensions/${item.kind === "plugin" ? "plugins" : "adapters"}/${encodeURIComponent(item.id)}`;
}
</script>

<template>
  <section class="content-flow store-page" aria-label="商店">
    <header class="store-masthead">
      <div class="store-controls">
        <FilterChipSet
          :model-value="kind"
          :options="[
            { value: 'plugin', label: '插件' },
            { value: 'adapter', label: '适配器' },
          ]"
          label="商店类型"
          @update:model-value="changeKind"
        />
        <FilterChip v-model:selected="installedFirst">已安装优先</FilterChip>
        <FormField
          class="store-sort"
          label="排序"
          float-label="always"
          width="12rem"
        >
          <Select
            :model-value="sort"
            :options="sortOptions"
            @update:model-value="changeSort"
          />
        </FormField>
      </div>
      <FormField
        class="store-search"
        label="搜索商店"
        float-label="always"
        width="100%"
      >
        <template #prefix><Icon name="search" /></template>
        <input
          v-model="query"
          type="search"
          name="store-search"
          autocomplete="off"
          spellcheck="false"
          maxlength="256"
          placeholder="名称、包名或描述…"
          @input="queueSearch"
          @keydown.enter.prevent="submitSearch"
        />
      </FormField>
    </header>

    <InlineMessage v-if="loadError" tone="error" announcement="polite">
      {{ loadError }}
      <template #actions>
        <Button variant="text" @click="load({ force: true })">重试</Button>
      </template>
    </InlineMessage>
    <InlineMessage v-if="error" tone="error" announcement="polite">{{
      error
    }}</InlineMessage>
    <InlineMessage
      v-if="notice"
      tone="success"
      announcement="polite"
      :title="notice.title"
    >
      {{ notice.message }}
      <template #actions>
        <Button variant="text" :href="`#${notice.path}`">打开</Button>
      </template>
    </InlineMessage>

    <nav v-if="lastPage > 1" class="store-pagination" aria-label="商店分页">
      <Button
        variant="text"
        shape="round"
        aria-label="上一页"
        :disabled="page === 1"
        @click="choosePage(page - 1)"
        ><template #icon><Icon name="chevron_left" /></template
      ></Button>
      <template v-for="(value, index) in pages" :key="`${value}-${index}`">
        <span v-if="value === null" class="store-ellipsis">…</span>
        <Button
          v-else
          :variant="value === page ? 'filled-tonal' : 'text'"
          :aria-current="value === page ? 'page' : undefined"
          @click="choosePage(value)"
          >{{ value }}</Button
        >
      </template>
      <Button
        variant="text"
        shape="round"
        aria-label="下一页"
        :disabled="page === lastPage"
        @click="choosePage(page + 1)"
        ><template #icon><Icon name="chevron_right" /></template
      ></Button>
    </nav>

    <LinearProgressIndicator
      v-if="loading && result"
      mode="indeterminate"
      aria-label="更新商店结果"
    />

    <template v-if="loading && !result">
      <p role="status" class="type-body-medium">正在读取商店…</p>
      <div class="store-grid">
        <Card
          v-for="index in 6"
          :key="index"
          variant="outlined"
          class="store-card store-skeleton"
          aria-hidden="true"
        >
          <template #content>
            <div class="store-skeleton-head">
              <span class="store-skeleton-icon"></span>
              <span
                class="store-skeleton-line store-skeleton-line--title"
              ></span>
            </div>
            <span class="store-skeleton-line"></span>
            <span class="store-skeleton-line store-skeleton-line--short"></span>
          </template>
        </Card>
      </div>
    </template>
    <div v-else-if="items.length" class="store-grid">
      <Card
        v-for="item in items"
        :key="item.id"
        variant="outlined"
        class="store-card"
      >
        <template #content>
          <article class="store-card-main">
            <header class="store-card-head">
              <div class="store-card-title-wrap">
                <Heading
                  :level="2"
                  variant="title"
                  size="medium"
                  class="store-card-title"
                >
                  {{ friendlyName(item.name) }}
                </Heading>
                <span
                  v-if="item.official"
                  class="store-badge store-badge--official type-label-medium"
                >
                  <Icon name="verified" aria-hidden="true" />官方
                </span>
                <span
                  v-if="item.installed"
                  class="store-badge store-badge--installed type-label-medium"
                >
                  <Icon name="check" aria-hidden="true" />已安装
                </span>
                <span
                  v-if="item.origin === 'dependency'"
                  class="store-badge store-badge--disabled type-label-medium"
                >
                  <Icon name="account_tree" aria-hidden="true" />依赖
                </span>
                <span
                  v-else-if="item.action === 'adopt'"
                  class="store-badge store-badge--disabled type-label-medium"
                >
                  <Icon name="info" aria-hidden="true" />未配置
                </span>
                <span
                  v-else-if="item.action === 'open'"
                  class="store-badge type-label-medium"
                  :class="
                    item.enabled
                      ? 'store-badge--enabled'
                      : 'store-badge--disabled'
                  "
                >
                  <Icon
                    :name="item.enabled ? 'check_circle' : 'info'"
                    aria-hidden="true"
                  />{{ item.enabled ? "已启用" : "未启用" }}
                </span>
              </div>
              <span class="store-card-icon" aria-hidden="true">
                <Icon :name="item.kind === 'plugin' ? 'extension' : 'cable'" />
              </span>
            </header>
            <p
              v-if="item.description"
              class="store-description type-body-medium"
            >
              {{ item.description }}
            </p>
            <dl
              v-if="
                item.version || item.author || formatUpdated(item.updated_at)
              "
              class="store-meta type-label-medium"
            >
              <div v-if="item.version">
                <dt class="visually-hidden">版本</dt>
                <dd>v{{ item.version }}</dd>
              </div>
              <div v-if="item.author">
                <dt class="visually-hidden">作者</dt>
                <dd>{{ item.author }}</dd>
              </div>
              <div v-if="formatUpdated(item.updated_at)">
                <dt>更新</dt>
                <dd>
                  <time :datetime="item.updated_at ?? undefined">{{
                    formatUpdated(item.updated_at)
                  }}</time>
                </dd>
              </div>
            </dl>
            <footer
              class="store-card-footer"
              v-if="
                item.tags.length ||
                !['dependency', 'none'].includes(item.action)
              "
            >
              <ChipSet v-if="item.tags.length" label="标签">
                <Chip v-for="tag in item.tags.slice(0, 2)" :key="tag">{{
                  tag
                }}</Chip>
              </ChipSet>
              <Button
                v-if="item.action === 'open'"
                class="store-card-action"
                variant="text"
                :href="`#${installedPathFor(item)}`"
                :aria-label="`打开 ${friendlyName(item.name)}`"
                >打开</Button
              >
              <Button
                v-else-if="item.action === 'adopt'"
                class="store-card-action"
                variant="outlined"
                :aria-label="`登记 ${friendlyName(item.name)}`"
                @click="openItem(item)"
                >登记入口</Button
              >
              <Button
                v-else-if="item.action === 'install'"
                class="store-card-action"
                variant="filled-tonal"
                :aria-label="`安装 ${friendlyName(item.name)}`"
                @click="openItem(item)"
                >安装</Button
              >
            </footer>
          </article>
        </template>
      </Card>
    </div>

    <div v-else-if="result" class="store-empty">
      <Heading :level="2" variant="title" size="large">
        {{ query ? "没有匹配的结果" : "商店暂时没有可用内容" }}
      </Heading>
      <p class="type-body-medium color-on-surface-variant">
        {{
          query
            ? `没有找到与“${query}”匹配的${label}。`
            : "稍后重试，或检查扩展索引缓存。"
        }}
      </p>
      <Button
        v-if="query"
        variant="outlined"
        @click="
          query = '';
          submitSearch();
        "
        >清除搜索</Button
      >
      <Button
        v-else
        variant="outlined"
        :disabled="loading"
        @click="load({ force: true })"
        >重新读取</Button
      >
    </div>

    <nav
      v-if="items.length && lastPage > 1"
      class="store-pagination store-pagination--bottom"
      aria-label="商店分页"
    >
      <span class="type-body-small color-on-surface-variant"
        >第 {{ page }} / {{ lastPage }} 页</span
      >
      <div class="store-pagination-actions">
        <Button
          variant="text"
          :disabled="page === 1"
          @click="choosePage(page - 1)"
          >上一页</Button
        >
        <Button
          variant="text"
          :disabled="page === lastPage"
          @click="choosePage(page + 1)"
          >下一页</Button
        >
      </div>
    </nav>

    <Dialog
      v-model:open="detailOpen"
      :title="selected ? friendlyName(selected.name) : `安装${label}`"
      :dismiss-on-escape="!busy"
      :dismiss-on-click-outside="!busy"
    >
      <div v-if="selected" class="content-flow store-detail">
        <div class="store-detail-badges">
          <span
            v-if="selected.official"
            class="store-badge store-badge--official type-label-medium"
          >
            <Icon name="verified" aria-hidden="true" />官方
          </span>
          <span
            v-if="selected.installed"
            class="store-badge store-badge--installed type-label-medium"
          >
            <Icon name="check" aria-hidden="true" />已安装
          </span>
          <span
            v-if="selected.origin === 'dependency'"
            class="store-badge store-badge--disabled type-label-medium"
          >
            <Icon name="account_tree" aria-hidden="true" />依赖
          </span>
          <span
            v-else-if="selected.action === 'adopt'"
            class="store-badge store-badge--disabled type-label-medium"
          >
            <Icon name="info" aria-hidden="true" />未配置
          </span>
          <span
            v-else-if="selected.action === 'open'"
            class="store-badge type-label-medium"
            :class="
              selected.enabled
                ? 'store-badge--enabled'
                : 'store-badge--disabled'
            "
          >
            <Icon
              :name="selected.enabled ? 'check_circle' : 'info'"
              aria-hidden="true"
            />{{ selected.enabled ? "已启用" : "未启用" }}
          </span>
        </div>
        <p v-if="selected.description" class="type-body-medium preserved-text">
          {{ selected.description }}
        </p>
        <dl class="module-facts type-body-medium">
          <div v-if="selected.version">
            <dt>版本</dt>
            <dd>v{{ selected.version }}</dd>
          </div>
          <div v-if="selected.action === 'install'">
            <dt>来源</dt>
            <dd>包索引</dd>
          </div>
          <div v-if="selected.author">
            <dt>作者</dt>
            <dd>{{ selected.author }}</dd>
          </div>
          <div v-if="selected.installed">
            <dt>安装</dt>
            <dd>已安装</dd>
          </div>
          <div v-if="selected.action === 'open'">
            <dt>启用</dt>
            <dd>
              {{
                selected.enabled
                  ? selected.runtime === "loaded"
                    ? "已启用，已加载"
                    : "已启用，待加载"
                  : "未启用"
              }}
            </dd>
          </div>
          <div v-else-if="selected.action === 'adopt'">
            <dt>启用</dt>
            <dd>未配置，可在登记后启用</dd>
          </div>
          <div v-if="selected.updated_at">
            <dt>更新时间</dt>
            <dd>{{ formatUpdated(selected.updated_at) }}</dd>
          </div>
          <div>
            <dt>所属包</dt>
            <dd class="preserved-text">{{ selected.id }}</dd>
          </div>
          <div v-if="selected.tags.length">
            <dt>标签</dt>
            <dd>{{ selected.tags.join("、") }}</dd>
          </div>
          <div v-if="selected.supported_adapters?.length">
            <dt>支持适配器</dt>
            <dd class="preserved-text">
              {{ selected.supported_adapters.join("、") }}
            </dd>
          </div>
        </dl>
        <FormField
          v-if="variantOptions.length > 1"
          label="协议"
          float-label="always"
          width="100%"
        >
          <Select v-model="variant" :options="variantOptions" />
        </FormField>
        <fieldset v-if="availableExtras.length" class="field-group">
          <legend class="type-title-small">可选功能</legend>
          <Checkbox
            v-for="name in availableExtras"
            :key="name"
            :model-value="extras.includes(name)"
            :disabled="busy"
            :label="friendlyName(name)"
            @update:model-value="toggleExtra(name, $event)"
          />
        </fieldset>
        <InlineMessage
          v-if="selected.action === 'adopt'"
          tone="info"
          title="此包随应用安装"
        >
          登记入口只写入加载配置，不安装、更新或卸载应用环境中的包。重启应用后加载。
        </InlineMessage>
        <InlineMessage v-if="error" tone="error" announcement="polite">{{
          error
        }}</InlineMessage>
        <Button
          v-if="selected.homepage"
          variant="text"
          :href="selected.homepage"
          target="_blank"
          rel="noreferrer"
          >项目主页</Button
        >
      </div>
      <template #actions>
        <Button variant="text" :disabled="busy" @click="detailOpen = false"
          >取消</Button
        >
        <Button
          v-if="selected?.action === 'adopt'"
          variant="filled"
          :disabled="busy"
          @click="adopt"
          >{{ busy ? "正在登记…" : "登记入口" }}</Button
        >
        <Button
          v-else-if="selected?.action === 'install'"
          variant="filled"
          :disabled="busy || !selected"
          @click="install"
          >{{ busy ? "正在安装…" : `安装${label}` }}</Button
        >
      </template>
    </Dialog>
  </section>
</template>

<style scoped>
.store-page {
  inline-size: 100%;
  max-inline-size: 80rem;
  margin-inline: auto;
}
.store-masthead {
  display: grid;
  gap: var(--md-sys-spacing-16);
}
.store-heading {
  display: flex;
  flex-wrap: wrap;
  align-items: end;
  justify-content: space-between;
  gap: var(--md-sys-spacing-16);
}
.store-controls {
  display: flex;
  flex-wrap: wrap;
  align-items: start;
  gap: var(--md-sys-spacing-12);
}
.store-sort {
  min-inline-size: 11rem;
}
.store-search {
  max-inline-size: 48rem;
}
.store-pagination {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: center;
  gap: var(--md-sys-spacing-4);
}
.store-pagination--bottom {
  justify-content: space-between;
  padding-block-start: var(--md-sys-spacing-8);
}
.store-pagination-actions {
  display: flex;
  gap: var(--md-sys-spacing-8);
}
.store-ellipsis {
  color: var(--md-sys-color-on-surface-variant);
  padding-inline: var(--md-sys-spacing-4);
}
.store-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(100%, 20rem), 1fr));
  gap: var(--md-sys-spacing-16);
}
.store-card {
  --yam3x-card-padding: var(--md-sys-spacing-12);
  block-size: 100%;
}
.store-card-main {
  display: flex;
  flex-direction: column;
  gap: var(--md-sys-spacing-8);
  block-size: 100%;
}
.store-card-head {
  display: flex;
  align-items: flex-start;
  gap: var(--md-sys-spacing-8);
  min-inline-size: 0;
}
.store-card-icon {
  display: grid;
  flex: none;
  place-items: center;
  inline-size: var(--md-sys-spacing-32);
  block-size: var(--md-sys-spacing-32);
  border-radius: var(--md-sys-shape-corner-medium);
  background: var(--md-sys-color-surface-container-high);
  color: var(--md-sys-color-on-surface-variant);
}
.store-card-title-wrap {
  display: flex;
  flex: 1 1 auto;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--md-sys-spacing-4) var(--md-sys-spacing-8);
  min-inline-size: 0;
  min-block-size: var(--md-sys-spacing-32);
}
.store-card-title {
  min-inline-size: 0;
  overflow-wrap: anywhere;
}
.store-description {
  margin: 0;
  overflow-wrap: anywhere;
  color: var(--md-sys-color-on-surface-variant);
}
.store-meta {
  display: flex;
  flex-wrap: wrap;
  gap: var(--md-sys-spacing-4) var(--md-sys-spacing-12);
  margin: 0;
  color: var(--md-sys-color-on-surface-variant);
}
.store-meta > div {
  display: flex;
  gap: var(--md-sys-spacing-4);
  min-inline-size: 0;
}
.store-meta dd {
  margin: 0;
  min-inline-size: 0;
  overflow-wrap: anywhere;
}
.store-card-footer {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--md-sys-spacing-4) var(--md-sys-spacing-8);
  margin-block-start: auto;
}
.store-card-action {
  margin-inline-start: auto;
}
.store-badge {
  display: inline-flex;
  flex: none;
  align-items: center;
  gap: var(--md-sys-spacing-4);
  padding: 2px var(--md-sys-spacing-8);
  border-radius: var(--md-sys-shape-corner-small);
  white-space: nowrap;
}
.store-badge--official {
  background: var(--md-sys-color-secondary-container);
  color: var(--md-sys-color-on-secondary-container);
}
.store-badge--installed {
  background: var(--md-sys-color-surface-container-high);
  color: var(--md-sys-color-on-surface-variant);
}
.store-badge--enabled {
  background: var(--md-sys-color-tertiary-container);
  color: var(--md-sys-color-on-tertiary-container);
}
.store-badge--disabled {
  background: var(--md-sys-color-surface-container-highest);
  color: var(--md-sys-color-on-surface-variant);
}
.store-badge > :deep(.yam3x-icon) {
  font-size: 16px;
}
.store-skeleton {
  min-block-size: 10rem;
}
.store-skeleton-head {
  display: flex;
  align-items: center;
  gap: var(--md-sys-spacing-12);
}
.store-skeleton-icon {
  inline-size: 40px;
  block-size: 40px;
  border-radius: var(--md-sys-shape-corner-medium);
  background: var(--md-sys-color-surface-container-high);
}
.store-skeleton-line {
  display: block;
  block-size: 0.8em;
  margin-block-start: var(--md-sys-spacing-12);
  border-radius: var(--md-sys-shape-corner-extra-small);
  background: var(--md-sys-color-surface-container-high);
}
.store-skeleton-line--title {
  inline-size: 60%;
}
.store-skeleton-line--short {
  inline-size: 40%;
}
.store-empty {
  display: grid;
  justify-items: start;
  gap: var(--md-sys-spacing-12);
  padding-block: var(--md-sys-spacing-32);
}
.store-detail-badges {
  display: flex;
  flex-wrap: wrap;
  gap: var(--md-sys-spacing-8);
}
</style>
