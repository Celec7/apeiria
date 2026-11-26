import { effectScope, ref } from "vue";
import { expect, it, vi } from "vitest";
import { HttpError } from "@/shared/http";
import { useSettingsSession } from "./session";

interface View {
  revision: string;
  value: string;
  applied: boolean | null;
}

interface Draft {
  value: string;
}

function view(
  value: string,
  revision = value,
  applied: boolean | null = true,
): View {
  return { revision, value, applied };
}

type Read = (signal: AbortSignal) => Promise<View>;
type Save = (
  draft: Draft,
  expectedRevision: string,
  signal: AbortSignal,
) => Promise<View>;

function create(
  read = vi.fn<Read>(async () => view("a")),
  save = vi.fn<Save>(async (draft) => view(draft.value, "next")),
) {
  const scope = effectScope();
  const session = scope.run(() =>
    useSettingsSession<View, Draft>({
      read,
      save,
      clone: (value) => ({ value: value.value }),
      equal: (left, right) => left.value === right.value,
      revision: (value) => value.revision,
      saveNotice: (value) => `saved:${value.value}`,
    }),
  )!;
  return { scope, session, read, save };
}

it("loads a baseline and restores it on discard", async () => {
  const { scope, session } = create();
  await session.load();

  expect(session.baseline.value?.value).toBe("a");
  expect(session.draft.value?.value).toBe("a");
  expect(session.dirty.value).toBe(false);

  session.draft.value!.value = "b";
  expect(session.dirty.value).toBe(true);
  expect(session.canSave.value).toBe(true);

  session.discard();
  expect(session.draft.value?.value).toBe("a");
  expect(session.dirty.value).toBe(false);
  expect(session.notice.value).toContain("草稿已恢复");
  scope.stop();
});

it("saves against the loaded revision and adopts the result", async () => {
  const { scope, session, save } = create();
  await session.load();
  session.draft.value!.value = "b";

  await expect(session.save()).resolves.toBe(true);

  expect(save).toHaveBeenCalledWith(
    { value: "b" },
    "a",
    expect.any(AbortSignal),
  );
  expect(session.baseline.value?.value).toBe("b");
  expect(session.draft.value?.value).toBe("b");
  expect(session.notice.value).toBe("saved:b");
  expect(session.dirty.value).toBe(false);
  scope.stop();
});

it("preserves the draft on conflict and rebases only on request", async () => {
  const read = vi.fn<Read>(async () => view("a"));
  const save = vi
    .fn<Save>()
    .mockRejectedValueOnce(new HttpError(409, "conflict"));
  const { scope, session } = create(read, save);
  await session.load();
  session.draft.value!.value = "b";

  await expect(session.save()).resolves.toBe(false);

  expect(session.blocked.value).toBe(true);
  expect(session.draft.value?.value).toBe("b");
  expect(session.error.value).toContain("修改");

  read.mockResolvedValueOnce(view("server", "server"));
  await session.reconcile();
  expect(session.observed.value?.value).toBe("server");
  expect(session.draft.value?.value).toBe("b");

  session.rebase();
  expect(session.baseline.value?.value).toBe("server");
  expect(session.draft.value?.value).toBe("b");
  expect(session.blocked.value).toBe(false);
  expect(session.dirty.value).toBe(true);
  scope.stop();
});

it("adopts the observed file only on request", async () => {
  const read = vi.fn<Read>(async () => view("a"));
  const save = vi
    .fn<Save>()
    .mockRejectedValueOnce(new HttpError(409, "conflict"));
  const { scope, session } = create(read, save);
  await session.load();
  session.draft.value!.value = "b";
  await session.save();
  read.mockResolvedValueOnce(view("server", "server"));
  await session.reconcile();

  session.adoptObserved();

  expect(session.baseline.value?.value).toBe("server");
  expect(session.draft.value?.value).toBe("server");
  expect(session.blocked.value).toBe(false);
  expect(session.dirty.value).toBe(false);
  scope.stop();
});

it("blocks after an unconfirmed write without discarding the draft", async () => {
  const read = vi.fn<Read>(async () => view("a"));
  const save = vi
    .fn<Save>()
    .mockRejectedValueOnce(new HttpError(503, "unavailable"));
  const { scope, session } = create(read, save);
  await session.load();
  session.draft.value!.value = "b";

  await expect(session.save()).resolves.toBe(false);

  expect(session.blocked.value).toBe(true);
  expect(session.draft.value?.value).toBe("b");
  expect(session.error.value).toContain("unavailable");
  scope.stop();
});

it("starts with an owner-supplied draft without marking it dirty", async () => {
  const scope = effectScope();
  const session = scope.run(() =>
    useSettingsSession<View, Draft>({
      read: vi.fn<Read>(async () => view("a")),
      save: vi.fn<Save>(async (draft) => view(draft.value, "next")),
      clone: (value) => ({ value: value.value }),
      initialDraft: () => ({ value: "new" }),
      equal: (left, right) => left.value === right.value,
      revision: (value) => value.revision,
    }),
  )!;

  expect(session.draft.value?.value).toBe("new");
  expect(session.dirty.value).toBe(false);
  expect(session.canSave.value).toBe(false);

  await session.load();
  expect(session.draft.value?.value).toBe("a");
  scope.stop();
});

it("can explicitly re-apply without a draft change", async () => {
  const { scope, session, save } = create();
  await session.load();

  await expect(session.save()).resolves.toBe(true);
  expect(save).not.toHaveBeenCalled();

  await expect(session.save(true)).resolves.toBe(true);
  expect(save).toHaveBeenCalledOnce();
  scope.stop();
});

it("counts owner-specific fields as dirty and notifies adoption", async () => {
  const extra = ref(false);
  const onAdopted = vi.fn();
  const save = vi.fn<Save>(async (draft) => view(draft.value, "next"));
  const scope = effectScope();
  const session = scope.run(() =>
    useSettingsSession<View, Draft>({
      read: vi.fn<Read>(async () => view("a")),
      save,
      clone: (value) => ({ value: value.value }),
      equal: (left, right) => left.value === right.value,
      revision: (value) => value.revision,
      extraDirty: () => extra.value,
      onAdopted,
    }),
  )!;
  await session.load();
  extra.value = true;

  expect(session.dirty.value).toBe(true);
  expect(session.canSave.value).toBe(true);
  await expect(session.save()).resolves.toBe(true);

  expect(save).toHaveBeenCalledOnce();
  expect(onAdopted).toHaveBeenCalled();
  scope.stop();
});
