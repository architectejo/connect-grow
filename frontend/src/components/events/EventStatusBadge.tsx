import { useTranslation } from "react-i18next";
import type { EventStatus } from "@/api/types";
import { badgeVariants } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

const TONE: Record<EventStatus, string> = {
  DRAFT: "bg-muted text-foreground",
  PUBLISHED: "bg-success/10 text-success",
  POSTPONED: "bg-sun/20 text-foreground",
  CANCELLED: "bg-destructive/10 text-destructive",
};

/** Statut de l'ÉVÉNEMENT (indépendant de celui des commandes et des billets, règle 8). */
export function EventStatusBadge({ status, className }: { status: EventStatus; className?: string }) {
  const { t } = useTranslation();
  return (
    <span className={cn(badgeVariants({ variant: "outline" }), "border-transparent", TONE[status], className)}>
      {t(`events.status.${status}`)}
    </span>
  );
}
