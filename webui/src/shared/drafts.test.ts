import { describe, expect, it, vi } from "vitest";
import { ref } from "vue";
import { createDrafts } from "./drafts";

describe("management draft navigation", () => {
  it("keeps the editor on cancel and refuses a second pending navigation", async () => {
    const drafts = createDrafts();
    const dirty = ref(true);
    const discard = vi.fn(() => {
      dirty.value = false;
    });
    const save = vi.fn(async () => true);
    drafts.register({
      title: "Plugin",
      dirty: () => dirty.value,
      discard,
      save,
    });
    const navigation = drafts.leave();
    expect(drafts.open.value).toBe(true);
    expect(await drafts.leave()).toBe(false);
    drafts.cancel();
    expect(await navigation).toBe(false);
    expect(dirty.value).toBe(true);
    expect(save).not.toHaveBeenCalled();
    expect(discard).not.toHaveBeenCalled();
  });
  it("waits for confirmed saving and retains failed saves in the dialog", async () => {
    const drafts = createDrafts();
    const save = vi
      .fn()
      .mockResolvedValueOnce(false)
      .mockResolvedValueOnce(true);
    drafts.register({
      title: "Plugin",
      dirty: () => true,
      discard: vi.fn(),
      save,
    });
    const navigation = drafts.leave();
    await drafts.confirm();
    expect(drafts.open.value).toBe(true);
    expect(drafts.error.value).toContain("保存未完成");
    await drafts.confirm();
    expect(await navigation).toBe(true);
  });
  it("discards only on an explicit choice and unregisters the current owner", async () => {
    const drafts = createDrafts();
    const discard = vi.fn();
    const release = drafts.register({
      title: "Plugin",
      dirty: () => true,
      discard,
      save: vi.fn(),
    });
    const navigation = drafts.leave();
    drafts.choice.value = "discard";
    await drafts.confirm();
    expect(await navigation).toBe(true);
    expect(discard).toHaveBeenCalledOnce();
    release();
    expect(drafts.dirty.value).toBe(false);
  });
  it("restores the previous editor when a nested owner unregisters", async () => {
    const drafts = createDrafts();
    const parentDirty = ref(true);
    const releaseParent = drafts.register({
      title: "AI settings",
      dirty: () => parentDirty.value,
      discard: vi.fn(),
      save: vi.fn(),
    });
    const releaseChild = drafts.register({
      title: "Web tools",
      dirty: () => false,
      discard: vi.fn(),
      save: vi.fn(),
    });

    expect(drafts.editor.value?.title).toBe("Web tools");
    releaseChild();
    expect(drafts.editor.value?.title).toBe("AI settings");

    const navigation = drafts.leave();
    expect(drafts.open.value).toBe(true);
    drafts.cancel();
    await navigation;

    releaseParent();
    expect(drafts.editor.value).toBeUndefined();
  });
});
