import { createMarkdown } from "@/shared/lib/markdown";
const parser = createMarkdown();
parser.set({ breaks: true });
/** Render chat text safely while preserving the original message in storage. */
export function renderMessage(source: string) {
  return parser.render(source);
}
