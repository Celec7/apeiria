import { ref, type Ref } from "vue";
import { isRevisionConflict, isUnconfirmedWrite } from "./http";

/** State for one revision-guarded draft whose write may have an unknown outcome. */
export interface RevisionDraft<T> {
  blocked: Ref<boolean>;
  observed: Ref<T | undefined>;
  conflict(failure: unknown): boolean;
  unconfirmed(failure: unknown): boolean;
  observe(value: T): void;
  reset(): void;
  rebase(adopt: (value: T) => void): void;
  adoptObserved(adopt: (value: T) => void): void;
}

/** Own the shared conflict, reconciliation and re-base state for an editor. */
export function useRevisionDraft<T>(): RevisionDraft<T> {
  const blocked = ref(false);
  const observed = ref<T>();
  function conflict(failure: unknown): boolean {
    if (isRevisionConflict(failure)) {
      blocked.value = true;
      return true;
    }
    return false;
  }
  function unconfirmed(failure: unknown): boolean {
    if (isUnconfirmedWrite(failure)) {
      blocked.value = true;
      return true;
    }
    return false;
  }
  function observe(value: T): void {
    observed.value = value;
  }
  function reset(): void {
    blocked.value = false;
    observed.value = undefined;
  }
  function rebase(adopt: (value: T) => void): void {
    if (!observed.value) return;
    adopt(observed.value);
    reset();
  }
  function adoptObserved(adopt: (value: T) => void): void {
    if (!observed.value) return;
    adopt(observed.value);
    reset();
  }
  return {
    blocked,
    observed,
    conflict,
    unconfirmed,
    observe,
    reset,
    rebase,
    adoptObserved,
  };
}
