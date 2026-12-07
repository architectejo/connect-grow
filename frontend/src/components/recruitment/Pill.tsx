import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

/** Pastille de statut : le texte dit toujours l'état (jamais la couleur seule). */
export function Pill({ tone, children, className }: { tone: string; children: ReactNode; className?: string }) {
  return <span className={cn("inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-xs font-semibold", tone, className)}>{children}</span>;
}
