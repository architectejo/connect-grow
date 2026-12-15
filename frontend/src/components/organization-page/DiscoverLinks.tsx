import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Layers } from "lucide-react";
import { ownerPlansPath } from "@/lib/giving";

interface DiscoverLinksProps {
  orgId: string;
}

/**
 * Raccourci de la page publique d'une organisation vers ses formules d'abonnement. Événements, emplois, appels d'offres
 * et campagnes sont des onglets de la page : ils ne sont pas répétés ici.
 */
export function DiscoverLinks({ orgId }: DiscoverLinksProps) {
  const { t } = useTranslation();
  return (
    <section aria-labelledby="org-discover-title" className="mt-8">
      <h2 id="org-discover-title" className="mb-3 text-lg font-extrabold">
        {t("orgPage.discover.title")}
      </h2>
      <ul className="flex flex-wrap gap-2">
        <li>
          <Link
            to={ownerPlansPath("ORGANIZATION", orgId)}
            className="inline-flex min-h-11 items-center gap-2 rounded-full border bg-card px-4 py-2 text-sm font-semibold transition-colors hover:bg-secondary"
          >
            <Layers className="h-4 w-4" aria-hidden />
            {t("orgPage.discover.plans")}
          </Link>
        </li>
      </ul>
    </section>
  );
}
