/** Mini-Markdown sûr : on produit un arbre de données (jamais de HTML), rendu ensuite par React qui échappe le texte. */

export type InlineNode =
  | { type: "text"; text: string }
  | { type: "bold"; children: InlineNode[] }
  | { type: "link"; href: string; text: string };

export type BlockNode =
  | { type: "heading"; level: 2 | 3 | 4; children: InlineNode[] }
  | { type: "paragraph"; children: InlineNode[] }
  | { type: "list"; ordered: boolean; items: InlineNode[][] }
  /** Citation `> …` : rendue comme un encadré d'avertissement (ex. « À valider par un juriste »). */
  | { type: "quote"; children: InlineNode[] }
  /** Tableau `| a | b |` dont la deuxième ligne est le séparateur `|---|---|`. */
  | { type: "table"; header: InlineNode[][]; rows: InlineNode[][][] };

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

/** Cellules d'une ligne de tableau `| a | b |` (les barres de début et de fin sont facultatives). */
function splitRow(line: string): string[] {
  return line.replace(/^\|/, "").replace(/\|$/, "").split("|").map((cell) => cell.trim());
}

const TABLE_SEPARATOR_RE = /^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?$/;

export function parseMarkdown(source: string): BlockNode[] {
  const blocks: BlockNode[] = [];
  let paragraph: string[] = [];
  let quote: string[] = [];
  let list: { ordered: boolean; items: InlineNode[][] } | null = null;
  let table: { header: InlineNode[][]; rows: InlineNode[][][] } | null = null;
  const flushParagraph = () => {
    if (paragraph.length) blocks.push({ type: "paragraph", children: parseInline(paragraph.join(" ")) });
    paragraph = [];
  };
  const flushQuote = () => {
    if (quote.length) blocks.push({ type: "quote", children: parseInline(quote.join(" ")) });
    quote = [];
  };
  const flushList = () => {
    if (list) blocks.push({ type: "list", ...list });
    list = null;
  };
  const flushTable = () => {
    if (table) blocks.push({ type: "table", ...table });
    table = null;
  };
  const flushAll = () => {
    flushParagraph();
    flushQuote();
    flushList();
    flushTable();
  };

  const lines = source.replace(/\r\n?/g, "\n").split("\n").map((l) => l.trim());
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    const heading = /^(#{1,3})\s+(.+)$/.exec(line);
    const bullet = /^[-*]\s+(.+)$/.exec(line);
    const numbered = /^\d+[.)]\s+(.+)$/.exec(line);
    const quoted = /^>\s?(.*)$/.exec(line);
    const isRow = line.startsWith("|");
    if (!line) {
      flushAll();
    } else if (table && isRow) {
      table.rows.push(splitRow(line).map(parseInline));
    } else if (isRow && TABLE_SEPARATOR_RE.test(lines[i + 1] ?? "")) {
      // Début de tableau : ligne d'en-tête suivie du séparateur (sauté)
      flushAll();
      table = { header: splitRow(line).map(parseInline), rows: [] };
      i += 1;
    } else if (quoted) {
      flushParagraph();
      flushList();
      flushTable();
      if (quoted[1].trim()) quote.push(quoted[1].trim());
    } else if (heading) {
      flushAll();
      // Le titre de la page est déjà un h1 : # devient h2.
      blocks.push({ type: "heading", level: (heading[1].length + 1) as 2 | 3 | 4, children: parseInline(heading[2]) });
    } else if (bullet || numbered) {
      flushParagraph();
      flushQuote();
      flushTable();
      const ordered = !!numbered;
      if (list && list.ordered !== ordered) flushList();
      list ??= { ordered, items: [] };
      list.items.push(parseInline((bullet ?? numbered)![1]));
    } else {
      flushList();
      flushQuote();
      flushTable();
      paragraph.push(line);
    }
  }
  flushAll();
  return blocks;
}
