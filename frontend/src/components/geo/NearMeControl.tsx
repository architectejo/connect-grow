import { Link, useLocation } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Loader2, LocateFixed, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import type { NearMe } from "@/hooks/use-near-me";
import { loginPath } from "@/lib/auth-paths";
import { GEO_MAX_RADIUS_KM, GEO_RADIUS_OPTIONS } from "@/lib/geo";

/** Bouton « Près de moi », sélecteur de rayon, messages d'erreur et dialogue de consentement. */
export function NearMeControl({ nearMe, idPrefix = "near" }: { nearMe: NearMe; idPrefix?: string }) {
  const { t } = useTranslation();
  const location = useLocation();
  const { near, issue } = nearMe;
  const options = GEO_RADIUS_OPTIONS.filter((km) => km <= GEO_MAX_RADIUS_KM);

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        {near ? (
          <>
            <Button type="button" variant="secondary" className="min-h-11" onClick={nearMe.clear} aria-pressed>
              <LocateFixed aria-hidden /> {t("geo.nearMeActive")} <X className="h-4 w-4" aria-hidden />
              <span className="sr-only">{t("geo.nearMeStop")}</span>
            </Button>
            <div className="flex items-center gap-2">
              <Label htmlFor={`${idPrefix}-radius`} className="text-sm font-semibold">
                {t("geo.radius")}
              </Label>
              <Select value={String(nearMe.radiusKm)} onValueChange={(value) => nearMe.setRadiusKm(Number(value))}>
                <SelectTrigger id={`${idPrefix}-radius`} className="h-11 w-28 rounded-xl bg-card">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {options.map((km) => (
                    <SelectItem key={km} value={String(km)}>
                      {t("geo.radiusOption", { km })}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          </>
        ) : (
          <Button type="button" variant="outline" className="min-h-11 rounded-xl bg-card" onClick={() => void nearMe.activate()} disabled={nearMe.locating}>
            {nearMe.locating ? <Loader2 className="animate-spin" aria-hidden /> : <LocateFixed aria-hidden />}
            {nearMe.locating ? t("geo.locating") : t("geo.nearMe")}
          </Button>
        )}
      </div>

      {issue && (
        <p role="alert" className="text-sm text-muted-foreground">
          {t(`geo.issue.${issue}`)}{" "}
          {issue === "login" && (
            <Link to={loginPath(`${location.pathname}${location.search}`)} className="font-semibold text-primary hover:underline">
              {t("geo.loginLink")}
            </Link>
          )}
        </p>
      )}

      <Dialog open={nearMe.consentOpen} onOpenChange={(open) => !open && !nearMe.consentPending && nearMe.closeConsent()}>
        <DialogContent className="rounded-2xl sm:max-w-md">
          <DialogHeader>
            <DialogTitle>{t("geo.consent.dialogTitle")}</DialogTitle>
            <DialogDescription>{t("geo.consent.dialogIntro")}</DialogDescription>
          </DialogHeader>
          <p className="text-sm">{t("geo.consent.explain")}</p>
          <DialogFooter className="gap-2 sm:gap-2">
            <Button type="button" variant="ghost" onClick={nearMe.closeConsent} disabled={nearMe.consentPending}>
              {t("geo.consent.refuse")}
            </Button>
            <Button type="button" onClick={() => void nearMe.acceptConsent()} disabled={nearMe.consentPending}>
              {nearMe.consentPending && <Loader2 className="animate-spin" aria-hidden />}
              {t("geo.consent.accept")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
