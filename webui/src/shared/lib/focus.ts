import { nextTick } from "vue";

/** Move focus to the first control marked invalid after a failed submission. */
export async function focusFirstInvalid(
  root: ParentNode = document,
): Promise<boolean> {
  await nextTick();
  const target =
    root.querySelector<HTMLElement>('[aria-invalid="true"]') ??
    root.querySelector<HTMLElement>("[data-error-summary]");
  if (!target) return false;
  target.focus();
  return true;
}
