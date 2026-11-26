import type { InjectionKey } from "vue";

/** Scroll positions belong to the current application session, never storage. */
export const scrollPositionsKey: InjectionKey<Map<string, number>> =
  Symbol("scrollPositions");
