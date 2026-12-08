import { useTranslation } from "react-i18next";
import { Archive, Ban, Hourglass, Moon, PauseCircle, type LucideIcon } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { organizationBadgeKinds, organizationStates, type OrganizationBadgeKind } from "@/lib/organization-state";
import { cn } from "@/lib/utils";

const ICONS: Record<OrganizationBadgeKind, LucideIcon> = {
  SUSPENDED: PauseCircle,
  ARCHIVED: Archive,
  CLOSING: Hourglass,
  DORMANT: Moon,
  RESTRICTED: Ban,
};

interface OrganizationStatusBadgeProps {
  status: OrganizationBadgeKind;
  className?: string;
}

/**
 * Un état d'une organisation (cycle de vie, suspension ou restriction ciblée). Le texte est toujours présent avec l'icône
 * (jamais la couleur seule) ; volontairement distinct de `StatusBadge`, réservé à « Sponsorisé » et aux mentions de promotion (règle 5).
 */
export function OrganizationStatusBadge({ status, className }: OrganizationStatusBadgeProps) {
  const { t } = useTranslation();
  const label = t(`org.status.${status}`);
  const Icon = ICONS[status];
  return (
    <Badge variant="outline" role="img" aria-label={t("org.status.aria", { status: label })} className={cn("gap-1 whitespace-nowrap", className)}>
      <Icon className="h-3 w-3" aria-hidden />
      {label}
    </Badge>
  );
}

type StateSource = Parameters<typeof organizationStates>[0];

/**
 * Un badge par axe actif, lus dans `lifecycle_status` et `restrictions` (jamais dans le champ `status` déprécié).
 * `includeRestricted` : faux dans la vue d'une organisation indisponible (spec L1-17 §4.1).
 */
export function OrganizationStatusBadges({ org, includeRestricted = true, className }: { org: StateSource; includeRestricted?: boolean; className?: string }) {
  const kinds = organizationBadgeKinds(organizationStates(org), { includeRestricted });
  return (
    <>
      {kinds.map((kind) => (
        <OrganizationStatusBadge key={kind} status={kind} className={className} />
      ))}
    </>
  );
}
