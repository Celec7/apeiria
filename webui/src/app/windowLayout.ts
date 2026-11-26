import { onScopeDispose, ref } from "vue";
import type { WindowLayout } from "@/shared/layout";

/** Observe the viewport breakpoints used by the management shell. */
export function createWindowLayout(): WindowLayout {
  const desktop = window.matchMedia("(min-width: 840px)");
  const expandedRail = window.matchMedia("(min-width: 1200px)");
  const state = {
    desktop: ref(desktop.matches),
    expandedRail: ref(expandedRail.matches),
  };
  function sync() {
    state.desktop.value = desktop.matches;
    state.expandedRail.value = expandedRail.matches;
  }
  desktop.addEventListener("change", sync);
  expandedRail.addEventListener("change", sync);
  onScopeDispose(() => {
    desktop.removeEventListener("change", sync);
    expandedRail.removeEventListener("change", sync);
  });
  return state;
}
