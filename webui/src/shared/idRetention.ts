import { ref, type Ref } from "vue";

/** Persist one immutable operation identifier before its request is submitted. */
export interface IdRetention {
  pending: Ref<string>;
  invalid: Ref<boolean>;
  error: Ref<string>;
  persist(id: string): boolean;
  clear(): boolean;
  reset(): void;
}

/** User-facing persistence messages for one identifier-only workflow. */
export interface IdRetentionMessages {
  load: string;
  store: string;
  clear: string;
}

/** Own one validated identifier in session storage without submitting work. */
export function createIdRetention(
  key: string,
  storage: Storage,
  messages: IdRetentionMessages,
  valid: (value: string) => boolean = (value) => /^[a-f\d]{32}$/.test(value),
): IdRetention {
  const pending = ref("");
  const invalid = ref(false);
  const error = ref("");
  try {
    const value = storage.getItem(key);
    if (value !== null) {
      if (valid(value)) pending.value = value;
      else invalid.value = true;
    }
  } catch {
    invalid.value = true;
    error.value = messages.load;
  }
  function persist(id: string): boolean {
    try {
      storage.setItem(key, id);
    } catch {
      error.value = messages.store;
      return false;
    }
    pending.value = id;
    return true;
  }
  function clear(): boolean {
    try {
      storage.removeItem(key);
    } catch {
      error.value = messages.clear;
      return false;
    }
    pending.value = "";
    return true;
  }
  function reset(): void {
    invalid.value = false;
    error.value = "";
  }
  return { pending, invalid, error, persist, clear, reset };
}
