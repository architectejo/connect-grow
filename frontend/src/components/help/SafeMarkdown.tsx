import type { ReactNode } from "react";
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

function Block({ block }: { block: BlockNode }) {
  if (block.type === "heading") {
    const Tag = HEADINGS[block.level];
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
  return <p><Inline nodes={block.children} /></p>;
}

/** Rendu d'un Markdown minimal (titres, gras, listes, liens http(s)/mailto) ; React échappe tout le texte. */
export function SafeMarkdown({ source }: { source: string }) {
  return (
    <div className="space-y-3 text-sm leading-relaxed">
      {parseMarkdown(source).map((block, i) => (
        <Block key={i} block={block} />
      ))}
    </div>
  );
}
