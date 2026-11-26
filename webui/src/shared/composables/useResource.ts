import { onScopeDispose, ref, shallowRef } from "vue";
import { messageOf } from "@/shared/lib/errors";

/** User-visible fallback text for failures without an Error message. */
export interface ResourceOptions {
  errorMessage: string;
}

/** Own the value and lifecycle of one explicitly reloaded read request. */
export function useResource<T>(
  read: (signal: AbortSignal) => Promise<T>,
  options: ResourceOptions,
) {
  const value = shallowRef<T>();
  const loading = ref(false);
  const error = ref("");
  let generation = 0;
  let currentRequest: AbortController | undefined;

  async function reload(): Promise<void> {
    currentRequest?.abort();
    const controller = new AbortController();
    currentRequest = controller;
    const currentGeneration = ++generation;
    loading.value = true;
    error.value = "";

    try {
      const result = await read(controller.signal);
      if (!controller.signal.aborted && currentGeneration === generation)
        value.value = result;
    } catch (failure) {
      if (!controller.signal.aborted && currentGeneration === generation)
        error.value = messageOf(failure, options.errorMessage);
    } finally {
      if (!controller.signal.aborted && currentGeneration === generation)
        loading.value = false;
    }
  }

  onScopeDispose(() => {
    generation++;
    currentRequest?.abort();
    loading.value = false;
  });

  return { value, loading, error, reload };
}
