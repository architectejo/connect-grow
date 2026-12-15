import { BadgeCheck } from "lucide-react";
import { useTranslation } from "react-i18next";
import type { VerifiedClaim } from "@/api/types";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { formatLongDate } from "@/lib/format";
import { cn } from "@/lib/utils";

type Translate = (key: string, options?: Record<string, unknown>) => string;

/** Libellé d'une mention : le dictionnaire du client d'abord, le libellé du serveur en repli pour un code inconnu. */
export function claimLabel(t: Translate, claim: Pick<VerifiedClaim, "code" | "label">): string {
  const translated = t(`claims.${claim.code}`, { defaultValue: "" });
  return translated || claim.label;
}

/** Portée d'une mention (ce qui a été contrôlé) : le dictionnaire du client d'abord, la portée du serveur en repli. */
export function claimScope(t: Translate, claim: Pick<VerifiedClaim, "code" | "scope">): string {
  const translated = t(`claimScopes.${claim.code}`, { defaultValue: "" });
  return translated || claim.scope || "";
}

/** Nombre de mentions montrées dans la forme compacte (cartes d'offre, annuaire). */
export const COMPACT_MAX_CLAIMS = 2;

interface VerifiedClaimsProps {
  claims?: VerifiedClaim[] | null;
  /** Forme compacte (cartes d'offre, annuaire) : deux mentions au plus puis « +N ». */
  compact?: boolean;
  /** Zone « Ce que cela signifie » (forme complète seulement). */
  showHelp?: boolean;
  className?: string;
}

/**
 * Mentions précises de vérification (règle 3) : « Existence juridique vérifiée (RCCM) », jamais « Vérifié » seul.
 * Aucun badge global ni score : la synthèse du serveur n'est jamais affichée comme une mention.
 * Rien n'est affiché sans mention (pas de « Non vérifié »).
 */
export function VerifiedClaims({ claims, compact = false, showHelp = true, className }: VerifiedClaimsProps) {
  const { t } = useTranslation();
  const list = claims ?? [];
  if (list.length === 0) return null;

  const shown = compact ? list.slice(0, COMPACT_MAX_CLAIMS) : list;
  const hidden = list.length - shown.length;

  return (
    <div className={cn("space-y-1.5", className)}>
      <ul aria-label={t("claims.listLabel")} className={cn("flex flex-wrap gap-1.5", compact ? "items-center" : "flex-col items-start")}>
        {shown.map((claim) => {
          const label = claimLabel(t as Translate, claim);
          const scope = claimScope(t as Translate, claim);
          const date = !compact && claim.verified_at ? t("verif.claimDate", { date: formatLongDate(claim.verified_at) }) : undefined;
          const expiry = !compact && claim.expires_at ? t("claims.expiresOn", { date: formatLongDate(claim.expires_at) }) : undefined;
          return (
            <li
              key={claim.code}
              title={scope || undefined}
              className={cn(
                "inline-flex items-center gap-1 rounded-full bg-success/10 font-semibold text-success ring-1 ring-inset ring-success/25",
                compact ? "max-w-full px-2 py-1 text-[11px] leading-tight [&_svg]:h-3 [&_svg]:w-3 [&_svg]:shrink-0" : "flex-wrap px-2.5 py-1.5 text-xs [&_svg]:h-3.5 [&_svg]:w-3.5 [&_svg]:shrink-0",
              )}
            >
              <BadgeCheck aria-hidden />
              <span>{label}</span>
              {(date || expiry) && (
                <span className="basis-full pl-[1.125rem] font-normal text-muted-foreground" data-testid="claim-dates">
                  {[date, expiry].filter(Boolean).join(" · ")}
                </span>
              )}
            </li>
          );
        })}
        {hidden > 0 && (
          <li className="text-[11px] font-semibold text-muted-foreground" aria-label={t("claims.moreAria", { count: hidden })}>
            +{hidden}
          </li>
        )}
      </ul>
      {!compact && showHelp && (
        <Popover>
          <PopoverTrigger className="rounded text-xs font-medium text-primary underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
            {t("claims.helpTrigger")}
          </PopoverTrigger>
          <PopoverContent className="w-80 space-y-2 text-sm">
            <p className="font-semibold">{t("claims.helpTitle")}</p>
            <ul className="space-y-1.5">
              {list.map((claim) => (
                <li key={claim.code}>
                  <span className="font-medium">{claimLabel(t as Translate, claim)}</span>
                  {claimScope(t as Translate, claim) && <span className="block text-muted-foreground">{claimScope(t as Translate, claim)}</span>}
                </li>
              ))}
            </ul>
            <p>
              <span className="font-semibold">{t("claims.means")}</span> <span className="text-muted-foreground">{t("claims.meansBody")}</span>
            </p>
            <p>
              <span className="font-semibold">{t("claims.notMeans")}</span> <span className="text-muted-foreground">{t("claims.notMeansBody")}</span>
            </p>
          </PopoverContent>
        </Popover>
      )}
    </div>
  );
}
