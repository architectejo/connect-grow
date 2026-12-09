import { useSearchParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { useOrganizationPage } from "@/hooks/use-organization-page";
import { isUuid } from "@/lib/organization-filter";

/**
 * Bandeau « Filtré sur : <nom> » des listes générales quand l'URL porte `?organization=<uuid>` (DEMO-3). Le bouton
 * retire le filtre (et l'ancien alias `organization_id`). Rien n'est affiché sans filtre.
 */
export function OrganizationFilterBanner({ organization }: { organization: string }) {
  const { t } = useTranslation();
  const [, setSearchParams] = useSearchParams();
  const valid = isUuid(organization);
  const page = useOrganizationPage(valid ? organization : undefined);
  if (!organization) return null;

  const remove = () =>
    setSearchParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        next.delete("organization");
        next.delete("organization_id");
        return next;
      },
      { replace: true },
    );

  const label = !valid
    ? t("orgFilter.invalid")
    : page.data
      ? t("orgFilter.label", { name: page.data.display_name })
      : t("orgFilter.labelUnknown");

  return (
    <div role="status" className="mb-4 flex flex-wrap items-center justify-between gap-2 rounded-xl border bg-secondary px-4 py-2.5 text-sm font-semibold">
      <span>{label}</span>
      <Button type="button" variant="ghost" size="sm" onClick={remove}>
        <X aria-hidden /> {t("orgFilter.remove")}
      </Button>
    </div>
  );
}
