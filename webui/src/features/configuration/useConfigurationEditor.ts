import {
  computed,
  nextTick,
  onMounted,
  ref,
  watch,
  type ComputedRef,
  type Ref,
} from "vue";
import { useApplication } from "@/shared/application";
import { useEditor } from "@/shared/drafts";
import { HttpError } from "@/shared/http";
import { focusFirstInvalid } from "@/shared/lib/focus";
import { equal } from "@/shared/lib/equal";
import {
  useRevisionedWrite,
  type RevisionedWrite,
} from "@/shared/settings/revisioned";
import {
  createConfigurationApi,
  type ConfigurationDraft,
  type ConfigurationIssue,
  type ConfigurationSnapshot,
} from "./api";
import { type Schema, type Value } from "./schema";

/** Describe one form or YAML tab exposed by the configuration editor. */
export interface ConfigurationTab {
  value: string;
  label: string;
  disabled?: boolean;
}

/** Expose the configuration editor state that the render-only view consumes. */
export interface ConfigurationEditor {
  whole: ComputedRef<boolean>;
  visibleProperties: ComputedRef<string[]>;
  hiddenProperties: ComputedRef<string[]>;
  noConfiguration: ComputedRef<boolean>;
  title: ComputedRef<string>;
  baseline: Ref<ConfigurationSnapshot | undefined>;
  values: Ref<Record<string, Value>>;
  source: Ref<string>;
  mode: Ref<string>;
  busy: Ref<boolean>;
  error: Ref<string>;
  notice: Ref<string>;
  blocked: Ref<boolean>;
  observed: Ref<ConfigurationSnapshot | undefined>;
  issues: Ref<ConfigurationIssue[]>;
  invalid: Ref<Record<string, string>>;
  version: Ref<number>;
  dirty: ComputedRef<boolean>;
  fieldIssues: ComputedRef<Record<string, string>>;
  formSchema: ComputedRef<Schema>;
  tabs: ComputedRef<ConfigurationTab[]>;
  adopt(snapshot: ConfigurationSnapshot): void;
  load(): Promise<void>;
  check(): Promise<ConfigurationSnapshot | undefined>;
  switchMode(next: string | undefined): Promise<void>;
  save(): Promise<boolean>;
  reconcile(): Promise<void>;
  rebase(): void;
  adoptObserved(): void;
  discard(): void;
  invalidField(path: string, message: string): void;
  focusRequestedField(): Promise<void>;
}

/** Read the configuration target through reactive getters owned by the page. */
export interface ConfigurationEditorOptions {
  section(): string;
  module?(): string | undefined;
  displayName?(): string | undefined;
  visibleProperties?(): string[] | undefined;
  hiddenProperties?(): string[] | undefined;
  focusField?(): string | undefined;
  preserveNavigation?(destination: string): boolean;
}

/**
 * Own the read, draft, validation and revision lifecycle of one configuration target.
 *
 * The page supplies the target and renders the returned state; this editor keeps
 * the existing form/YAML behavior available to both the flat editor and future
 * catalog/detail layouts.
 */
export function useConfigurationEditor(
  options: ConfigurationEditorOptions,
): ConfigurationEditor {
  const app = useApplication();
  const configurationApi = createConfigurationApi(app);
  const values = ref<Record<string, Value>>({});
  const source = ref("");
  const mode = ref("form");
  const issues = ref<ConfigurationIssue[]>([]);
  const invalid = ref<Record<string, string>>({});
  const version = ref(0);
  const checking = ref(false);

  const whole = computed(() => options.section() === "file");
  const visibleProperties = computed(() => options.visibleProperties?.() ?? []);
  const hiddenProperties = computed(
    () =>
      options.hiddenProperties?.() ??
      (options.section() === "apeiria" ? ["models", "harness"] : []),
  );
  const title = computed(() =>
    whole.value
      ? "完整配置文件"
      : options.displayName?.() ||
        options.module?.() ||
        (options.section() === "nonebot" ? "NoneBot" : "Apeiria"),
  );

  function applySnapshot(snapshot: ConfigurationSnapshot) {
    values.value = JSON.parse(JSON.stringify(snapshot.values || {}));
    source.value = snapshot.source;
    invalid.value = {};
    issues.value = [];
    version.value++;
    if (
      whole.value ||
      snapshot.values === null ||
      (["plugins", "adapters"].includes(options.section()) &&
        snapshot.model_available === false)
    )
      mode.value = "yaml";
  }

  function onError(failure: unknown) {
    if (failure instanceof HttpError) {
      const detail = failure.detail as
        { issues?: ConfigurationIssue[] } | undefined;
      issues.value = Array.isArray(detail?.issues) ? detail.issues : [];
    }
    void focusFirstInvalid();
  }

  function body(): ConfigurationDraft {
    return mode.value === "yaml"
      ? { source: source.value }
      : { values: values.value };
  }

  const write: RevisionedWrite<ConfigurationSnapshot> =
    useRevisionedWrite<ConfigurationSnapshot>({
      read: (signal) =>
        configurationApi.read(options.section(), options.module?.(), signal),
      save: async (expectedRevision, signal) => {
        const saved = await configurationApi.save(
          options.section(),
          options.module?.(),
          { ...body(), expected_revision: expectedRevision },
          signal,
        );
        return { ...write.baseline.value!, ...saved };
      },
      dirty: () => dirty.value,
      canSave: () => write.baseline.value?.registered !== false,
      beforeSave: () => {
        if (Object.keys(invalid.value).length) {
          write.error.value = "有未完成的 JSON 编辑，请先修正对应字段。";
          void focusFirstInvalid();
          return false;
        }
        issues.value = [];
        return true;
      },
      equal: (snapshot) =>
        (mode.value === "form" &&
          !Object.keys(invalid.value).length &&
          equal(values.value, snapshot.values)) ||
        (mode.value === "yaml" && source.value === snapshot.source),
      revision: (snapshot) => snapshot.revision,
      saveNotice: () => "已保存，重启后生效",
      onAdopted: applySnapshot,
      onDiscard: applySnapshot,
      onError,
      messages: {
        reconciled: "已核对，重启后生效",
        adopted: "已载入文件版本",
        rebased: "",
        discarded: "",
        unconfirmed: "保存结果待核对",
        readError: "配置操作未完成",
        saveError: "配置操作未完成",
      },
    });

  const baseline = write.baseline;
  const error = write.error;
  const notice = write.notice;
  const blocked = write.blocked;
  const observed = write.observed;
  const busy = computed(
    () => write.busy.value || write.loading.value || checking.value,
  );

  const dirty = computed(
    () =>
      !!baseline.value &&
      (Object.keys(invalid.value).length > 0 ||
        (mode.value === "yaml"
          ? source.value !== baseline.value.source
          : !equal(values.value, baseline.value.values))),
  );

  const noConfiguration = computed(() => {
    const snapshot = baseline.value;
    if (
      whole.value ||
      !["plugins", "adapters"].includes(options.section()) ||
      !options.module?.() ||
      snapshot?.model_available !== false
    )
      return false;
    const values = snapshot.values;
    return values
      ? Object.keys(values).length === 0
      : !snapshot.source.trim() || snapshot.source.trim() === "{}";
  });
  const fieldIssues = computed(() =>
    Object.fromEntries(
      issues.value
        .filter(
          (issue) =>
            issue.target.section === options.section() &&
            issue.target.module === (options.module?.() || null),
        )
        .map((issue) => [
          "/" +
            issue.path
              .map((part) =>
                String(part).replace(/~/g, "~0").replace(/\//g, "~1"),
              )
              .join("/"),
          issue.code === "missing"
            ? "此项为必填项"
            : `不符合配置模型要求（${issue.code}）`,
        ]),
    ),
  );
  const formSchema = computed<Schema>(
    () =>
      baseline.value?.schema || { type: "object", additionalProperties: true },
  );
  const tabs = computed<ConfigurationTab[]>(() =>
    whole.value
      ? [{ value: "yaml", label: "完整 YAML" }]
      : ["plugins", "adapters"].includes(options.section()) &&
          baseline.value?.model_available === false
        ? [{ value: "yaml", label: "模块 YAML" }]
        : [
            {
              value: "form",
              label: "表单",
              disabled: baseline.value?.values === null,
            },
            {
              value: "yaml",
              label:
                options.section() === "apeiria" ? "高级 YAML" : "模块 YAML",
            },
          ],
  );

  async function load() {
    await write.load();
    if (!write.signal.aborted) void focusRequestedField();
  }

  async function check(): Promise<ConfigurationSnapshot | undefined> {
    if (!baseline.value || busy.value || blocked.value) return;
    if (Object.keys(invalid.value).length) {
      error.value = "有未完成的 JSON 编辑，请先修正对应字段。";
      void focusFirstInvalid();
      return;
    }
    checking.value = true;
    error.value = "";
    notice.value = "";
    issues.value = [];
    try {
      const result = await configurationApi.check(
        options.section(),
        options.module?.(),
        {
          ...body(),
          ...(!whole.value
            ? { expected_revision: baseline.value.revision }
            : {}),
        },
        write.signal,
      );
      if (!write.signal.aborted) {
        notice.value = "校验通过";
        return result;
      }
    } catch (failure) {
      if (!write.signal.aborted) {
        error.value =
          failure instanceof Error && failure.message
            ? failure.message
            : "配置操作未完成";
        onError(failure);
        write.conflict(failure);
      }
    } finally {
      if (!write.signal.aborted) checking.value = false;
    }
  }

  async function switchMode(next: string | undefined) {
    if (!next) return;
    if (next === mode.value || !baseline.value || busy.value) return;
    if (!dirty.value) {
      mode.value = next;
      version.value++;
      return;
    }
    const checked = await check();
    if (!checked || (next === "form" && checked.values === null)) return;
    source.value = checked.source;
    values.value = JSON.parse(JSON.stringify(checked.values || {}));
    invalid.value = {};
    mode.value = next;
    version.value++;
  }

  function invalidField(path: string, message: string) {
    const next = { ...invalid.value };
    if (message) next[path] = message;
    else
      for (const key of Object.keys(next)) {
        if (key === path || key.startsWith(path + "/")) delete next[key];
      }
    invalid.value = next;
  }

  useEditor({
    get title() {
      return title.value;
    },
    dirty: () => dirty.value,
    save: write.save,
    discard: write.discard,
    preserveNavigation: options.preserveNavigation,
  });

  async function focusRequestedField() {
    const field = options.focusField?.();
    if (!field) return;
    await nextTick();
    const target = Array.from(
      document.querySelectorAll<HTMLElement>("[data-field-path]"),
    ).find((element) => {
      const path = element.dataset.fieldPath || "";
      return (
        path === field || path === `/${field}` || path.endsWith(`/${field}`)
      );
    });
    if (!target) return;
    const control = target.querySelector<HTMLElement>(
      "input, select, textarea, button, [tabindex]",
    );
    if (control) control.focus({ preventScroll: true });
    else {
      target.tabIndex = -1;
      target.focus({ preventScroll: true });
    }
    target.scrollIntoView?.({
      block: "center",
      behavior: matchMedia("(prefers-reduced-motion: reduce)").matches
        ? "instant"
        : "smooth",
    });
  }

  watch(() => options.focusField?.(), focusRequestedField, { flush: "post" });
  onMounted(load);

  return {
    whole,
    visibleProperties,
    hiddenProperties,
    noConfiguration,
    title,
    baseline,
    values,
    source,
    mode,
    busy,
    error,
    notice,
    blocked,
    observed,
    issues,
    invalid,
    version,
    dirty,
    fieldIssues,
    formSchema,
    tabs,
    adopt: write.adopt,
    load,
    check,
    switchMode,
    save: write.save,
    reconcile: write.reconcile,
    rebase: write.rebase,
    adoptObserved: write.adoptObserved,
    discard: write.discard,
    invalidField,
    focusRequestedField,
  };
}
