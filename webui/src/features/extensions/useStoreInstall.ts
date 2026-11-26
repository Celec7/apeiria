import { onScopeDispose, ref, type Ref } from "vue";
import { messageOf } from "@/shared/lib/errors";
import { waitForJob, type JobReader } from "./jobs";
import { friendlyName } from "./labels";
import type {
  InstallIntent,
  JobView,
  Kind,
  StoreItem,
  StorePage,
} from "./types";

interface StoreInstallApi extends JobReader {
  install(intent: InstallIntent, signal?: AbortSignal): Promise<JobView>;
  adopt(
    kind: Kind,
    name: string,
    variant: string | null,
    signal?: AbortSignal,
  ): Promise<unknown>;
  readCatalogExtras(
    packageName: string,
    signal?: AbortSignal,
  ): Promise<string[]>;
}

interface StoreInstallOptions {
  load(options?: { force?: boolean; keepResults?: boolean }): Promise<void>;
  result: Ref<StorePage | undefined>;
  pathFor(item: StoreItem): string;
}

/** Own the store detail dialog, extras and install/adopt effects. */
export function useStoreInstall(
  api: StoreInstallApi,
  options: StoreInstallOptions,
) {
  const selected = ref<StoreItem>();
  const detailOpen = ref(false);
  const variant = ref("");
  const extras = ref<string[]>([]);
  const availableExtras = ref<string[]>([]);
  const busy = ref(false);
  const error = ref("");
  const notice = ref<{
    name: string;
    path: string;
    title: string;
    message: string;
  }>();
  const lifetime = new AbortController();

  async function openItem(item: StoreItem): Promise<void> {
    selected.value = item;
    variant.value = item.variants[0]?.id || "";
    extras.value = [];
    availableExtras.value = [];
    error.value = "";
    notice.value = undefined;
    detailOpen.value = true;
    if (item.action === "adopt") return;
    try {
      availableExtras.value = await api.readCatalogExtras(
        item.id,
        lifetime.signal,
      );
    } catch {
      availableExtras.value = [];
    }
  }

  function toggleExtra(name: string, checked: boolean): void {
    extras.value = checked
      ? [...new Set([...extras.value, name])]
      : extras.value.filter((item) => item !== name);
  }

  function markInstalled(item: StoreItem, changes: Partial<StoreItem>): void {
    if (!options.result.value) return;
    options.result.value = {
      ...options.result.value,
      items: options.result.value.items.map((row) =>
        row.id === item.id && row.kind === item.kind
          ? { ...row, installed: true, action: "open", ...changes }
          : row,
      ),
    };
  }

  async function install(): Promise<void> {
    const item = selected.value;
    if (!item || item.action !== "install" || busy.value) return;
    busy.value = true;
    error.value = "";
    try {
      const admitted = await api.install(
        {
          kind: item.kind,
          source: { kind: "index", requirement: item.id },
          extras: extras.value,
          variant: variant.value || null,
          enabled: true,
        },
        lifetime.signal,
      );
      const job = await waitForJob(api, admitted.id, lifetime.signal);
      if (job.status !== "running") {
        if (job.status === "failed" || job.status === "partial") {
          error.value = job.error || "安装未完成";
          return;
        }
        const value = job.result as {
          package?: { name?: string; version?: string | null };
        } | null;
        const installed = value?.package?.name || item.id;
        const version = value?.package?.version;
        markInstalled(item, { origin: "managed" });
        detailOpen.value = false;
        notice.value = {
          name: friendlyName(item.name),
          path: options.pathFor({ ...item, id: installed }),
          title: "安装完成",
          message: `${friendlyName(item.name)}：已安装${version ? ` v${version}` : ""}。重启应用后加载。`,
        };
        await options.load({ keepResults: true });
        return;
      }
      error.value = "安装仍在执行，请稍后查看已安装列表";
    } catch (failure) {
      if (!lifetime.signal.aborted)
        error.value = messageOf(failure, "安装未完成");
    } finally {
      if (!lifetime.signal.aborted) busy.value = false;
    }
  }

  async function adopt(): Promise<void> {
    const item = selected.value;
    if (!item || item.action !== "adopt" || busy.value) return;
    busy.value = true;
    error.value = "";
    try {
      await api.adopt(
        item.kind,
        item.id,
        variant.value || null,
        lifetime.signal,
      );
      markInstalled(item, { origin: "application", enabled: true });
      detailOpen.value = false;
      notice.value = {
        name: friendlyName(item.name),
        path: options.pathFor(item),
        title: "入口已登记",
        message: `${friendlyName(item.name)}：已写入加载配置。重启应用后加载。`,
      };
      await options.load({ keepResults: true });
    } catch (failure) {
      if (!lifetime.signal.aborted)
        error.value = messageOf(failure, "登记入口未完成");
    } finally {
      if (!lifetime.signal.aborted) busy.value = false;
    }
  }

  onScopeDispose(() => lifetime.abort());

  return {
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
  };
}
