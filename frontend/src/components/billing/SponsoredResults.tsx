import { Fragment, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Building2, Package } from "lucide-react";
import type { SponsoredSlot, Uuid } from "@/api/types";
import { ImageWithFallback } from "@/components/common/ImageWithFallback";
import { StatusBadge } from "@/components/common/StatusBadge";
import { useSponsored } from "@/hooks/use-billing";
import { useSponsoredTracking } from "@/hooks/use-sponsored-tracking";
import { interleaveSponsored } from "@/lib/billing";
import { sellerPath } from "@/lib/post";

/** Emplacement payant : toujours libellé « Sponsorisé » et visuellement distinct des cartes organiques (règle 5). */
export function SponsoredCard({ slot }: { slot: SponsoredSlot }) {
  const { t } = useTranslation();
  const isOrganization = slot.target_type === "ORGANIZATION";
  const title = (isOrganization ? slot.name : slot.title) ?? "";
  // Affichage compté quand la carte est visible, clic compté à l'ouverture ; sans jeton, rien n'est envoyé
  const { ref, onOpen } = useSponsoredTracking(slot.tracking_token);

  return (
    <article
      ref={ref}
      aria-label={t("pay.sponsored.cardLabel", { title })}
      data-sponsored="true"
      className="group relative flex flex-col overflow-hidden rounded-xl border-2 border-dashed border-sun bg-sun/10 text-card-foreground focus-within:ring-2 focus-within:ring-ring"
    >
      <div className="relative">
        <ImageWithFallback src={slot.image_url} alt={title} fallbackIcon={isOrganization ? Building2 : Package} wrapperClassName="aspect-[4/3]" />
        <StatusBadge kind="sponsored" size="md" className="absolute left-2.5 top-2.5" />
      </div>
      <div className="flex flex-1 flex-col gap-2 p-3 sm:p-4">
        <h3 className="line-clamp-2 text-sm font-semibold leading-5">
          <Link
            to={isOrganization ? sellerPath("ORGANIZATION", slot.target_id) : `/post/${slot.target_id}`}
            onClick={onOpen}
            onAuxClick={onOpen}
            className="outline-none after:absolute after:inset-0 after:content-['']"
          >
            {title}
          </Link>
        </h3>
        <p className="mt-auto text-xs text-muted-foreground">{t(isOrganization ? "pay.sponsored.organization" : "pay.sponsored.offer")}</p>
      </div>
    </article>
  );
}

interface SponsoredResultsProps<T extends { id: Uuid }> {
  /** Résultats organiques, affichés dans cet ordre exact. */
  items: T[];
  /** Cibles de la première page organique, à ne pas doubler par un emplacement (stable pendant le défilement). */
  excludeIds: Uuid[];
  city?: string;
  commune?: string;
  category?: string;
  /** Faux tant que d'autres pages restent à charger : la liste n'est alors pas « courte ». */
  complete?: boolean;
  children: (item: T) => ReactNode;
}

/** Intercale les emplacements sponsorisés dans une grille : rend des enfants directs de la grille, sans conteneur. */
export function SponsoredResults<T extends { id: Uuid }>({ items, excludeIds, city, commune, category, complete, children }: SponsoredResultsProps<T>) {
  const { data } = useSponsored({ city, commune, category, exclude: excludeIds.slice(0, 100), enabled: items.length > 0 });
  const entries = interleaveSponsored(items, data?.results ?? [], data?.every_n ?? 0, complete);

  return (
    <>
      {entries.map((entry) =>
        entry.kind === "organic" ? (
          <Fragment key={entry.item.id}>{children(entry.item)}</Fragment>
        ) : (
          <SponsoredCard key={`sponsored-${entry.slot.promotion_id}`} slot={entry.slot} />
        ),
      )}
    </>
  );
}
