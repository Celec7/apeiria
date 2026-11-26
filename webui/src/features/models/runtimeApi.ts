import type { Application } from "@/shared/application";
import type {
  EmbeddingModelOption,
  EmbeddingPreparation,
  ModelTestResult,
} from "@/features/models/types";

export interface ModelTestRequest {
  supplier: string;
  model: string;
}

/** Create the HTTP boundary for model tests and local embedding setup. */
export function createModelsRuntimeApi(
  application: Pick<Application, "request">,
) {
  return {
    /** Run a test call through one configured supplier and model. */
    testModel(
      request: ModelTestRequest,
      signal?: AbortSignal,
    ): Promise<ModelTestResult> {
      return application.request<ModelTestResult>("/models/test", {
        method: "POST",
        body: JSON.stringify(request),
        signal,
      });
    },

    /** Read locally available embedding models. */
    readEmbeddingModels(signal?: AbortSignal): Promise<EmbeddingModelOption[]> {
      return application.request<EmbeddingModelOption[]>(
        "/models/embedding/models",
        { signal },
      );
    },

    /** Prepare the local embedding runtime for use. */
    prepareEmbedding(signal?: AbortSignal): Promise<EmbeddingPreparation> {
      return application.request<EmbeddingPreparation>(
        "/models/embedding/prepare",
        { method: "POST", signal },
      );
    },
  };
}
