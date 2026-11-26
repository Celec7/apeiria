import type { Application } from "@/shared/application";
import type {
  ExtensionStatus,
  ExtensionView,
  InstallIntent,
  JobView,
  Kind,
  StorePage,
  StoreSort,
  UpdateView,
} from "@/features/extensions/types";

const collection = (kind: Kind) => (kind === "plugin" ? "plugins" : "adapters");

const storeFreshMs = 5 * 60 * 1000;
const storePageLimit = 24;
const storeCaches = new WeakMap<
  Application,
  {
    account: Application["account"]["value"];
    instanceId: string | undefined;
    pages: Map<string, { page: StorePage; readAt: number }>;
  }
>();

function storePages(application: Application) {
  const account = application.account.value;
  const instanceId = application.instance.value?.instance_id;
  const cache = storeCaches.get(application);
  if (cache && cache.account === account && cache.instanceId === instanceId)
    return cache.pages;
  const pages = new Map<string, { page: StorePage; readAt: number }>();
  storeCaches.set(application, { account, instanceId, pages });
  return pages;
}

/** Create the HTTP boundary for user-facing extension operations. */
export function createExtensionsApi(application: Application) {
  const path = (kind: Kind, name: string) =>
    `/extensions/${collection(kind)}/${encodeURIComponent(name)}`;
  async function write<T>(url: string, options: RequestInit): Promise<T> {
    const result = await application.request<T>(url, options);
    storeCaches.delete(application);
    return result;
  }

  return {
    readExtensions(kind: Kind, signal?: AbortSignal): Promise<ExtensionView[]> {
      return application.request<ExtensionView[]>(
        `/extensions/${collection(kind)}`,
        {
          signal,
        },
      );
    },
    readStatus(signal?: AbortSignal): Promise<ExtensionStatus> {
      return application.request<ExtensionStatus>("/extensions/status", {
        signal,
      });
    },
    readStore(
      kind: Kind,
      query: string,
      options: {
        offset?: number;
        limit?: number;
        sort?: StoreSort;
        installedFirst?: boolean;
        signal?: AbortSignal;
        force?: boolean;
      } = {},
    ): { cached?: StorePage; refresh?: Promise<StorePage> } {
      const params = new URLSearchParams({
        kind,
        query,
        offset: String(options.offset ?? 0),
        limit: String(options.limit ?? 100),
        sort: options.sort ?? "default",
        installed_first: String(options.installedFirst ?? false),
      });
      const url = `/extensions/store?${params}`;
      const pages = storePages(application);
      const entry = pages.get(url);
      if (entry) {
        pages.delete(url);
        pages.set(url, entry);
        if (!options.force && performance.now() - entry.readAt < storeFreshMs)
          return { cached: entry.page };
      }
      const refresh = application
        .request<StorePage>(url, {
          signal: options.signal,
          priority: entry && !options.force ? "low" : "auto",
        })
        .then((page) => {
          if (!options.signal?.aborted && pages === storePages(application)) {
            pages.delete(url);
            pages.set(url, { page, readAt: performance.now() });
            if (pages.size > storePageLimit) {
              const oldest = pages.keys().next();
              if (!oldest.done) pages.delete(oldest.value);
            }
          }
          return page;
        });
      return { cached: entry?.page, refresh };
    },
    readCatalogExtras(
      packageName: string,
      signal?: AbortSignal,
    ): Promise<string[]> {
      return application.request<string[]>(
        `/extensions/catalog/${encodeURIComponent(packageName)}/extras`,
        { signal },
      );
    },
    install(intent: InstallIntent, signal?: AbortSignal): Promise<JobView> {
      return write<JobView>("/extensions/install", {
        method: "POST",
        body: JSON.stringify(intent),
        signal,
      });
    },
    adopt(
      kind: Kind,
      name: string,
      variant: string | null,
      signal?: AbortSignal,
    ): Promise<unknown> {
      return write(`${path(kind, name)}/adopt`, {
        method: "POST",
        body: JSON.stringify({ variant, enabled: true }),
        signal,
      });
    },
    setEnabled(
      kind: Kind,
      name: string,
      enabled: boolean,
      variant?: string,
      signal?: AbortSignal,
    ): Promise<unknown> {
      return write(`${path(kind, name)}/enabled`, {
        method: "PUT",
        body: JSON.stringify({ enabled, variant: variant || null }),
        signal,
      });
    },
    selectEntry(
      kind: Kind,
      name: string,
      module: string,
      enabled: boolean,
      signal?: AbortSignal,
    ): Promise<unknown> {
      return write(`${path(kind, name)}/select`, {
        method: "POST",
        body: JSON.stringify({ kind, module, enabled }),
        signal,
      });
    },
    setExtras(
      kind: Kind,
      name: string,
      extras: string[],
      signal?: AbortSignal,
    ): Promise<JobView> {
      return write<JobView>(`${path(kind, name)}/extras`, {
        method: "PUT",
        body: JSON.stringify({ extras }),
        signal,
      });
    },
    update(kind: Kind, name: string, signal?: AbortSignal): Promise<JobView> {
      return write<JobView>(`${path(kind, name)}/update`, {
        method: "POST",
        signal,
      });
    },
    remove(
      kind: Kind,
      name: string,
      keepConfig: boolean,
      signal?: AbortSignal,
    ): Promise<JobView> {
      return write<JobView>(`${path(kind, name)}?keep_config=${keepConfig}`, {
        method: "DELETE",
        signal,
      });
    },
    checkUpdates(signal?: AbortSignal): Promise<UpdateView[]> {
      return application.request<UpdateView[]>("/extensions/updates", {
        method: "POST",
        signal,
      });
    },
    async readJob(id: string, signal?: AbortSignal): Promise<JobView> {
      const job = await application.request<JobView>(
        `/extensions/jobs/${encodeURIComponent(id)}`,
        { signal },
      );
      if (job.status !== "running") storeCaches.delete(application);
      return job;
    },
    readJobLogs(id: string, signal?: AbortSignal): Promise<string[]> {
      return application.request<string[]>(
        `/extensions/jobs/${encodeURIComponent(id)}/logs`,
        { signal },
      );
    },
    cancelJob(id: string, signal?: AbortSignal): Promise<JobView> {
      return application.request<JobView>(
        `/extensions/jobs/${encodeURIComponent(id)}/cancel`,
        { method: "POST", signal },
      );
    },
  };
}
