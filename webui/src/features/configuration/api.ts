import type { Application } from "@/shared/application";
import type { Schema, Value } from "@/features/configuration/schema";

/** Describe the current content and revision of one configuration destination. */
export interface ConfigurationSnapshot {
  source: string;
  revision: string;
  values: Record<string, Value> | null;
  schema?: Schema | null;
  model_available?: boolean;
  registered?: boolean;
  error?: string | null;
}

/** Describe a configuration validation issue returned by the server. */
export interface ConfigurationIssue {
  target: { section: string; module: string | null };
  path: (string | number)[];
  code: string;
}

/** Describe content and the optional revision guard sent to configuration routes. */
export interface ConfigurationDraft {
  source?: string;
  values?: Record<string, Value>;
  expected_revision?: string;
}

function targetPath(section: string, module?: string): string {
  return section === "file"
    ? "/config"
    : `/config/modules/${encodeURIComponent(section)}${module ? `/${encodeURIComponent(module)}` : ""}`;
}

/** Create the HTTP boundary for configuration discovery and editing. */
export function createConfigurationApi(
  application: Pick<Application, "request">,
) {
  return {
    /** Read the current values, schema and revision for one destination. */
    read(
      section: string,
      module?: string,
      signal?: AbortSignal,
    ): Promise<ConfigurationSnapshot> {
      return application.request<ConfigurationSnapshot>(
        targetPath(section, module),
        { signal },
      );
    },

    /** Validate a configuration draft without saving it. */
    check(
      section: string,
      module: string | undefined,
      draft: ConfigurationDraft,
      signal?: AbortSignal,
    ): Promise<ConfigurationSnapshot> {
      return application.request<ConfigurationSnapshot>(
        `${targetPath(section, module)}/check`,
        { method: "POST", body: JSON.stringify(draft), signal },
      );
    },

    /** Save a configuration draft against the displayed revision. */
    save(
      section: string,
      module: string | undefined,
      draft: ConfigurationDraft,
      signal?: AbortSignal,
    ): Promise<ConfigurationSnapshot> {
      return application.request<ConfigurationSnapshot>(
        targetPath(section, module),
        { method: "PUT", body: JSON.stringify(draft), signal },
      );
    },

    /** Explicitly remove one plugin's parameters and saved load policy. */
    forgetPlugin(
      module: string,
      expected_revision: string,
      signal?: AbortSignal,
    ): Promise<ConfigurationSnapshot> {
      return application.request<ConfigurationSnapshot>(
        `${targetPath("plugins", module)}/forget`,
        {
          method: "POST",
          body: JSON.stringify({ expected_revision }),
          signal,
        },
      );
    },
  };
}
