import type { Application } from "@/shared/application";
import type {
  CatalogPage,
  Protocol,
  SupplierModelListing,
  SupplierPreset,
} from "@/features/models/types";

export interface CatalogQuery {
  query: string;
  protocol: Protocol;
  offset: number;
  limit: number;
}

/** Create the HTTP boundary for model catalog and supplier discovery. */
export function createModelsCatalogApi(
  application: Pick<Application, "request">,
) {
  return {
    /** Read one catalog page using its query, protocol, and offset. */
    readCatalog(query: CatalogQuery, signal?: AbortSignal): Promise<CatalogPage> {
      const params = new URLSearchParams({
        q: query.query,
        protocol: query.protocol,
        offset: String(query.offset),
        limit: String(query.limit),
      });
      return application.request<CatalogPage>(`/models/catalog?${params}`, {
        signal,
      });
    },

    /** Refresh the bundled model catalog. */
    refreshCatalog(signal?: AbortSignal): Promise<void> {
      return application.request<void>("/models/catalog/refresh", {
        method: "POST",
        signal,
      });
    },

    /** Read supplier presets used to configure model connections. */
    readPresets(signal?: AbortSignal): Promise<SupplierPreset[]> {
      return application.request<SupplierPreset[]>("/models/catalog/presets", {
        signal,
      });
    },

    /** Read model IDs exposed by one saved supplier connection. */
    readSupplierModels(
      supplierId: string,
      signal?: AbortSignal,
    ): Promise<SupplierModelListing> {
      return application.request<SupplierModelListing>(
        `/models/suppliers/${encodeURIComponent(supplierId)}/models`,
        { signal },
      );
    },
  };
}
