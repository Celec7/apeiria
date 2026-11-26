import { inject, type InjectionKey, type Ref } from "vue";

/** Responsive layout capabilities provided by the application shell. */
export interface WindowLayout {
  desktop: Readonly<Ref<boolean>>;
  expandedRail: Readonly<Ref<boolean>>;
}

/** Injection key for the layout observed by the application shell. */
export const layoutKey: InjectionKey<WindowLayout> = Symbol("windowLayout");

/** Read the layout capabilities provided to the current component tree. */
export function useWindowLayout(): WindowLayout {
  const layout = inject(layoutKey);
  if (!layout) throw new Error("Missing workspace layout");
  return layout;
}
