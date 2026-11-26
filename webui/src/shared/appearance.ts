import { inject, type InjectionKey, type Ref } from "vue";
import type { ColorMode } from "@/lib/yam3x/theme/types";

/** User-selected appearance preferences consumed by the account feature. */
export interface AppearanceSettings {
  mode: ColorMode;
  density: 0 | -1 | -2;
  color: string;
}

/** Appearance state and actions provided to the application feature tree. */
export interface Appearance {
  settings: Ref<AppearanceSettings>;
  /** Apply appearance preference changes to the current document. */
  update(change: Partial<AppearanceSettings>): void;
  /** Release resources owned by the appearance controller. */
  dispose(): void;
}

/** Injection key for the app-owned appearance controller. */
export const appearanceKey: InjectionKey<Appearance> = Symbol("appearance");

/** Read the appearance controller provided to the current component tree. */
export function useAppearance(): Appearance {
  const appearance = inject(appearanceKey);
  if (!appearance) throw new Error("Appearance provider is missing");
  return appearance;
}
