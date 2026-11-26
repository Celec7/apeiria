<script setup lang="ts">
import { computed, nextTick, ref } from "vue";
import { FormField } from "@/components/yam3x/form-field";
import { Chip } from "@/components/yam3x/chips";
import { Select } from "@/components/yam3x/select";
import { Option } from "@/components/yam3x/option";
import { Checkbox } from "@/components/yam3x/checkbox";
import { Button } from "@/components/yam3x/button";
import { IconButton } from "@/components/yam3x/icon-button";
import { Icon } from "@/components/yam3x/icon";
import { Menu, type MenuItem } from "@/components/yam3x/menu";
import { InlineMessage } from "@/components/yam3x/inline-message";
import { List, ExpandableListItem } from "@/components/yam3x/list";
import { Dialog } from "@/components/yam3x/dialog";
import FieldDescription from "./FieldDescription.vue";
import FieldSupporting from "./FieldSupporting.vue";
import { descriptionSummary } from "./markdown";
import JsonValue from "./JsonValue.vue";
import {
  blank,
  kind,
  inputSchema,
  scalar,
  object,
  resolve,
  type Schema,
  type Value,
} from "./schema";
const props = withDefaults(
  defineProps<{
    schema: Schema;
    root: Schema;
    value?: Value;
    label: string;
    path: string;
    depth?: number;
    allowUnset?: boolean;
    disabled?: boolean;
    issues?: Record<string, string>;
    draftErrors?: Record<string, string>;
    hiddenProperties?: string[];
    visibleProperties?: string[];
  }>(),
  {
    depth: 0,
    allowUnset: true,
    value: undefined,
    hiddenProperties: () => [],
    visibleProperties: () => [],
  },
);
const emit = defineEmits<{
  change: [value: Value | undefined];
  invalid: [path: string, message: string];
}>();
const native = computed(() => resolve(props.schema, props.root));
const branches = computed(() => native.value.anyOf || native.value.oneOf);
const nullable = computed(
  () =>
    native.value.type === "null" ||
    (Array.isArray(native.value.type) && native.value.type.includes("null")) ||
    branches.value?.some(
      (branch) => resolve(branch, props.root).type === "null",
    ),
);
const schema = computed(() => inputSchema(props.schema, props.root));
const type = computed(() => kind(schema.value, props.value));
const group = computed(
  () =>
    !raw.value &&
    props.value !== null &&
    ["object", "array"].includes(type.value),
);
const raw = computed(
  () =>
    props.depth >= 8 ||
    !!schema.value.anyOf ||
    !!schema.value.oneOf ||
    !!schema.value.allOf ||
    Array.isArray(schema.value.type) ||
    type.value === "unknown" ||
    !!schema.value.$ref,
);
const commandPrefixes = computed(
  () =>
    props.path === "/command_start" && schema.value.title === "Command Start",
);
const label = computed(() =>
  commandPrefixes.value
    ? "命令前缀"
    : type.value === "object"
      ? props.label
      : schema.value.title || props.label,
);
const stored = computed(() => props.value !== undefined);
const defaultValue = computed(() =>
  Object.hasOwn(native.value, "default")
    ? native.value.default
    : schema.value.default,
);
const display = computed(() =>
  stored.value ? props.value : defaultValue.value,
);
const description = computed(() => schema.value.description || "");
const descriptionOpen = ref(false);
let menuTrigger: HTMLElement | undefined;
const hint = computed(() => descriptionSummary(description.value));
const defaultStatus = computed(() =>
  stored.value || !props.path
    ? undefined
    : display.value === undefined
      ? "未设置"
      : "默认值",
);
const defaultPreview = computed(() => {
  const value = defaultValue.value;
  if (value === undefined) return undefined;
  if (schema.value.writeOnly || schema.value.format === "password")
    return "已隐藏";
  if (value === null) return "空值";
  if (value === "") return "空字符串";
  if (Array.isArray(value) && value.length === 0) return "空列表";
  if (object(value) && Object.keys(value).length === 0) return "空对象";
  if (typeof value === "boolean") return value ? "开启" : "关闭";
  return typeof value === "string" ? value : JSON.stringify(value);
});
const hasDefault = computed(() => defaultValue.value !== undefined);
const canRestore = computed(
  () => props.allowUnset && stored.value && hasDefault.value,
);
const defaultPlaceholder = computed(() => {
  if (stored.value) return undefined;
  return defaultPreview.value === undefined
    ? "未设置"
    : `默认：${defaultPreview.value}`;
});
const children = computed(() => {
  const fields = schema.value.properties || {};
  const values = object(props.value) ? props.value : {};
  return Array.from(new Set([...Object.keys(fields), ...Object.keys(values)]))
    .filter(
      (key) =>
        props.path ||
        (!props.hiddenProperties.includes(key) &&
          (!props.visibleProperties.length ||
            props.visibleProperties.includes(key))),
    )
    .map((key) => ({
      key,
      schema: Object.hasOwn(fields, key)
        ? fields[key]!
        : typeof schema.value.additionalProperties === "object"
          ? schema.value.additionalProperties
          : {},
    }));
});
const map = computed(
  () =>
    schema.value.additionalProperties !== false &&
    (schema.value.additionalProperties !== undefined ||
      !schema.value.properties),
);
function ownValue(value: Value | undefined, key: string): Value | undefined {
  return object(value) && Object.hasOwn(value, key) ? value[key] : undefined;
}
function childPath(key: string) {
  return `${props.path}/${key.replace(/~/g, "~0").replace(/\//g, "~1")}`;
}
const collectionBlocked = computed(() =>
  Object.keys(props.draftErrors || {}).some(
    (key) => key === props.path || key.startsWith(props.path + "/"),
  ),
);
const arrayVersion = ref(0);
const opened = ref<Set<number>>(new Set());
const inlineItems = computed(() =>
  scalar(schema.value.items || {}, props.root),
);
const renderedItems = computed<Value[]>(() =>
  Array.isArray(props.value)
    ? props.value
    : Array.isArray(display.value)
      ? display.value
      : [],
);
const listDefault = computed(() => {
  const value = defaultValue.value;
  return group.value &&
    type.value === "array" &&
    Array.isArray(value) &&
    (inlineItems.value || value.length === 0)
    ? value
    : undefined;
});
const emptyList = computed(() => (commandPrefixes.value ? "无前缀" : "空列表"));
const arrayGroup = ref<HTMLFieldSetElement>();
const hiddenDefaultItems = computed(() => {
  const items = inputSchema(schema.value.items || {}, props.root);
  return (
    schema.value.writeOnly ||
    schema.value.format === "password" ||
    items.writeOnly ||
    items.format === "password"
  );
});
async function focusArrayItem(index: number) {
  await nextTick();
  const group = arrayGroup.value;
  const row = group?.querySelectorAll(":scope > .collection-row")[index];
  (
    row?.querySelector<HTMLElement>(
      'input:not([type="hidden"]), button[role="combobox"]',
    ) || group?.querySelector<HTMLElement>("[data-list-action]")
  )?.focus();
}
function listPreview(value: Value) {
  if (hiddenDefaultItems.value) return "已隐藏";
  if (value === null) return "空值";
  if (value === "") return "空字符串";
  if (typeof value === "string" && !value.trim()) return JSON.stringify(value);
  if (typeof value === "boolean") return value ? "开启" : "关闭";
  return typeof value === "string" || typeof value === "number"
    ? String(value)
    : "复合值";
}
function itemOpen(index: number, value: boolean) {
  const next = new Set(opened.value);
  if (value) next.add(index);
  else next.delete(index);
  opened.value = next;
}
function itemInvalid(index: number) {
  const path = `${props.path}/${index}`;
  return Object.keys({ ...props.issues, ...props.draftErrors }).some(
    (key) => key === path || key.startsWith(path + "/"),
  );
}
function arrayBase(): Value[] {
  const source = Array.isArray(props.value)
    ? props.value
    : Array.isArray(display.value)
      ? display.value
      : [];
  return JSON.parse(JSON.stringify(source));
}
function addItem() {
  const values = arrayBase();
  itemOpen(values.length, true);
  emit("change", [
    ...values,
    blank(resolve(schema.value.items || {}, props.root)),
  ]);
  if (inlineItems.value) void focusArrayItem(values.length);
}
function useDefault() {
  if (display.value === undefined) return;
  arrayVersion.value++;
  opened.value = new Set();
  emit("change", JSON.parse(JSON.stringify(display.value)));
}
function restoreFieldDefault() {
  emit("invalid", props.path, "");
  emit("change", undefined);
}
function customizeArray() {
  useDefault();
  void focusArrayItem(0);
}
function restoreArrayDefault() {
  opened.value = new Set();
  emit("invalid", props.path, "");
  emit("change", undefined);
  void focusArrayItem(0);
}
const newKey = ref("");
const keyError = ref("");
const menu = computed<MenuItem[]>(() => [
  ...(description.value ? [{ value: "description", label: "查看说明" }] : []),
  ...(props.allowUnset && !listDefault.value
    ? [
        {
          value: "unset",
          label: "移除显式值，使用默认",
          disabled: !stored.value,
        },
      ]
    : []),
  ...(nullable.value
    ? [
        {
          value: "null",
          label: "设为空值 null",
          disabled: props.value === null,
        },
      ]
    : []),
  ...(props.value === null && type.value !== "null"
    ? [{ value: "edit", label: "设置值" }]
    : []),
]);
async function action(item: MenuItem) {
  if (item.value === "description") {
    await nextTick();
    if (menuTrigger?.isConnected) menuTrigger.focus();
    descriptionOpen.value = true;
    return;
  }
  const { default: _default, ...shape } = schema.value;
  emit("invalid", props.path, "");
  emit(
    "change",
    item.value === "unset"
      ? undefined
      : item.value === "null"
        ? null
        : blank(shape),
  );
}
function child(key: string, value: Value | undefined) {
  const entries = Object.entries(object(props.value) ? props.value : {}).filter(
    ([name]) => name !== key,
  );
  if (value !== undefined) entries.push([key, value]);
  emit("change", Object.fromEntries(entries));
}
function addKey() {
  if (!newKey.value.trim()) {
    keyError.value = "请输入键名";
    return;
  }
  if (object(props.value) && Object.hasOwn(props.value, newKey.value)) {
    keyError.value = "这个键已存在";
    return;
  }
  const key = newKey.value;
  child(
    key,
    blank(
      typeof schema.value.additionalProperties === "object"
        ? resolve(schema.value.additionalProperties, props.root)
        : {},
    ),
  );
  newKey.value = "";
  keyError.value = "";
}
function item(index: number, value: Value | undefined) {
  const values = arrayBase();
  if (value === undefined) {
    values.splice(index, 1);
    arrayVersion.value++;
    opened.value = new Set();
  } else values[index] = value;
  emit("change", values);
  if (value === undefined && inlineItems.value)
    void focusArrayItem(Math.min(index, values.length - 1));
}
function number(event: Event) {
  const source = (event.target as HTMLInputElement).value;
  const value = Number(source);
  emit(
    "change",
    source.trim() &&
      Number.isFinite(value) &&
      (!Number.isInteger(value) || Number.isSafeInteger(value))
      ? value
      : source,
  );
}
</script>
<template>
  <div class="configuration-field" :data-field-path="path || undefined">
    <div
      class="field-control-row"
      :class="{
        'group-control': group,
        'outlined-control':
          raw ||
          (!group && value !== null && (schema.enum || type !== 'boolean')),
      }"
    >
      <div class="field-control">
        <JsonValue
          v-if="raw"
          :value="value"
          :label="label"
          :hint="hint || defaultStatus"
          :disabled="disabled"
          @change="emit('change', $event)"
          @invalid="emit('invalid', path, $event)"
        >
          <template v-if="hint || defaultStatus" #hint>
            <FieldSupporting
              :hint="hint"
              :status="defaultStatus"
              :value="defaultPreview"
            />
          </template>
        </JsonValue>
        <div v-else-if="value === null" class="content-flow-small">
          <p class="type-title-medium">{{ label }}</p>
          <p class="type-body-medium">空值 null</p>
        </div>
        <fieldset
          v-else-if="type === 'object'"
          class="field-group content-flow"
        >
          <legend v-if="path" class="type-title-medium">
            {{ label }}
          </legend>
          <FieldSupporting
            v-if="path"
            :hint="hint"
            :status="defaultStatus"
            :value="defaultPreview"
          />
          <SchemaField
            v-for="field in children"
            :key="field.key"
            :schema="field.schema"
            :root="root"
            :value="ownValue(value, field.key)"
            :label="field.key"
            :path="childPath(field.key)"
            :depth="depth + 1"
            :disabled="disabled"
            :issues="issues"
            :draft-errors="draftErrors"
            @change="child(field.key, $event)"
            @invalid="(path, message) => emit('invalid', path, message)"
          />
          <div v-if="!stored && object(display)">
            <Button
              variant="text"
              :disabled="disabled || collectionBlocked"
              @click="useDefault"
              >填入默认</Button
            >
          </div>
          <form v-if="map" class="filter-row" @submit.prevent="addKey">
            <FormField float-label="always" label="新键名" :error="keyError"
              ><input
                v-model="newKey"
                name="new-key"
                autocomplete="off"
                autocapitalize="none"
                spellcheck="false"
                :disabled="disabled"
            /></FormField>
            <Button variant="text" type="submit" :disabled="disabled"
              >添加条目</Button
            >
          </form>
        </fieldset>
        <fieldset
          v-else-if="type === 'array'"
          ref="arrayGroup"
          class="field-group content-flow-small"
        >
          <legend v-if="path" class="type-title-medium">
            <span class="array-heading">
              {{ label }}
              <Chip v-if="listDefault">{{ stored ? "自定义" : "默认" }}</Chip>
            </span>
          </legend>
          <div
            v-if="listDefault && !stored && !inlineItems"
            class="array-default-summary"
          >
            <List
              v-if="listDefault.length"
              class="array-default-values"
              :aria-label="`${label}当前值`"
            >
              <li v-for="(entry, index) in listDefault" :key="index">
                <code class="preserved-text">{{ listPreview(entry) }}</code>
              </li>
            </List>
            <p v-else class="type-body-medium">{{ emptyList }}</p>
            <Button
              variant="text"
              data-list-action
              :disabled="disabled || collectionBlocked"
              @click="customizeArray"
              >修改</Button
            >
          </div>
          <FieldSupporting
            v-else-if="!listDefault"
            :hint="hint"
            :status="defaultStatus"
            :value="defaultPreview"
          />
          <p
            v-if="!renderedItems.length && (inlineItems || stored)"
            class="type-body-medium"
          >
            {{ emptyList }}
          </p>
          <template v-if="inlineItems">
            <div
              v-for="(entry, index) in renderedItems"
              :key="`${arrayVersion}/${index}`"
              class="collection-row"
            >
              <SchemaField
                :schema="schema.items || {}"
                :root="root"
                :value="entry"
                :label="`${label} 第 ${index + 1} 项`"
                :allow-unset="false"
                :path="`${path}/${index}`"
                :depth="depth + 1"
                :disabled="disabled"
                :issues="issues"
                :draft-errors="draftErrors"
                @change="item(index, $event)"
                @invalid="(path, message) => emit('invalid', path, message)"
              />
              <IconButton
                variant="standard"
                :aria-label="`移除${label}第 ${index + 1} 项`"
                :disabled="disabled || collectionBlocked"
                @click="item(index, undefined)"
                ><Icon name="remove_circle_outline"
              /></IconButton>
            </div>
          </template>
          <List
            v-else-if="Array.isArray(value) && value.length"
            :aria-label="`${label}项目`"
          >
            <ExpandableListItem
              v-for="(entry, index) in Array.isArray(value) ? value : []"
              :key="`${arrayVersion}/${index}`"
              :open="opened.has(index)"
              @update:open="itemOpen(index, $event)"
            >
              第 {{ index + 1 }} 项
              <template v-if="itemInvalid(index)" #supporting-text
                >此项有未完成或不符合要求的编辑</template
              >
              <template #items
                ><div role="listitem" class="rule-fields">
                  <SchemaField
                    :schema="schema.items || {}"
                    :root="root"
                    :value="entry"
                    :label="`${label} 第 ${index + 1} 项`"
                    :allow-unset="false"
                    :path="`${path}/${index}`"
                    :depth="depth + 1"
                    :disabled="disabled"
                    :issues="issues"
                    :draft-errors="draftErrors"
                    @change="item(index, $event)"
                    @invalid="(path, message) => emit('invalid', path, message)"
                  />
                  <Button
                    variant="text"
                    :disabled="disabled || collectionBlocked"
                    @click="item(index, undefined)"
                    >移除此项</Button
                  >
                </div></template
              >
            </ExpandableListItem>
          </List>
          <div v-if="!listDefault || stored || inlineItems" class="filter-row">
            <Button
              variant="text"
              data-list-action
              :disabled="disabled || collectionBlocked"
              @click="addItem"
              >添加项目</Button
            >
            <Button
              v-if="!listDefault && !stored && Array.isArray(display)"
              variant="text"
              :disabled="disabled || collectionBlocked"
              @click="useDefault"
              >填入默认</Button
            >
            <Button
              v-if="listDefault && stored && allowUnset"
              variant="text"
              :disabled="disabled"
              @click="restoreArrayDefault"
              >恢复默认</Button
            >
          </div>
        </fieldset>
        <FormField
          float-label="always"
          v-else-if="schema.enum"
          :label="label"
          width="100%"
          :hint="hint"
          :error="issues?.[path]"
        >
          <Select
            :model-value="
              value === undefined ? '__unset' : JSON.stringify(value)
            "
            :disabled="disabled"
            @update:model-value="
              emit(
                'change',
                $event === '__unset' ? undefined : JSON.parse(String($event)),
              )
            "
          >
            <Option
              v-if="allowUnset"
              value="__unset"
              :label="defaultPreview ? `默认：${defaultPreview}` : '未设置'"
            /><Option
              v-for="entry in schema.enum"
              :key="JSON.stringify(entry)"
              :value="JSON.stringify(entry)"
              :label="String(entry)"
            />
          </Select>
        </FormField>
        <div v-else-if="type === 'boolean'">
          <Checkbox
            :label="label"
            :description="hint"
            :model-value="display === true"
            :disabled="disabled"
            :invalid="!!issues?.[path]"
            @update:model-value="emit('change', $event)"
          />
          <Button
            v-if="canRestore"
            variant="text"
            size="small"
            :disabled="disabled"
            @click="restoreFieldDefault"
            >恢复默认</Button
          >
        </div>
        <FormField
          float-label="always"
          v-else
          :label="label"
          width="100%"
          :hint="hint"
          :error="issues?.[path]"
        >
          <input
            v-if="type === 'number' || type === 'integer'"
            :value="value ?? ''"
            :placeholder="defaultPlaceholder"
            :name="path || 'value'"
            inputmode="decimal"
            autocomplete="off"
            :disabled="disabled"
            @input="number"
          />
          <input
            v-else
            :value="value ?? ''"
            :placeholder="defaultPlaceholder"
            :name="path || 'value'"
            :type="
              schema.writeOnly || schema.format === 'password'
                ? 'password'
                : 'text'
            "
            autocomplete="off"
            autocapitalize="none"
            spellcheck="false"
            :disabled="disabled"
            @input="emit('change', ($event.target as HTMLInputElement).value)"
          />
          <template v-if="hint || canRestore" #hint>
            <FieldSupporting v-if="hint" :hint="hint" />
            <Button
              v-if="canRestore"
              variant="text"
              size="small"
              :disabled="disabled"
              @click="restoreFieldDefault"
              >恢复默认</Button
            >
          </template>
        </FormField>
      </div>
      <div v-if="path && menu.length" class="field-menu">
        <Menu :items="menu" :label="`${label}的值`" @select="action"
          ><template #trigger="{ triggerProps }"
            ><IconButton
              v-bind="triggerProps"
              @click.capture="menuTrigger = $event.currentTarget as HTMLElement"
              variant="standard"
              :aria-label="`${label}的值选项`"
              :disabled="disabled"
              ><Icon name="more_vert" /></IconButton></template
        ></Menu>
      </div>
    </div>
    <Dialog
      v-if="description"
      v-model:open="descriptionOpen"
      :title="`${label}说明`"
      ><FieldDescription :source="description" /><template #actions
        ><Button variant="text" @click="descriptionOpen = false"
          >关闭</Button
        ></template
      ></Dialog
    >
    <InlineMessage
      v-if="
        issues?.[path] &&
        (type === 'object' ||
          type === 'array' ||
          raw ||
          value === null ||
          type === 'boolean')
      "
      tone="error"
      announcement="polite"
      >{{ issues[path] }}</InlineMessage
    >
  </div>
</template>
<style scoped>
.array-heading {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--md-sys-spacing-8);
}
.array-default-summary {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--md-sys-spacing-16);
}
.array-default-values {
  inline-size: auto;
}
.configuration-field:focus-visible {
  outline: 2px solid var(--md-sys-color-primary);
  outline-offset: 4px;
}
.outlined-control > .field-menu {
  display: grid;
  place-items: center;
  min-block-size: max(
    var(--md-sys-spacing-48),
    calc(var(--md-sys-spacing-56) * var(--md-sys-density-container-scale, 1))
  );
}
</style>
