import {
  computed,
  onScopeDispose,
  ref,
  shallowRef,
  type InjectionKey,
  inject,
} from "vue";

export interface Editor {
  title: string;
  dirty: () => boolean;
  save: () => Promise<boolean>;
  discard: () => void;
  preserveNavigation?: (destination: string) => boolean;
}

/** Resolve navigation before releasing the active management editor. */
export function createDrafts() {
  const editors = shallowRef<Editor[]>([]);
  const editor = computed(() => editors.value.at(-1));
  const open = ref(false);
  const busy = ref(false);
  const error = ref("");
  const choice = ref("save");
  let resolve: ((leave: boolean) => void) | undefined;
  const dirty = computed(() => editor.value?.dirty() ?? false);
  function register(value: Editor) {
    editors.value = [...editors.value, value];
    return () => {
      editors.value = editors.value.filter((item) => item !== value);
    };
  }
  function finish(leave: boolean) {
    open.value = false;
    resolve?.(leave);
    resolve = undefined;
  }
  async function confirm() {
    if (busy.value || !editor.value) return;
    busy.value = true;
    error.value = "";
    try {
      if (choice.value === "discard") {
        editor.value.discard();
        finish(true);
      } else if (await editor.value.save()) finish(true);
      else error.value = "保存未完成，请取消离开后检查编辑内容。";
    } catch {
      error.value = "保存结果未确认，请取消离开后重新读取核对。";
    } finally {
      busy.value = false;
    }
  }
  function leave(destination = ""): Promise<boolean> {
    if (editor.value?.preserveNavigation?.(destination))
      return Promise.resolve(true);
    if (!dirty.value) return Promise.resolve(true);
    if (resolve) return Promise.resolve(false);
    error.value = "";
    choice.value = "save";
    open.value = true;
    return new Promise<boolean>((done) => {
      resolve = done;
    });
  }
  function reset() {
    finish(false);
    editors.value = [];
  }
  return {
    editor,
    error,
    dirty,
    open,
    busy,
    choice,
    register,
    leave,
    confirm,
    cancel: () => finish(false),
    reset,
  };
}
export type Drafts = ReturnType<typeof createDrafts>;
export const draftsKey: InjectionKey<Drafts> = Symbol("drafts");
export function useEditor(editor: Editor) {
  const drafts = inject(draftsKey);
  if (!drafts) throw new Error("Draft protection is missing");
  onScopeDispose(drafts.register(editor));
}
