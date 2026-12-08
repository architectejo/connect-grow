import { useTranslation } from "react-i18next";
import { Ban, CheckCircle2, Clock, FileUp, MinusCircle, XCircle, type LucideIcon } from "lucide-react";
import type { NameChangeStatus } from "@/api/types";
import { cn } from "@/lib/utils";

const STATUS: Record<NameChangeStatus, { icon: LucideIcon; tone: string }> = {
  DOCUMENTS_REQUIRED: { icon: FileUp, tone: "bg-warning/15 text-foreground" },
  PENDING_REVIEW: { icon: Clock, tone: "bg-warning/15 text-foreground" },
  COMPLETED: { icon: CheckCircle2, tone: "bg-success/10 text-success" },
  REJECTED: { icon: XCircle, tone: "bg-destructive/10 text-destructive" },
  CANCELLED: { icon: Ban, tone: "bg-muted text-muted-foreground" },
  VOID: { icon: MinusCircle, tone: "bg-muted text-muted-foreground" },
};

/** Statut d'une demande de modification du nom : icône et texte, jamais la couleur seule (spec L1-17 §9.6). */
export function NameChangeStatusBadge({ status }: { status: NameChangeStatus }) {
  const { t } = useTranslation();
  const { icon: Icon, tone } = STATUS[status] ?? STATUS.VOID;
  return (
    <span className={cn("inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-semibold", tone)}>
      <Icon className="h-3.5 w-3.5" aria-hidden />
      {t(`nameChange.status.${status}`, { defaultValue: status })}
    </span>
  );
}
