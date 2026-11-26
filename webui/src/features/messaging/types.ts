import { formatDateTime } from "@/shared/lib/format";

export type Kind = "private" | "group" | "guild" | "channel";
export interface ChannelKey {
  platform: string;
  bot: string;
  kind: Kind;
  target: string;
  parent: string;
}
export interface Channel extends ChannelKey {
  id: number;
  last_seq: number;
  display_name?: string;
  avatar_url?: string | null;
  archived?: boolean;
}
export interface Projection<T> {
  value: T;
  state: "complete" | "partial" | "unsupported";
  issues: { path: number[]; reason: string }[];
}
export interface Media {
  kind: "image" | "voice" | "audio" | "video" | "file";
  path: number[];
  source: "platform" | "attachment";
  id: string | null;
  url: string | null;
  name: string | null;
  media_type: string | null;
  size: number | null;
}
export interface Message {
  id: number;
  channel_id: number;
  channel: ChannelKey;
  seq: number;
  direction: "in" | "out";
  sender: string;
  sender_kind: "user" | "bot" | "unknown";
  sender_bot_confirmed: boolean;
  sender_name: string | null;
  sender_nickname?: string | null;
  sender_avatar?: string | null;
  platform_role?: string | null;
  sender_title?: string | null;
  recipient: { id: string; kind: string; name: string | null } | null;
  origin: {
    kind: "human" | "plugin" | "ai" | "system" | "unknown";
    plugin: string | null;
    ref: string | null;
  };
  text: string;
  segments: { type: string; data: Record<string, unknown> }[];
  external_id: string | null;
  sent_at_ms: number | null;
  reply_to: string | null;
  created_at_ms: number;
  cleared: boolean;
  recalled: boolean;
  content: {
    mentions: Projection<
      {
        kind: string;
        target: string | null;
        namespace: string | null;
        path: number[];
      }[]
    >;
    reply: Projection<{
      target: string;
      channel: ChannelKey;
      namespace: string;
    } | null>;
    media: Projection<Media[]>;
  };
}
export interface Recall {
  id: number;
  channel_id: number;
  external_id: string;
}
export interface Observation {
  kind: "event" | "api";
  payload: Record<string, unknown> | null;
  omitted: "size" | "encoding" | null;
}
export interface Attachment {
  id: string;
  name: string;
  size: number;
  sha256: string;
  media_type: string;
  source: "upload" | "cache";
  created_at_ms: number;
}
export interface AttachmentPage {
  items: Attachment[];
  after: string | null;
}
export const kinds: Record<Kind, string> = {
  private: "私聊",
  group: "群聊",
  guild: "服务器",
  channel: "频道",
};
export function address(channel: ChannelKey) {
  return `${channel.platform} · Bot ${channel.bot} · ${kinds[channel.kind]} ${channel.parent ? `${channel.parent} / ` : ""}${channel.target}`;
}
export function channelLabel(channel: Channel) {
  return channel.display_name || channel.target;
}
export function identity(value: unknown): number | undefined {
  if (typeof value !== "string" || !/^[1-9]\d*$/.test(value)) return;
  const number = Number(value);
  return Number.isSafeInteger(number) ? number : undefined;
}
export function time(value: number | null) {
  return value === null ? "未知" : formatDateTime(value);
}
