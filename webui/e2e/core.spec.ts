import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { emptySettings, type SettingsView } from "../src/features/models/types";
import type {
  ExtensionView,
  UpdateView,
} from "../src/features/extensions/types";

const instance = {
  instance_id: "a".repeat(32),
  version: "0.1.0",
  uptime_seconds: 780,
  database: "connected",
  bots: 1,
  bot_connections: [{ adapter: "QQ", id: "10001" }],
  plugins: 16,
  restart_available: true,
  restart_required: false,
  restart_requested: false,
  updates_supported: true,
};

const attention = [{ owner: "extensions", status: "clear", count: 0 }];

const agent = {
  revision: "test",
  settings: {
    enabled: true,
    context_mode: "session",
    model: { supplier: "mock", model: "mock-model" },
    allow_mention_all: false,
    review_model: null,
    judgment_enabled: true,
    judgment_model: null,
    watchdog_model: null,
    watchdog_interval_steps: 4,
    attention: {
      proactive: true,
      talkativeness: 0.5,
      capacity: 1,
      refill_seconds: 60,
      minimum_interval_seconds: 15,
      reply_cooldown_seconds: 60,
    },
    debounce_seconds: 2,
    max_wait_seconds: 6,
    timeout: 300,
    max_steps: 24,
    shutdown_timeout: 30,
  },
  models: [
    {
      value: JSON.stringify(["mock", "mock-model"]),
      label: "Mock",
      available: true,
    },
  ],
  models_enabled: true,
  applied: true,
  running_settings: null,
};

async function signedIn(page: Page) {
  await page.route("**/api/auth/session", (route) =>
    route.fulfill({ json: { username: "admin" } }),
  );
}

async function mockOverview(page: Page) {
  await page.route("**/api/status", (route) =>
    route.fulfill({ json: instance }),
  );
  await page.route("**/api/maintenance/attention", (route) =>
    route.fulfill({ json: attention }),
  );
  await page.route("**/api/agent/settings", (route) =>
    route.fulfill({ json: agent }),
  );
}

test("logs in to an accessible run overview", async ({ page }) => {
  let authenticated = false;
  await page.route("**/api/auth/session", (route) =>
    route.fulfill(
      authenticated
        ? { json: { username: "admin" } }
        : { status: 401, json: { detail: "unauthorized" } },
    ),
  );
  await page.route("**/api/auth/login", (route) => {
    authenticated = true;
    return route.fulfill({ json: { username: "admin" } });
  });
  await mockOverview(page);

  await page.goto("/#/login");
  await expect(page.getByRole("heading", { name: "Apeiria" })).toBeVisible();
  await page.getByLabel("密码").fill("test-password");
  await page.getByRole("button", { name: "登录", exact: true }).click();
  await expect(page).toHaveURL(/\/run\/overview$/);
  await expect(page.getByRole("heading", { name: "运行概览" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "运行状态" })).toBeVisible();
  await expect(page.getByText("已就绪")).toBeVisible();
  await expect(page.getByText("待办读取失败")).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "快捷入口" })).toBeVisible();
  await expect(
    page.getByRole("link", { name: "QQ 10001 已连接" }),
  ).toBeVisible();
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(results.violations).toEqual([]);
  for (const width of [1280, 840, 600]) {
    await page.setViewportSize({ width, height: 900 });
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth > window.innerWidth,
      ),
    ).toBe(false);
  }
  await page.evaluate(() => {
    document.documentElement.style.fontSize = "32px";
  });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth > window.innerWidth,
    ),
  ).toBe(false);
});

const run = {
  run_id: "run-1",
  channel_id: 1,
  mode: "session",
  trigger: "message",
  outcome: "completed",
  started_at_ms: Date.UTC(2026, 10, 22, 8, 30) - 8_000,
  ended_at_ms: Date.UTC(2026, 10, 22, 8, 30),
  duration_ms: 8_000,
  retention_at_ms: Date.UTC(2026, 10, 22, 8, 30),
  inputs: [{ id: 1, channel_id: 1, seq: 1 }],
  interactions: [],
  task_sources: [],
  steps: [
    {
      step_id: "step-1",
      model: "mock-model",
      call_id: "call-1",
      status: "finished",
      finish: "complete",
      code: null,
      started_at_ms: Date.UTC(2026, 10, 22, 8, 30) - 7_000,
      ended_at_ms: Date.UTC(2026, 10, 22, 8, 30) - 3_000,
      tools: ["web.search"],
    },
  ],
  tools: [
    {
      owner: "web",
      name: "search",
      status: "success",
      started_at_ms: Date.UTC(2026, 10, 22, 8, 30) - 2_900,
      ended_at_ms: Date.UTC(2026, 10, 22, 8, 30) - 2_000,
    },
  ],
  deliveries: [{ status: "sent", code: null }],
};

test("shows a run summary before its process and survives mobile layout", async ({
  page,
}) => {
  await signedIn(page);
  await page.route("**/api/status", (route) =>
    route.fulfill({ json: instance }),
  );
  await page.route("**/api/agent/observations/runs?**", (route) =>
    route.fulfill({ json: [run] }),
  );
  await page.route("**/api/agent/observations/runs/run-1?**", (route) =>
    route.fulfill({
      json: { summary: run, timeline: { items: [], next_after: null } },
    }),
  );
  await page.route("**/api/agent/observations/runs/**/materials/**", (route) =>
    route.fulfill({
      json: {
        state: "available",
        format: "text",
        text: "示例执行材料",
        offset: 0,
        total: 6,
        next_offset: null,
        expires_at_ms: null,
      },
    }),
  );
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto("/#/ai/records/run-1");
  await expect(page.getByRole("heading", { name: "最近记录" })).toBeVisible();
  await expect(page.getByText("执行完成").last()).toBeVisible();
  await expect(page.getByText("已发送")).toBeVisible();
  const result = page.getByRole("heading", { name: "执行结果" });
  const process = page.getByRole("heading", { name: "过程" });
  expect((await result.boundingBox())!.y).toBeLessThan(
    (await process.boundingBox())!.y,
  );
  expect(
    (await new AxeBuilder({ page }).include("#workspace").analyze()).violations,
  ).toEqual([]);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole("link", { name: "返回执行记录" }).click();
  await page.getByRole("link", { name: /消息触发/ }).click();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth > window.innerWidth,
    ),
  ).toBe(false);
});

const channel = {
  id: 1,
  platform: "qq",
  bot: "bot-01",
  kind: "private",
  target: "user-42",
  parent: "",
  last_seq: 1,
  display_name: "值班同事",
};
const message = {
  id: 1,
  channel_id: 1,
  channel,
  seq: 1,
  direction: "in",
  sender: "alice",
  sender_name: "林岚",
  sender_kind: "user",
  sender_bot_confirmed: false,
  sender_nickname: null,
  platform_role: null,
  sender_title: null,
  recipient: null,
  segments: [],
  external_id: "external-1",
  reply_to: null,
  cleared: false,
  recalled: false,
  origin: { kind: "human", plugin: null, ref: null },
  text: "请核对这条消息。",
  sent_at_ms: Date.UTC(2026, 10, 22, 8, 4),
  created_at_ms: Date.UTC(2026, 10, 22, 8, 4),
  content: {
    mentions: { value: [], state: "complete", issues: [] },
    reply: { value: null, state: "complete", issues: [] },
    media: { value: [], state: "complete", issues: [] },
  },
};
const reply = {
  ...message,
  id: 2,
  seq: 2,
  direction: "out",
  sender: "bot",
  sender_name: "Apeiria",
  origin: { kind: "ai", plugin: null, ref: null },
  text: "已收到。",
  sent_at_ms: Date.UTC(2026, 10, 22, 8, 5),
  created_at_ms: Date.UTC(2026, 10, 22, 8, 5),
};

async function mockMessages(page: Page, messages = [message, reply]) {
  await signedIn(page);
  await page.route("**/api/messages/channels?**", (route) =>
    route.fulfill({ json: [channel] }),
  );
  await page.route("**/api/messages/channels/1", (route) =>
    route.fulfill({ json: channel }),
  );
  await page.route("**/api/messages/history?**", (route) =>
    route.fulfill({ json: messages }),
  );
  await page.route("**/api/messages/updates/stream?**", (route) =>
    route.fulfill({ contentType: "text/event-stream", body: ": ready\n\n" }),
  );
}

test("sends a message and opens its inline details", async ({ page }) => {
  await mockMessages(page);
  let sent: Record<string, unknown> | undefined;
  await page.route("**/api/messages/channels/1/send", async (route) => {
    sent = route.request().postDataJSON();
    await route.fulfill({ json: { status: "sent", messages: [], code: null } });
  });
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/#/messages/1");
  await expect(
    page.getByRole("heading", { name: channel.display_name }),
  ).toBeVisible();
  const input = page.locator('textarea[name="message"]');
  await expect(page.getByText("已收到。")).toBeVisible();
  await input.fill("收到，已核对。");
  await page.getByRole("button", { name: "发送", exact: true }).click();
  await expect(input).toHaveValue("");
  expect(sent).toMatchObject({ text: "收到，已核对。" });
  await page.getByRole("button", { name: "查看消息详情" }).first().click();
  const details = page.getByRole("region", { name: "消息 1 详情" });
  await expect(details).toBeVisible();
  await expect(details.getByText("投递", { exact: true })).toBeVisible();
  await expect(details.getByText("人类", { exact: true })).toHaveCount(0);
});

test("replays a message stream without duplicating rows", async ({ page }) => {
  await signedIn(page);
  await page.route("**/api/messages/channels?**", (route) =>
    route.fulfill({ json: [channel] }),
  );
  await page.route("**/api/messages/channels/1", (route) =>
    route.fulfill({ json: channel }),
  );
  await page.route("**/api/messages/history?**", (route) =>
    route.fulfill({ json: [message] }),
  );
  const streams: string[] = [];
  await page.route("**/api/messages/updates/stream?**", async (route) => {
    streams.push(route.request().url());
    if (streams.length === 1) {
      await route.fulfill({
        contentType: "text/event-stream",
        body: `id: 2:0\nevent: message\ndata: ${JSON.stringify(reply)}\n\n`,
      });
      return;
    }
    await route.fulfill({
      contentType: "text/event-stream",
      body: ": ready\n\n",
    });
  });
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto("/#/messages/1");
  await expect(page.getByText("已收到。")).toHaveCount(1);
  await expect
    .poll(() => streams.length, { timeout: 15_000 })
    .toBeGreaterThan(1);
  await expect(page.getByText("已收到。")).toHaveCount(1);
});

test("saves a model supplier and reports restart-required", async ({
  page,
}) => {
  await signedIn(page);
  let saved: SettingsView = {
    revision: "first",
    settings: emptySettings(),
    credentials: {},
    applied: true,
    running_enabled: false,
    restart_required: false,
  };
  await page.route("**/api/models/settings", async (route) => {
    if (route.request().method() === "PUT") {
      const update = route.request().postDataJSON();
      expect(update.expected_revision).toBe(saved.revision);
      saved = { ...saved, settings: update.settings, revision: "saved" };
    }
    await route.fulfill({ json: saved });
  });
  await page.route("**/api/models/catalog/presets", (route) =>
    route.fulfill({ json: [] }),
  );
  await page.route("**/api/models/embedding/models", (route) =>
    route.fulfill({
      json: [{ model: "embedding-small", dimensions: 1024, file_size_gb: 1.1 }],
    }),
  );
  await page.route("**/api/models/catalog?**", (route) =>
    route.fulfill({ json: { items: [], total: 0, offset: 0, limit: 20 } }),
  );
  await page.emulateMedia({ colorScheme: "dark", reducedMotion: "reduce" });
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/#/ai/models");
  const workspace = page.locator("#workspace");
  await expect(page.getByRole("heading", { name: "暂无供应商" })).toBeVisible();
  await page.getByRole("button", { name: "添加供应商" }).press("Enter");
  const name = page.getByRole("textbox", { name: "名称", exact: true });
  await expect(name).toBeFocused();
  await name.fill("工作室模型");
  const address = page.getByRole("textbox", { name: "服务地址", exact: true });
  await address.fill("not-a-url");
  await page.getByRole("button", { name: "保存设置" }).click();
  await expect(address).toHaveAttribute("aria-invalid", "true");
  await address.fill("https://models.example.test/v1");
  await expect(address).not.toHaveAttribute("aria-invalid", "true");
  await page.getByRole("button", { name: "添加模型" }).click();
  const picker = page.getByRole("alertdialog", { name: "添加模型" });
  const modelId = "reasoning-model-with-a-long-unbroken-deployment-id";
  const input = picker.getByRole("textbox", { name: "手动添加模型 ID" });
  await input.fill(modelId);
  await input.press("Enter");
  await expect(picker).toHaveCount(0);
  await page.getByRole("button", { name: "保存设置" }).click();
  await expect(page.getByText("模型设置已保存并应用。")).toBeVisible();
  expect(Object.values(saved.settings.suppliers)[0]?.models[modelId]?.id).toBe(
    modelId,
  );
  await page.setViewportSize({ width: 390, height: 820 });
  await page.evaluate(() => {
    document.documentElement.style.fontSize = "32px";
    document.documentElement.dir = "rtl";
  });
  await name.scrollIntoViewIfNeeded();
  await expect(name).toBeInViewport();
  expect(
    await workspace.evaluate(
      (element) => element.scrollWidth - element.clientWidth,
    ),
  ).toBeLessThanOrEqual(1);
  expect(
    (await new AxeBuilder({ page }).include("#workspace").analyze()).violations,
  ).toEqual([]);
});

test("keeps extension rows stable while opening desktop and mobile details", async ({
  page,
}) => {
  const plugin: ExtensionView = {
    id: "nonebot-plugin-example",
    kind: "plugin",
    origin: "extension",
    name: "示例插件",
    description: "",
    version: "1.2.0",
    enabled: true,
    runtime: "failed",
    variants: [],
    extras: { available: [], selected: [], editable: false },
    config: null,
    required_by: [],
    package_actions: ["update"],
    entry_actions: [],
  };
  const update: UpdateView = {
    package: plugin.id,
    source: "pypi",
    status: "available",
    current_version: "1.2.0",
    candidate_version: "1.3.0",
    current_revision: null,
    candidate_revision: null,
    reason: null,
  };
  await signedIn(page);
  await page.route("**/api/extensions/status", (route) =>
    route.fulfill({
      json: {
        environment: { initialized: true, healthy: true, problems: [] },
        unresolved: [],
        unresolved_error: null,
        inventory_error: null,
      },
    }),
  );
  await page.route("**/api/extensions/plugins", (route) =>
    route.fulfill({
      json: [
        plugin,
        {
          ...plugin,
          id: "other",
          name: "另一插件",
          version: null,
          runtime: "loaded",
        },
      ],
    }),
  );
  await page.route("**/api/extensions/updates", (route) =>
    route.fulfill({ json: [update] }),
  );
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/#/extensions/plugins");
  const list = page.getByRole("list", { name: "插件目录" });
  const row = list.getByRole("link", { name: /示例插件/ });
  await page.getByRole("button", { name: "检查更新", exact: true }).click();
  await expect(row.getByText("加载失败", { exact: true })).toBeVisible();
  await expect(row.getByText("可更新", { exact: true })).toBeVisible();
  await row.click();
  await expect(row).toHaveAttribute("aria-current", "page");
  await page.setViewportSize({ width: 390, height: 800 });
  await expect(list).toBeHidden();
  await page.getByRole("link", { name: "返回插件列表" }).click();
  await expect(page.getByRole("link", { name: /示例插件/ })).toBeVisible();
  await page.getByRole("link", { name: /示例插件/ }).press("Enter");
  await expect(
    page.getByRole("heading", { name: "示例插件", exact: true }),
  ).toBeVisible();
});

const snapshot = {
  head: "a".repeat(40),
  branch: "main",
  changes: [],
  revision: "b".repeat(64),
};
const release = {
  tag: "refs/tags/v1.3.0",
  version: "v1.3.0",
  prerelease: false,
  commit: { id: "c".repeat(40), subject: "Release", timestamp: 1763683200 },
  notes: "## 改进\n\n- 更快的启动",
  notes_source: "github-release",
  frontend: {
    url: "https://releases.test/ui.zip",
    sha256: "f".repeat(64),
    backend_version: "0.1.0",
    source_revision: "c".repeat(40),
  },
};
const record = {
  id: "d".repeat(32),
  channel: "stable",
  target_ref: release.tag,
  preview: {
    source: snapshot,
    target: release.commit,
    incoming: 3,
    outgoing: 0,
    changes: [],
    protected_paths: [],
    submodules: [],
    untracked_conflicts: [],
    branch: { name: "main", head: snapshot.head, upstream: "origin/main" },
  },
  frontend_kind: "release",
  frontend: release.frontend,
  frontend_dist: null,
  database_backup: null,
  previous_dist: null,
  phase: "prepared",
  token_expires_at: 9999999999,
  error: null,
  created_at: 1,
  updated_at: 1,
};

async function mockUpdates(page: Page) {
  await signedIn(page);
  await page.route("**/api/status", (route) =>
    route.fulfill({ json: instance }),
  );
  await page.route("**/api/updates/status", (route) =>
    route.fulfill({ json: snapshot }),
  );
  await page.route("**/api/updates/refs", (route) =>
    route.fulfill({
      json: [
        {
          name: "refs/remotes/origin/main",
          kind: "remote",
          object_id: "e".repeat(40),
        },
      ],
    }),
  );
  await page.route("**/api/updates/releases**", (route) =>
    route.fulfill({
      json: {
        remote: "origin",
        current: "开发构建 aaaaaaa",
        recommended: release.tag,
        fetched_at: 1763683200,
        stale: false,
        include_prerelease: false,
        refresh_error: null,
        releases: [release],
      },
    }),
  );
  await page.route("**/api/updates/preview", (route) =>
    route.fulfill({ json: { record, token: "t".repeat(32) } }),
  );
  await page.route("**/api/updates/*/apply", (route) =>
    route.fulfill({ json: record }),
  );
  await page.route("**/api/updates/progress/**", (route) =>
    route.fulfill({
      json: {
        id: record.id,
        phase: "applying",
        target_ref: release.tag,
        error: null,
        updated_at: 2,
        logs: ["正在切换源码"],
      },
    }),
  );
  await page.route("**/api/updates/attention", (route) =>
    route.fulfill({ json: [] }),
  );
  await page.route("**/api/frontend/status", (route) =>
    route.fulfill({
      json: {
        backend_version: "0.1.0",
        busy: false,
        source: "local",
        release_id: null,
        error: null,
      },
    }),
  );
  await page.route("**/api/maintenance/attention", (route) =>
    route.fulfill({ json: attention }),
  );
}

test("previews an update and confirms the service restart", async ({
  page,
}) => {
  await mockUpdates(page);
  await page.goto("/#/maintenance/system");
  await expect(page.getByText("开发构建 aaaaaaa")).toBeVisible();
  await expect(page.getByText("aaaaaaaaaaaa")).toHaveCount(0);
  await expect(page.getByRole("listbox", { name: "可用版本" })).toBeVisible();
  await expect(page.getByRole("option", { name: /v1\.3\.0/ })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  await expect(page.getByText("推荐", { exact: true })).toBeVisible();
  await expect(page.getByText("更快的启动")).toBeVisible();
  expect(
    (
      await new AxeBuilder({ page })
        .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
        .analyze()
    ).violations,
  ).toEqual([]);
  await page.getByRole("button", { name: "预览更新" }).click();
  await expect(page.getByText("更新预览")).toBeVisible();
  await page.getByRole("button", { name: "确认更新" }).click();
  const dialog = page.getByRole("alertdialog");
  await expect(dialog).toBeVisible();
  await expect(dialog.getByText("应用将停止服务")).toBeVisible();
  await expect(dialog.getByText("尝试自动回滚")).toBeVisible();
  await dialog.getByRole("button", { name: "取消" }).click();
  await expect(dialog).toHaveCount(0);
  for (const width of [1534, 840, 600]) {
    await page.setViewportSize({ width, height: 900 });
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth > window.innerWidth,
      ),
    ).toBe(false);
  }
});
