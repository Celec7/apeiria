import { computed, onMounted, onScopeDispose, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import type { Application } from "@/shared/application";
import { messageOf } from "@/shared/lib/errors";
import { createExtensionsApi } from "./api";
import type { Kind, StorePage, StoreSort } from "./types";

const pageSize = 24;

/** Own the store route state, catalog reads and pagination. */
export function useStoreCatalog(application: Application) {
  const api = createExtensionsApi(application);
  const route = useRoute();
  const router = useRouter();
  const kind = ref<Kind>(route.query.kind === "adapter" ? "adapter" : "plugin");
  const query = ref(typeof route.query.q === "string" ? route.query.q : "");
  const sort = ref<StoreSort>(parseSort(route.query.sort));
  const installedFirst = ref(route.query.installed === "1");
  const page = ref(parsePage(route.query.page));
  const result = ref<StorePage>();
  const loading = ref(false);
  const loadError = ref("");
  const lifetime = new AbortController();
  let searchTimer: ReturnType<typeof setTimeout> | undefined;
  let requestController: AbortController | undefined;

  const label = computed(() => (kind.value === "plugin" ? "插件" : "适配器"));
  const sortOptions: { value: StoreSort; label: string }[] = [
    { value: "default", label: "默认顺序" },
    { value: "dictionary", label: "字典顺序" },
    { value: "updated", label: "更新时间倒序" },
  ];
  const items = computed(() => result.value?.items ?? []);
  const lastPage = computed(() =>
    Math.max(1, Math.ceil((result.value?.total ?? 0) / pageSize)),
  );
  const pages = computed<(number | null)[]>(() => {
    const last = lastPage.value;
    if (last <= 7) return Array.from({ length: last }, (_, index) => index + 1);
    const current = page.value;
    const values = new Set([1, last, current - 1, current, current + 1]);
    const sorted = [...values]
      .filter((value) => value >= 1 && value <= last)
      .sort((a, b) => a - b);
    const result: (number | null)[] = [];
    for (const value of sorted) {
      const previous = result.at(-1);
      if (typeof previous === "number" && value - previous > 1)
        result.push(null);
      result.push(value);
    }
    return result;
  });

  function updateRoute(): void {
    const next: Record<string, string> = { kind: kind.value };
    const value = query.value.trim();
    if (value) next.q = value;
    if (sort.value !== "default") next.sort = sort.value;
    if (installedFirst.value) next.installed = "1";
    if (page.value > 1) next.page = String(page.value);
    void router
      .replace({ path: "/extensions/store", query: next })
      .catch(() => undefined);
  }

  async function load({
    force = false,
    keepResults = false,
  }: { force?: boolean; keepResults?: boolean } = {}): Promise<void> {
    requestController?.abort();
    const controller = new AbortController();
    requestController = controller;
    loadError.value = "";
    try {
      const { cached, refresh } = api.readStore(
        kind.value,
        query.value.trim(),
        {
          offset: (page.value - 1) * pageSize,
          limit: pageSize,
          sort: sort.value,
          installedFirst: installedFirst.value,
          signal: controller.signal,
          force,
        },
      );
      if (!keepResults || cached) result.value = cached;
      loading.value = !!refresh;
      const next = refresh ? await refresh : cached;
      if (controller.signal.aborted) return;
      result.value = next;
      if (next?.total && page.value > lastPage.value) {
        page.value = lastPage.value;
        updateRoute();
        await load();
      }
    } catch (failure) {
      if (!controller.signal.aborted)
        loadError.value = messageOf(failure, "商店读取失败");
    } finally {
      if (!controller.signal.aborted) loading.value = false;
    }
  }

  function queueSearch(): void {
    if (searchTimer) clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      page.value = 1;
      updateRoute();
      void load();
    }, 300);
  }

  function submitSearch(): void {
    if (searchTimer) clearTimeout(searchTimer);
    searchTimer = undefined;
    page.value = 1;
    updateRoute();
    void load();
  }

  function changeKind(value: string | string[] | null): void {
    if (value !== "plugin" && value !== "adapter") return;
    kind.value = value;
    page.value = 1;
    updateRoute();
    void load();
  }

  function changeSort(value: string | string[] | null): void {
    if (value !== "default" && value !== "dictionary" && value !== "updated")
      return;
    sort.value = value;
    page.value = 1;
    updateRoute();
    void load();
  }

  function choosePage(next: number): void {
    if (next === page.value || next < 1 || next > lastPage.value) return;
    page.value = next;
    updateRoute();
    void load();
    document.documentElement.scrollTop = 0;
    document.body.scrollTop = 0;
  }

  watch(installedFirst, () => {
    page.value = 1;
    updateRoute();
    void load();
  });

  onMounted(load);
  onScopeDispose(() => {
    lifetime.abort();
    requestController?.abort();
    clearTimeout(searchTimer);
  });

  return {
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
    changeKind,
    changeSort,
    choosePage,
  };
}

function parsePage(value: unknown): number {
  const parsed = Number(value);
  return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : 1;
}

function parseSort(value: unknown): StoreSort {
  return value === "dictionary" || value === "updated" ? value : "default";
}
