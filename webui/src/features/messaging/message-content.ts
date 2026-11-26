import type { Media, Message } from "./types";

export type ChatPart =
  { type: "text"; text: string } | { type: "media"; media: Media };

/** Preserve the order of WebChat text and media without discarding projections. */
export function chatParts(message: Message): ChatPart[] {
  const media = message.content.media.value;
  const segments = message.segments || [];
  const text = segments
    .filter((part) => part.type === "text")
    .map((part) => part.data.text);
  const canOrder =
    media.length > 0 &&
    segments.length > 0 &&
    text.every((part) => typeof part === "string") &&
    text.join("") === message.text &&
    media.every(
      (item) =>
        item.path.length === 1 &&
        Number.isInteger(item.path[0]) &&
        segments[item.path[0]!],
    );
  if (!canOrder)
    return [
      ...(message.text ? [{ type: "text" as const, text: message.text }] : []),
      ...media.map((item) => ({ type: "media" as const, media: item })),
    ];
  const result: ChatPart[] = [];
  const byIndex = new Map<number, Media[]>();
  for (const item of media) {
    const index = item.path[0]!;
    const items = byIndex.get(index) ?? [];
    items.push(item);
    byIndex.set(index, items);
  }
  let pending = "";
  segments.forEach((segment, index) => {
    if (segment.type === "text") pending += segment.data.text as string;
    for (const item of byIndex.get(index) ?? []) {
      if (pending) result.push({ type: "text", text: pending });
      pending = "";
      result.push({ type: "media", media: item });
    }
  });
  if (pending) result.push({ type: "text", text: pending });
  return result;
}
