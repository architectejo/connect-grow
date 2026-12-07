import { useTranslation } from "react-i18next";
import type { OrganizationPageData } from "@/api/types";
import { VerifiedClaims } from "@/components/common";
import { useCategories, useCities } from "@/hooks/use-marketplace";
import { formatMonthYear } from "@/lib/format";

/** Onglet À propos : uniquement les champs publics de la page (jamais d'adresse exacte ni de coordonnées). */
export function AboutTab({ page }: { page: OrganizationPageData }) {
  const { t } = useTranslation();
  const cities = useCities();
  const categories = useCategories();
  const city = cities.data?.find((c) => c.id === page.city_id);
  const commune = city?.communes.find((c) => c.id === page.commune_id);
  const location = [commune?.name, city?.name].filter(Boolean).join(", ");
  const categoryNames = (categories.data ?? []).filter((c) => page.category_ids.includes(c.id)).map((c) => c.name);

  return (
    <section aria-labelledby="apropos-titre" className="space-y-5 rounded-2xl border bg-card p-5 shadow-soft">
      <h2 id="apropos-titre" className="text-lg font-bold">
        {t("orgPage.about.title")}
      </h2>
      <p className="whitespace-pre-line text-sm leading-relaxed text-muted-foreground">
        {page.description || t("orgPage.about.noDescription")}
      </p>
      <dl className="grid gap-4 text-sm sm:grid-cols-2">
        {page.org_type && (
          <div>
            <dt className="font-semibold">{t("orgPage.about.type")}</dt>
            <dd className="text-muted-foreground">{t(`orgType.${page.org_type}`)}</dd>
          </div>
        )}
        {location && (
          <div>
            <dt className="font-semibold">{t("orgPage.about.location")}</dt>
            <dd className="text-muted-foreground">{location}</dd>
          </div>
        )}
        {categoryNames.length > 0 && (
          <div>
            <dt className="font-semibold">{t("orgPage.about.categories")}</dt>
            <dd className="text-muted-foreground">{categoryNames.join(", ")}</dd>
          </div>
        )}
        {page.member_since && (
          <div>
            <dt className="font-semibold">{t("orgPage.about.since")}</dt>
            <dd className="text-muted-foreground">{formatMonthYear(page.member_since)}</dd>
          </div>
        )}
      </dl>
      <div>
        <h3 className="mb-2 text-sm font-semibold">{t("orgPage.about.verified")}</h3>
        {page.verified_claims.length > 0 ? (
          <VerifiedClaims claims={page.verified_claims} summary={page.verification_summary} />
        ) : (
          <p className="text-sm text-muted-foreground">{t("orgPage.about.noVerified")}</p>
        )}
      </div>
    </section>
  );
}
