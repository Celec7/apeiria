import { expect, it, vi } from "vitest";
import { ref, type Component } from "vue";
import { flushPromises } from "@vue/test-utils";
import { createMemoryHistory } from "vue-router";
import { createApplication } from "./application";
import { createDrafts } from "@/shared/drafts";
import { createAppRouter } from "./router";

it.each([["/maintenance", "/maintenance/system", {}]])(
  "preserves maintenance context for %s",
  async (path, destination, query) => {
    const app = createApplication();
    app.account.value = { username: "admin" };
    const router = createAppRouter(app, createDrafts(), createMemoryHistory());
    await router.push(path);
    expect(router.currentRoute.value.path).toBe(destination);
    expect(router.currentRoute.value.query).toEqual(query);
    app.dispose();
  },
);
it("routes an unknown path to the catch-all view", async () => {
  const app = createApplication();
  app.account.value = { username: "admin" };
  const router = createAppRouter(app, createDrafts(), createMemoryHistory());
  await router.push("/unknown/path");
  expect(router.currentRoute.value.matched.at(-1)?.path).toBe(
    "/:pathMatch(.*)*",
  );
  app.dispose();
});
it("checks draft protection again after a lazy page resolves", async () => {
  const app = createApplication();
  app.account.value = { username: "admin" };
  const drafts = createDrafts(),
    dirty = ref(false);
  const router = createAppRouter(app, drafts, createMemoryHistory());
  await router.push("/run/settings");
  let resolve!: (value: Component) => void;
  const loaded = new Promise<Component>((done) => {
    resolve = done;
  });
  router.addRoute({
    path: "/slow",
    component: () => loaded,
    meta: { title: "Slow" },
  });
  drafts.register({
    title: "Draft",
    dirty: () => dirty.value,
    save: vi.fn(),
    discard: vi.fn(),
  });
  const navigation = router.push("/slow");
  await flushPromises();
  dirty.value = true;
  resolve({ template: "<div>Slow page</div>" });
  await flushPromises();
  expect(drafts.open.value).toBe(true);
  expect(router.currentRoute.value.path).toBe("/run/settings");
  drafts.cancel();
  await navigation;
  expect(router.currentRoute.value.path).toBe("/run/settings");
  expect(document.title).toBe("运行设置 · Apeiria");
  app.dispose();
});
it("does not enter a protected lazy page if the session expires while it loads", async () => {
  const app = createApplication();
  app.account.value = { username: "admin" };
  const router = createAppRouter(app, createDrafts(), createMemoryHistory());
  await router.push("/run/settings");
  let resolve!: (value: Component) => void;
  router.addRoute({
    path: "/slow",
    component: () =>
      new Promise<Component>((done) => {
        resolve = done;
      }),
  });
  const navigation = router.push("/slow");
  await flushPromises();
  app.expire();
  resolve({ template: "<div>Protected page</div>" });
  await navigation;
  expect(router.currentRoute.value.name).toBe("login");
  expect(router.currentRoute.value.query.returnTo).toBe("/slow");
  app.dispose();
});
