import { createMarkdown } from "@/shared/lib/markdown";

const parser = createMarkdown();
/** Unindent paired examples under docstring labels without changing ordinary Markdown. */
function examples(source: string): string {
  const lines = source.replace(/\r\n?/g, "\n").split("\n");
  const literal = parser
    .parse(source, {})
    .filter((token) => token.type === "fence" || token.type === "code_block")
    .map((token) => token.map!);
  for (let index = 1; index < lines.length; index++) {
    const opening = /^( {4,})(`{3,}|~{3,})([^`~]*)$/.exec(lines[index]!);
    if (literal.some(([start, end]) => index >= start && index < end)) continue;
    if (!opening || !/^\S.*[:：]$/.test(lines[index - 1]!.trimEnd())) continue;
    const prefix = opening[1]!,
      fence = opening[2]!;
    let end = index + 1;
    for (; end < lines.length; end++) {
      if (!lines[end]!.trim()) continue;
      if (!lines[end]!.startsWith(prefix)) break;
      const closing = lines[end]!.slice(prefix.length).trim();
      if (
        closing.length >= fence.length &&
        [...closing].every((char) => char === fence[0])
      )
        break;
    }
    const closing = lines[end]?.startsWith(prefix)
      ? lines[end]!.slice(prefix.length).trim()
      : "";
    if (
      closing.length < fence.length ||
      ![...closing].every((char) => char === fence[0])
    )
      continue;
    for (let row = index; row <= end; row++)
      lines[row] = lines[row]!.trim() ? lines[row]!.slice(prefix.length) : "";
    index = end;
  }
  return lines.join("\n");
}

const RST_ROLE =
  /\{([A-Za-z0-9_-]+)\}`([^`\n]+)`|:([A-Za-z0-9_-]+):`([^`\n]+)`/g;
/** Strip Sphinx-only role syntax while preserving the referenced name as code. */
function normalizeLine(line: string): string {
  return line.replace(
    RST_ROLE,
    (_match, _braceRole, braceTarget, _colonRole, colonTarget) => {
      const target = String(braceTarget ?? colonTarget ?? "")
        .replace(/^~/, "")
        .trim();
      return target ? `\`${target}\`` : "";
    },
  );
}

/** Convert the small RST subset used by native docstrings into Markdown. */
function normalizeRst(source: string): string {
  const lines = source.replace(/\r\n?/g, "\n").split("\n");
  let fence: string | undefined;
  return lines
    .map((line) => {
      const marker = /^\s*(`{3,}|~{3,})/.exec(line);
      if (marker) {
        const token = marker[1]!;
        if (!fence) fence = token;
        else if (token[0] === fence[0] && token.length >= fence.length)
          fence = undefined;
        return line;
      }
      if (fence) return line;
      const directive = /^\s*:::\s*([A-Za-z0-9_-]+)?\s*(.*?)\s*$/.exec(line);
      if (directive)
        return directive[2] ? `**${directive[2]}**` : "";
      return normalizeLine(line);
    })
    .join("\n");
}

/** Render documentation through the fixed parser; plugin-provided HTML stays text. */
export function markdown(source: string): string {
  return parser.render(examples(normalizeRst(source)));
}
/** Keep field hints to their first paragraph while the complete document stays available. */
export function descriptionSummary(source: string): string {
  const first = normalizeRst(source).trim().split(/\n\s*\n/, 1)[0] || "";
  const tokens = parser.parse(first, {});
  const inline = tokens.find((token) => token.type === "inline");
  return inline
    ? parser.renderer
        .renderInlineAsText(inline.children || [], parser.options, {})
        .trim()
    : tokens.find((token) => token.content)?.content.trim() || "";
}
