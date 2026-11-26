import { inject, type InjectionKey, type Ref } from "vue";

/** Signed-in account for the current management session. */
export interface Account {
  username: string;
}

/** Public status fields for the running Apeiria instance. */
export interface Instance {
  version: string;
  uptime_seconds: number;
  database: string;
  bots: number;
  bot_connections?: { adapter: string; id: string }[];
  plugins: number;
  instance_id: string;
  restart_available: boolean;
  restart_required: boolean | null;
  restart_requested: boolean;
  /** Whether the application directory can own Git-backed source updates. */
  updates_supported?: boolean;
}

/** Session and instance services provided by the application to features. */
export interface Application {
  account: Ref<Account | null | undefined>;
  instance: Ref<Instance | undefined>;
  error: Ref<string>;
  sessionNotice: Ref<string>;
  /** Restore the current browser session, if one exists. */
  restore(): Promise<void>;
  /** Confirm the session with the server and expire it when rejected. */
  confirmSession(signal?: AbortSignal): Promise<Account>;
  /** Authenticate an account using the supplied cancellation signal. */
  login(username: string, password: string, signal: AbortSignal): Promise<void>;
  /** End the current authenticated session. */
  logout(): Promise<void>;
  /** Read and publish the current instance status. */
  refresh(signal?: AbortSignal): Promise<Instance>;
  /** Clear the current session after authentication expires. */
  expire(notice?: string): void;
  /** Send a same-origin management API request. */
  request<T>(path: string, options?: RequestInit): Promise<T>;
  /** Cancel application-owned work and release session state. */
  dispose(): void;
}

/** Injection key for the application session and status services. */
export const applicationKey: InjectionKey<Application> = Symbol("apeiria");

/** Read the application services provided to the current component tree. */
export function useApplication(): Application {
  const app = inject(applicationKey);
  if (!app) throw new Error("Application provider is missing");
  return app;
}
