import { expect, it } from "vitest";
import { messageTimeline } from "./timeline";
import type { Message } from "./types";

function message(
  id: number,
  sender: string,
  minute: number,
  direction: "in" | "out" = "in",
): Message {
  return {
    id,
    sender,
    direction,
    sent_at_ms: Date.UTC(2026, 10, 22, 8, minute),
    created_at_ms: Date.UTC(2026, 10, 22, 8, minute),
  } as Message;
}

it("groups adjacent messages and inserts a date divider", () => {
  const entries = messageTimeline([
    message(1, "alice", 1),
    message(2, "alice", 2),
    message(3, "bob", 3),
    message(4, "bob", 20),
  ]);
  expect(entries[0]?.kind).toBe("date");
  expect(entries[1]).toMatchObject({
    kind: "message",
    first: true,
    last: false,
  });
  expect(entries[2]).toMatchObject({
    kind: "message",
    first: false,
    last: true,
  });
  expect(entries[3]).toMatchObject({
    kind: "message",
    first: true,
    last: true,
  });
  expect(entries[4]).toMatchObject({
    kind: "message",
    first: true,
    last: true,
  });
});

it("splits runs across direction changes and days", () => {
  const entries = messageTimeline([
    message(1, "alice", 1),
    message(2, "alice", 2, "out"),
    { ...message(3, "alice", 3), sent_at_ms: Date.UTC(2026, 10, 23, 8, 3) },
  ]);
  expect(entries.filter((entry) => entry.kind === "date")).toHaveLength(2);
  const messages = entries.filter((entry) => entry.kind === "message");
  expect(messages.map((entry) => entry.first)).toEqual([true, true, true]);
});

it("groups an exact five-minute gap and splits one millisecond later", () => {
  const first = message(1, "alice", 0);
  const exact = { ...message(2, "alice", 5) };
  const later = { ...message(3, "alice", 10) };
  later.sent_at_ms = exact.sent_at_ms! + 5 * 60 * 1000 + 1;
  const same = messageTimeline([first, exact]).filter(
    (entry) => entry.kind === "message",
  );
  expect(same.map((entry) => entry.first)).toEqual([true, false]);
  const split = messageTimeline([first, later]).filter(
    (entry) => entry.kind === "message",
  );
  expect(split.map((entry) => entry.first)).toEqual([true, true]);
  expect(messageTimeline([])).toEqual([]);
});

it("uses created_at_ms when a native sent timestamp is unavailable", () => {
  const value = { ...message(1, "alice", 1) };
  value.sent_at_ms = null;
  const entries = messageTimeline([value]);
  expect(entries[0]?.kind).toBe("date");
  expect(entries[1]).toMatchObject({ kind: "message", first: true });
});
