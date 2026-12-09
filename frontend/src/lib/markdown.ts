/** Mini-Markdown sûr : on produit un arbre de données (jamais de HTML), rendu ensuite par React qui échappe le texte. */

export type InlineNode =
  | { type: "text"; text: string }
  | { type: "bold"; children: InlineNode[] }
  | { type: "link"; href: string; text: string };

export type BlockNode =
  | { type: "heading"; level: 2 | 3 | 4; children: InlineNode[] }
  | { type: "paragraph"; children: InlineNode[] }
  | { type: "list"; ordered: boolean; items: InlineNode[][] };

/** Seuls http(s) et mailto sont admis ; tout le reste (javascript:, data:, etc.) n'est pas un lien. */
export function safeHref(raw: string): string | null {
  const value = raw.trim();
  if (/\s/.test(value) || [...value].some((c) => c.charCodeAt(0) < 32 || c.charCodeAt(0) === 127)) return null;
  if (/^https?:\/\/[^\s/]+/i.test(value) || /^mailto:[^\s@]+@[^\s@]+$/i.test(value)) return value;
  return null;
}

const INLINE_RE = /\*\*([^*]+)\*\*|\[([^\]]+)\]\(((?:[^()\s]|\([^()\s]*\))*)\)/;

export function parseInline(input: string): InlineNode[] {
  const nodes: InlineNode[] = [];
  let rest = input;
  while (rest) {
    const match = INLINE_RE.exec(rest);
    if (!match) {
      nodes.push({ type: "text", text: rest });
      break;
    }
    if (match.index > 0) nodes.push({ type: "text", text: rest.slice(0, match.index) });
    if (match[1] !== undefined) {
      nodes.push({ type: "bold", children: [{ type: "text", text: match[1] }] });
    } else {
      const href = safeHref(match[3]);
      // Lien refusé : on garde le libellé en texte simple.
      nodes.push(href ? { type: "link", href, text: match[2] } : { type: "text", text: match[2] });
    }
    rest = rest.slice(match.index + match[0].length);
  }
  return nodes;
}

export function parseMarkdown(source: string): BlockNode[] {
  const blocks: BlockNode[] = [];
  let paragraph: string[] = [];
  let list: { ordered: boolean; items: InlineNode[][] } | null = null;
  const flushParagraph = () => {
    if (paragraph.length) blocks.push({ type: "paragraph", children: parseInline(paragraph.join(" ")) });
    paragraph = [];
  };
  const flushList = () => {
    if (list) blocks.push({ type: "list", ...list });
    list = null;
  };

  for (const rawLine of source.replace(/\r\n?/g, "\n").split("\n")) {
    const line = rawLine.trim();
    const heading = /^(#{1,3})\s+(.+)$/.exec(line);
    const bullet = /^[-*]\s+(.+)$/.exec(line);
    const numbered = /^\d+[.)]\s+(.+)$/.exec(line);
    if (!line) {
      flushParagraph();
      flushList();
    } else if (heading) {
      flushParagraph();
      flushList();
      // Le titre de la page est déjà un h1 : # devient h2.
      blocks.push({ type: "heading", level: (heading[1].length + 1) as 2 | 3 | 4, children: parseInline(heading[2]) });
    } else if (bullet || numbered) {
      flushParagraph();
      const ordered = !!numbered;
      if (list && list.ordered !== ordered) flushList();
      list ??= { ordered, items: [] };
      list.items.push(parseInline((bullet ?? numbered)![1]));
    } else {
      flushList();
      paragraph.push(line);
    }
  }
  flushParagraph();
  flushList();
  return blocks;
}
