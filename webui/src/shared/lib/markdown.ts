import MarkdownIt from "markdown-it";

/** Create a Markdown parser that never loads remote images or renders raw HTML. */
export function createMarkdown() {
  const parser = new MarkdownIt({
    html: false,
    linkify: false,
    typographer: false,
  });
  const validLink = parser.validateLink.bind(parser);
  parser.validateLink = (url) =>
    validLink(url) &&
    (!/^[a-z][a-z\d+.-]*:/i.test(url) || /^(https?:|mailto:)/i.test(url));
  parser.renderer.rules.link_open = (
    tokens,
    index,
    options,
    _env,
    renderer,
  ) => {
    const token = tokens[index]!;
    token.attrSet("target", "_blank");
    token.attrSet("rel", "noopener noreferrer");
    return renderer.renderToken(tokens, index, options);
  };
  parser.renderer.rules.image = (tokens, index, options, env, renderer) => {
    const alt = renderer.renderInlineAsText(
      tokens[index]!.children || [],
      options,
      env,
    );
    return parser.utils.escapeHtml(alt ? `[图片：${alt}]` : "[图片]");
  };
  parser.renderer.rules.table_open = (tokens, index, options, _env, renderer) =>
    `<div class="table-scroll" tabindex="0" role="region" aria-label="表格">${renderer.renderToken(tokens, index, options)}`;
  parser.renderer.rules.table_close = (
    tokens,
    index,
    options,
    _env,
    renderer,
  ) => `${renderer.renderToken(tokens, index, options)}</div>`;
  return parser;
}
