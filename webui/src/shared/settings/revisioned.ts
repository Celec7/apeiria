import {
  computed,
  onScopeDispose,
  ref,
  shallowRef,
  toRaw,
  type ComputedRef,
  type Ref,
  type ShallowRef,
} from "vue";
import { REVISION_CONFLICT_MESSAGE, isUnconfirmedWrite } from "@/shared/http";
import { messageOf } from "@/shared/lib/errors";
import { useRevisionDraft } from "@/shared/revision";

/** User-visible outcomes for one revision-bound editor. */
export interface RevisionedMessages {
  save?: string;
  reconciled?: string;
  adopted?: string;
  rebased?: string;
  discarded?: string;
  unconfirmed?: string;
  readError?: string;
  saveError?: string;
}

/** Describe the read/write boundary and draft checks of one editor. */
export interface RevisionedWriteOptions<TView> {
  read(signal: AbortSignal): Promise<TView>;
  save(expectedRevision: string, signal: AbortSignal): Promise<TView>;
  dirty(): boolean;
  canSave(): boolean;
  beforeSave?(): boolean;
  equal(view: TView): boolean;
  revision(view: TView): string;
  saveNotice?(view: TView): string;
  onAdopted?(view: TView): void;
  onRebased?(view: TView): void;
  onDiscard?(view: TView): void;
  onError?(failure: unknown): void;
  messages?: RevisionedMessages;
}

/** Own the revision, conflict and reconciliation lifecycle of one editor. */
export interface RevisionedWrite<TView> {
  baseline: ShallowRef<TView | undefined>;
  loading: Ref<boolean>;
  busy: Ref<boolean>;
  error: Ref<string>;
  notice: Ref<string>;
  blocked: Ref<boolean>;
  observed: Ref<TView | undefined>;
  canSave: ComputedRef<boolean>;
  canDiscard: ComputedRef<boolean>;
  signal: AbortSignal;
  conflict(failure: unknown): boolean;
  adopt(view: TView): void;
  load(): Promise<void>;
  save(force?: boolean): Promise<boolean>;
  reconcile(): Promise<void>;
  rebase(): void;
  adoptObserved(): void;
  discard(): void;
}

/**
 * Own the revision-bound load/save/conflict path without owning the draft shape.
 *
 * Editors keep their own draft representation and pass draft-specific callbacks;
 * this module keeps 409, unknown-write and reconciliation behavior identical.
 */
export function useRevisionedWrite<TView>(
  options: RevisionedWriteOptions<TView>,
): RevisionedWrite<TView> {
  const baseline = shallowRef<TView>();
  const loading = ref(false);
  const busy = ref(false);
  const error = ref("");
  const notice = ref("");
  const revision = useRevisionDraft<TView>();
  const { blocked, observed } = revision;
  const lifetime = new AbortController();
  let reading: AbortController | undefined;
  let generation = 0;

  const canSave = computed(
    () =>
      !!baseline.value &&
      options.canSave() &&
      options.dirty() &&
      !busy.value &&
      !loading.value &&
      !blocked.value,
  );
  const canDiscard = computed(() => options.dirty() && !busy.value);

  function adopt(view: TView): void {
    const raw = toRaw(view);
    baseline.value = raw;
    revision.reset();
    error.value = "";
    options.onAdopted?.(raw);
  }

  function fail(failure: unknown, fallback: string): void {
    error.value = messageOf(failure, fallback);
    options.onError?.(failure);
  }

  async function load(): Promise<void> {
    reading?.abort();
    const controller = new AbortController();
    reading = controller;
    const token = ++generation;
    loading.value = true;
    error.value = "";
    notice.value = "";
    try {
      const value = await options.read(controller.signal);
      if (!controller.signal.aborted && token === generation) adopt(value);
    } catch (failure) {
      if (!controller.signal.aborted && token === generation)
        fail(failure, options.messages?.readError ?? "设置无法读取");
    } finally {
      if (token === generation) {
        loading.value = false;
        if (reading === controller) reading = undefined;
      }
    }
  }

  async function save(force = false): Promise<boolean> {
    if (!baseline.value || busy.value || loading.value || blocked.value)
      return false;
    if (!options.canSave()) return false;
    if (!force && !options.dirty()) return true;
    if (options.beforeSave && !options.beforeSave()) return false;
    busy.value = true;
    error.value = "";
    notice.value = "";
    try {
      const value = await options.save(
        options.revision(baseline.value),
        lifetime.signal,
      );
      if (lifetime.signal.aborted) return false;
      adopt(value);
      notice.value =
        options.saveNotice?.(value) ?? options.messages?.save ?? "";
      return true;
    } catch (failure) {
      if (lifetime.signal.aborted) return false;
      options.onError?.(failure);
      if (revision.conflict(failure)) {
        error.value = REVISION_CONFLICT_MESSAGE;
      } else {
        error.value = messageOf(
          failure,
          options.messages?.saveError ?? "设置保存结果未确认",
        );
        if (isUnconfirmedWrite(failure)) {
          revision.unconfirmed(failure);
          if (options.messages?.unconfirmed)
            error.value = options.messages.unconfirmed;
        }
      }
      return false;
    } finally {
      if (!lifetime.signal.aborted) busy.value = false;
    }
  }

  async function reconcile(): Promise<void> {
    if (!baseline.value || busy.value || loading.value) return;
    busy.value = true;
    error.value = "";
    notice.value = "";
    try {
      const actual = await options.read(lifetime.signal);
      if (lifetime.signal.aborted) return;
      if (options.equal(actual)) {
        adopt(actual);
        notice.value = options.messages?.reconciled ?? "";
      } else {
        revision.observe(actual);
      }
    } catch (failure) {
      if (!lifetime.signal.aborted)
        fail(failure, options.messages?.readError ?? "设置无法读取");
    } finally {
      if (!lifetime.signal.aborted) busy.value = false;
    }
  }

  function rebase(): void {
    revision.rebase((value) => {
      const raw = toRaw(value);
      baseline.value = raw;
      options.onRebased?.(raw);
      error.value = "";
      notice.value = options.messages?.rebased ?? "";
    });
  }

  function adoptObserved(): void {
    revision.adoptObserved((value) => {
      adopt(value);
      notice.value = options.messages?.adopted ?? "";
    });
  }

  function discard(): void {
    if (!baseline.value) return;
    options.onDiscard?.(baseline.value);
    error.value = "";
    notice.value = options.messages?.discarded ?? "";
    revision.reset();
  }

  onScopeDispose(() => {
    reading?.abort();
    lifetime.abort();
  });

  return {
    baseline,
    loading,
    busy,
    error,
    notice,
    blocked,
    observed,
    canSave,
    canDiscard,
    signal: lifetime.signal,
    conflict: revision.conflict,
    adopt,
    load,
    save,
    reconcile,
    rebase,
    adoptObserved,
    discard,
  };
}
