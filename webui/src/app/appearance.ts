import { ref } from "vue";
import { createThemeController } from "@/lib/yam3x/theme/controller";
import type { Appearance, AppearanceSettings } from "@/shared/appearance";
const key = "apeiria.appearance";
/** Persist only appearance preferences; credentials and management drafts never enter storage. */
export function createAppearance(
  target: HTMLElement,
  storage: Storage = localStorage,
): Appearance {
  const settings = ref<AppearanceSettings>({
    mode: "system",
    density: 0,
    color: "#6750a4",
  });
  try {
    const stored = JSON.parse(storage.getItem(key) || "{}");
    if (["light", "dark", "system"].includes(stored.mode))
      settings.value.mode = stored.mode;
    if ([0, -1, -2].includes(stored.density))
      settings.value.density = stored.density;
    if (
      typeof stored.color === "string" &&
      /^#[0-9a-f]{6}$/i.test(stored.color)
    )
      settings.value.color = stored.color;
  } catch {
    /* Invalid or unavailable preference storage uses library defaults. */
  }
  const theme = createThemeController(target, settings.value);
  function update(change: Partial<AppearanceSettings>) {
    settings.value = { ...settings.value, ...change };
    theme.update(settings.value);
    try {
      storage.setItem(key, JSON.stringify(settings.value));
    } catch {
      /* Appearance remains available for this page. */
    }
  }
  return { settings, update, dispose: theme.dispose };
}
