import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { AlertTriangle } from "lucide-react";
import { type BlockNode, type InlineNode, parseMarkdown } from "@/lib/markdown";

function Inline({ nodes }: { nodes: InlineNode[] }): ReactNode {
  return nodes.map((node, i) => {
    if (node.type === "text") return node.text;
    if (node.type === "bold") return <strong key={i}><Inline nodes={node.children} /></strong>;
    return (
      <a key={i} href={node.href} target="_blank" rel="noopener noreferrer nofollow" className="font-semibold text-primary underline underline-offset-2">
        {node.text}
      </a>
    );
  });
}

const HEADINGS = { 2: "h2", 3: "h3", 4: "h4" } as const;

/** Tableau dans une zone à défilement horizontal, atteignable au clavier, pour les petits écrans. */
function Table({ block }: { block: Extract<BlockNode, { type: "table" }> }) {
  const { t } = useTranslation();
  return (
    <div role="region" aria-label={t("markdown.tableRegion")} tabIndex={0} className="-mx-1 overflow-x-auto rounded-xl border focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
      <table className="w-full min-w-[28rem] border-collapse text-left text-sm">
        <thead className="bg-muted">
          <tr>
            {block.header.map((cell, i) => (
              <th key={i} scope="col" className="px-3 py-2 font-semibold">
                <Inline nodes={cell} />
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {block.rows.map((row, r) => (
            <tr key={r} className="border-t align-top">
              {row.map((cell, c) => (
                <td key={c} className="px-3 py-2">
                  <Inline nodes={cell} />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Block({ block, promoteHeadings }: { block: BlockNode; promoteHeadings?: boolean }) {
  if (block.type === "heading") {
    const level = promoteHeadings ? (Math.max(2, block.level - 1) as 2 | 3 | 4) : block.level;
    const Tag = HEADINGS[level];
    return <Tag className="pt-2 font-display text-lg font-bold"><Inline nodes={block.children} /></Tag>;
  }
  if (block.type === "list") {
    const Tag = block.ordered ? "ol" : "ul";
    return (
      <Tag className={block.ordered ? "ml-5 list-decimal space-y-1" : "ml-5 list-disc space-y-1"}>
        {block.items.map((item, i) => (
          <li key={i}><Inline nodes={item} /></li>
        ))}
      </Tag>
    );
  }
  if (block.type === "table") return <Table block={block} />;
  if (block.type === "quote") {
    return (
      <aside className="flex gap-3 rounded-xl border border-amber-500/60 bg-amber-50 p-4 text-amber-950 dark:bg-amber-950/40 dark:text-amber-100">
        <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-amber-600 dark:text-amber-400" aria-hidden />
        <p className="font-medium"><Inline nodes={block.children} /></p>
      </aside>
    );
  }
  return <p><Inline nodes={block.children} /></p>;
}

/** Rendu d'un Markdown minimal (titres, gras, listes, citations, tableaux, liens http(s)/mailto) ; React échappe tout le texte. */
/**
 * `promoteHeadings` : quand le titre `#` du document est déjà sorti en h1 par la page, `##` devient h2
 * (et non h3), pour une hiérarchie de titres sans trou.
 */
export function SafeMarkdown({ source, promoteHeadings }: { source: string; promoteHeadings?: boolean }) {
  return (
    <div className="space-y-3 text-sm leading-relaxed">
      {parseMarkdown(source).map((block, i) => (
        <Block key={i} block={block} promoteHeadings={promoteHeadings} />
      ))}
    </div>
  );
}
