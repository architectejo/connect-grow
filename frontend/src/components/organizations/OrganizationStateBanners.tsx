import type { OrganizationInternal } from "@/api/types";
import { DormantBanner } from "@/components/organizations/DormantBanner";
import { GovernanceBanner } from "@/components/organizations/GovernanceBanner";
import { RestrictionBanner } from "@/components/organizations/RestrictionBanner";
import { organizationStates } from "@/lib/organization-state";

/**
 * E20 : bannières d'état d'une organisation disponible, sur toutes les sections et pour tous les rôles (spec L1-17 §5.1).
 * Ordre, de ce qui bloque une action maintenant à ce qui demande une simple confirmation : restriction en cours, administration à
 * régulariser, en cours d'examen (E18, `GovernanceBanner`), organisation inactive. Chaque axe est indépendant : elles se cumulent.
 * Tout vient de `internal/` déjà chargé : aucune requête de plus.
 */
export function OrganizationStateBanners({ org }: { org: OrganizationInternal }) {
  const states = organizationStates(org);
  const hasRestriction = states.targetedMeasures.length > 0;
  const dormant = states.lifecycle === "DORMANT";
  const governanceShown = org.governance?.primary_admin_state === "MISSING" || org.governance?.under_review === true;
  if (!hasRestriction && !dormant && !governanceShown) return null;
  return (
    <div className="mb-6 space-y-3">
      {hasRestriction && <RestrictionBanner organizationId={org.id} measures={states.targetedMeasures} canViewDetail={states.canViewRestrictions} />}
      <GovernanceBanner governance={org.governance} className="mb-0" />
      {dormant && <DormantBanner org={org} />}
    </div>
  );
}
