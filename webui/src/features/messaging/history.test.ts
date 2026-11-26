import { afterEach, describe, expect, it, vi } from "vitest";
import { defineComponent, h } from "vue";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createApplication } from "@/app/application";
import { TestStream as Stream } from "@/shared/test/events";
import { useHistory } from "./history";
import type { Message } from "./types";
const wrappers: VueWrapper[] = [];
afterEach(() => {
  wrappers.splice(0).forEach((wrapper) => wrapper.unmount());
  vi.unstubAllGlobals();
  Stream.instances = [];
});
function message(id: number): Message {
  return {
    id,
    channel_id: 9,
    external_id: `external-${id}`,
    recalled: false,
  } as Message;
}
function history() {
  vi.stubGlobal("EventSource", Stream);
  const app = createApplication();
  app.account.value = { username: "admin" };
  const request = vi.spyOn(app, "request").mockResolvedValue([message(10)]);
  let state!: ReturnType<typeof useHistory>;
  const wrapper = mount(
    defineComponent({
      setup() {
        state = useHistory(app, 9);
        return () => h("div");
      },
    }),
  );
  wrappers.push(wrapper);
  return { state, request, app, wrapper };
}
describe("durable message reading", () => {
  it("bounds live messages, applies recalls separately, and ignores released sources", async () => {
    const { state, request, wrapper } = history();
    await state.read();
    const stream = Stream.instances[0]!;
    expect(stream.url).toContain("after=10&recall_after=0");
    for (let id = 11; id <= 75; id++) stream.emit("message", message(id));
    stream.emit("recall", {
      id: 300,
      channel_id: 9,
      external_id: "external-75",
    });
    stream.emit("message", message(75));
    expect(state.messages.value).toHaveLength(50);
    expect(state.messages.value.at(-1)!.recalled).toBe(true);
    state.query.value = "%_literal";
    request.mockResolvedValueOnce([message(5)]);
    await state.read();
    expect(stream.closed).toBe(true);
    expect(state.mode.value).toBe("search");
    expect(decodeURIComponent(request.mock.calls.at(-1)![0])).toContain(
      "query=%_literal",
    );
    stream.emit("message", message(76));
    expect(state.messages.value.map((item) => item.id)).toEqual([5]);
    request.mockResolvedValueOnce([message(76)]);
    await state.read(false, true);
    const latest = Stream.instances.at(-1)!;
    wrapper.unmount();
    expect(latest.closed).toBe(true);
    latest.emit("message", message(77));
    expect(state.messages.value.map((item) => item.id)).toEqual([76]);
  });
  it("uses the applied search when reading an earlier page and preserves the last page at the beginning", async () => {
    const { state, request } = history();
    state.query.value = "first";
    await state.read();
    state.query.value = "unsubmitted";
    request.mockResolvedValueOnce([]);
    await state.read(true);
    const params = new URL(request.mock.calls.at(-1)![0], "http://test")
      .searchParams;
    expect(params.get("query")).toBe("first");
    expect(params.get("before")).toBe("10");
    expect(state.messages.value.map((item) => item.id)).toEqual([10]);
    expect(state.more.value).toBe(false);
    expect(Stream.instances).toHaveLength(0);
  });
  it("stops on a server error and expires revoked stream sessions", async () => {
    const { state, app } = history();
    await state.read();
    const stream = Stream.instances.at(-1)!;
    stream.onerror!(
      new MessageEvent("error", {
        data: JSON.stringify({ detail: "unavailable" }),
      }),
    );
    expect(stream.closed).toBe(true);
    expect(state.error.value).toBe("unavailable");
    await state.read(false, true);
    const fresh = Stream.instances.at(-1)!;
    fresh.emit("session", {});
    expect(fresh.closed).toBe(true);
    expect(app.account.value).toBeNull();
  });
  it("ignores a history response arriving after the owner is disposed", async () => {
    const { state, request, wrapper } = history();
    let resolve!: (value: Message[]) => void;
    request.mockImplementationOnce(
      () =>
        new Promise((done) => {
          resolve = done;
        }),
    );
    const pending = state.read();
    wrapper.unmount();
    expect(request.mock.calls[0]![1]!.signal!.aborted).toBe(true);
    resolve([message(10)]);
    await pending;
    await flushPromises();
    expect(state.messages.value).toEqual([]);
    expect(Stream.instances).toHaveLength(0);
  });
});

it("keeps the visible chat window while prepending bounded older messages", async () => {
  vi.stubGlobal("EventSource", Stream);
  const app = createApplication();
  const request = vi
    .spyOn(app, "request")
    .mockResolvedValueOnce(
      Array.from({ length: 50 }, (_, index) => message(index + 101)),
    );
  let state!: ReturnType<typeof useHistory>;
  const wrapper = mount(
    defineComponent({
      setup() {
        state = useHistory(app, 9, { appendOlder: true });
        return () => h("div");
      },
    }),
  );
  wrappers.push(wrapper);
  await state.read();
  request.mockResolvedValueOnce(
    Array.from({ length: 50 }, (_, index) => message(index + 51)),
  );
  await state.read(true);
  expect(state.messages.value.map((item) => item.id)).toEqual(
    Array.from({ length: 100 }, (_, index) => index + 51),
  );
  expect(state.mode.value).toBe("older");
  expect(Stream.instances[0]!.closed).toBe(true);
  request.mockResolvedValueOnce(
    Array.from({ length: 50 }, (_, index) => message(index + 1)),
  );
  await state.read(true);
  expect(state.messages.value).toHaveLength(150);
  request.mockResolvedValueOnce([message(0)]);
  await state.read(true);
  expect(state.messages.value).toHaveLength(150);
  expect(state.messages.value[0]!.id).toBe(0);
  expect(state.messages.value.at(-1)!.id).toBe(149);
});

it("returns to a newer historical page without reapplying an unfinished search", async () => {
  const { state, request } = history();
  state.query.value = "applied";
  await state.read();
  state.query.value = "draft";
  request.mockResolvedValueOnce([message(5)]);
  await state.read(true);
  expect(state.messages.value.map((item) => item.id)).toEqual([5]);
  state.newer();
  expect(state.messages.value.map((item) => item.id)).toEqual([10]);
  expect(state.appliedQuery.value).toBe("applied");
  expect(state.query.value).toBe("draft");
  expect(state.mode.value).toBe("search");
});
