import type { Message } from "./types";

const date = new Intl.DateTimeFormat("zh-CN", {
  year: "numeric",
  month: "long",
  day: "numeric",
});
const groupWindow = 5 * 60 * 1000;

export type TimelineEntry =
  | { kind: "date"; key: string; label: string }
  | {
      kind: "message";
      key: string;
      message: Message;
      first: boolean;
      last: boolean;
    };

function timestamp(message: Message) {
  return message.sent_at_ms ?? message.created_at_ms;
}

function dayKey(value: number) {
  const dateValue = new Date(value);
  return `${dateValue.getFullYear()}-${dateValue.getMonth()}-${dateValue.getDate()}`;
}

/** Build date dividers and run boundaries for one chronological message page. */
export function messageTimeline(messages: readonly Message[]): TimelineEntry[] {
  const entries: TimelineEntry[] = [];
  let previous: Message | undefined;
  let currentDate = "";
  for (const message of messages) {
    const instant = timestamp(message);
    const messageDate = dayKey(instant);
    if (messageDate !== currentDate) {
      currentDate = messageDate;
      entries.push({
        kind: "date",
        key: `date-${messageDate}`,
        label: date.format(instant),
      });
    }
    const sameRun =
      previous !== undefined &&
      previous.direction === message.direction &&
      previous.sender === message.sender &&
      dayKey(timestamp(previous)) === messageDate &&
      instant - timestamp(previous) <= groupWindow;
    if (sameRun) {
      const prior = entries.at(-1);
      if (prior?.kind === "message") prior.last = false;
    }
    entries.push({
      kind: "message",
      key: `message-${message.id}`,
      message,
      first: !sameRun,
      last: true,
    });
    previous = message;
  }
  return entries;
}
