import {
  computed,
  ref,
  shallowRef,
  type ComputedRef,
  type Ref,
  type ShallowRef,
} from "vue";
import {
  useRevisionedWrite,
  type RevisionedWrite,
} from "@/shared/settings/revisioned";

/** Describe one revision-bound settings owner through its read/write boundary. */
export interface SettingsSessionOptions<TView, TDraft> {
  read(signal: AbortSignal): Promise<TView>;
  save(
    draft: TDraft,
    expectedRevision: string,
    signal: AbortSignal,
  ): Promise<TView>;
  clone(view: TView): TDraft;
  initialDraft?(): TDraft;
  equal(left: TDraft, right: TDraft): boolean;
  revision(view: TView): string;
  saveNotice?(view: TView): string;
  extraDirty?(): boolean;
  onAdopted?(view: TView): void;
  readErrorMessage?: string;
  saveErrorMessage?: string;
}

/** Expose the shared settings lifecycle that catalog and detail consumers use. */
export interface SettingsSession<TView, TDraft> {
  baseline: ShallowRef<TView | undefined>;
  draft: Ref<TDraft | undefined>;
  dirty: ComputedRef<boolean>;
  loading: Ref<boolean>;
  busy: Ref<boolean>;
  error: Ref<string>;
  notice: Ref<string>;
  blocked: Ref<boolean>;
  observed: Ref<TView | undefined>;
  canSave: ComputedRef<boolean>;
  canDiscard: ComputedRef<boolean>;
  load(): Promise<void>;
  save(force?: boolean): Promise<boolean>;
  reconcile(): Promise<void>;
  adoptObserved(): void;
  rebase(): void;
  discard(): void;
}

/**
 * Own one settings draft on top of the shared revision lifecycle.
 *
 * Payload construction and cloning stay with the page; this session coordinates
 * the draft, cleanup and the revision-bound read/save/discard path.
 */
export function useSettingsSession<TView, TDraft>(
  options: SettingsSessionOptions<TView, TDraft>,
): SettingsSession<TView, TDraft> {
  const savedDraft = shallowRef<TDraft>();
  // A generic deep ref widens its getter to UnwrapRef; callers still edit TDraft.
  const draft = ref<TDraft | undefined>(options.initialDraft?.()) as Ref<
    TDraft | undefined
  >;

  const dirty = computed(() => {
    const saved = savedDraft.value;
    const current = draft.value;
    return (
      !!saved &&
      !!current &&
      (!options.equal(current, saved) || !!options.extraDirty?.())
    );
  });

  const write: RevisionedWrite<TView> = useRevisionedWrite<TView>({
    read: options.read,
    save: (expectedRevision, signal) => {
      if (!draft.value) throw new Error("设置草稿尚未建立");
      return options.save(draft.value, expectedRevision, signal);
    },
    dirty: () => dirty.value,
    canSave: () => !!draft.value,
    equal: (view) =>
      !!draft.value && options.equal(draft.value, options.clone(view)),
    revision: options.revision,
    saveNotice: options.saveNotice,
    onAdopted: (view) => {
      savedDraft.value = options.clone(view);
      draft.value = options.clone(view);
      options.onAdopted?.(view);
    },
    onRebased: (view) => {
      savedDraft.value = options.clone(view);
    },
    onDiscard: (view) => {
      draft.value = options.clone(view);
    },
    messages: {
      save: "设置已保存",
      reconciled: "已核对，当前草稿与文件一致。",
      adopted: "已采用读取版本。",
      rebased: "已保留草稿，并以读取版本为基准。",
      discarded: "草稿已恢复为当前已保存的设置。",
      readError: options.readErrorMessage ?? "设置无法读取",
      saveError: options.saveErrorMessage ?? "设置保存结果未确认",
    },
  });

  return {
    baseline: write.baseline,
    draft,
    dirty,
    loading: write.loading,
    busy: write.busy,
    error: write.error,
    notice: write.notice,
    blocked: write.blocked,
    observed: write.observed,
    canSave: write.canSave,
    canDiscard: write.canDiscard,
    load: write.load,
    save: write.save,
    reconcile: write.reconcile,
    adoptObserved: write.adoptObserved,
    rebase: write.rebase,
    discard: write.discard,
  };
}
