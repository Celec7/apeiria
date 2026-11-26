import { inject, type InjectionKey, type Ref } from "vue";
import type { Instance } from "./application";

/** Restart state and actions provided to the application feature tree. */
export interface Restart {
  pending: Ref<string | undefined>;
  busy: Ref<boolean>;
  message: Ref<string>;
  confirmed: Ref<{ source: string; current: string } | undefined>;
  reviewRequested: Ref<number>;
  /** Ask the root component to review the current restart state. */
  requestReview(): void;
  /** Submit one restart request for the supplied instance. */
  submit(instance: Instance): Promise<void>;
  /** Observe an update-triggered restart without submitting another request. */
  track(source: string): boolean;
  /** Restart observation for the pending request. */
  check(): void;
  /** Stop the current restart observation. */
  stop(): void;
  /** Release timers and requests owned by the restart observer. */
  dispose(): void;
}

/** Injection key for the app-owned restart observer. */
export const restartKey: InjectionKey<Restart> = Symbol("restart");

/** Read the restart observer provided to the current component tree. */
export function useRestart(): Restart {
  const restart = inject(restartKey);
  if (!restart) throw new Error("Restart observer is missing");
  return restart;
}
