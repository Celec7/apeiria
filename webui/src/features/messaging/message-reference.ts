import type { Message } from "./types";

/** Summarize retained content without displaying cleared or recalled text. */
export function referenceText(
  message: Message | undefined,
  failed: boolean,
): string {
  if (!message) return failed ? "引用暂时无法读取" : "消息不可用";
  if (message.cleared) return "正文已清理";
  if (message.recalled) return "消息已撤回";
  return message.text?.slice(0, 120) || "没有文本内容";
}
