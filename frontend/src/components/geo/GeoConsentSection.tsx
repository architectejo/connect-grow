import { useTranslation } from "react-i18next";
import { toast } from "sonner";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { ErrorState } from "@/components/common";
import { useGeoConsent, useSetGeoConsent } from "@/hooks/use-geo";
import { apiErrorMessage } from "@/lib/errors";

/** Consentement à la géolocalisation (L1-10) : par compte, révocable ; la position n'est jamais stockée ni publique. */
export function GeoConsentSection() {
  const { t } = useTranslation();
  const query = useGeoConsent();
  const mutation = useSetGeoConsent();

  const change = (granted: boolean) =>
    mutation.mutate(granted, {
      onSuccess: () => toast.success(t(granted ? "geo.consent.enabledToast" : "geo.consent.disabledToast")),
      onError: (error) => toast.error(apiErrorMessage(error, t("geo.consent.saveFailed"))),
    });

  return (
    <section aria-labelledby="geo-consent-title" className="space-y-3 rounded-2xl border bg-card p-5 shadow-soft">
      <h2 id="geo-consent-title" className="text-lg font-bold">
        {t("geo.consent.title")}
      </h2>
      <p className="text-sm text-muted-foreground">{t("geo.consent.explain")}</p>
      {query.isLoading ? (
        <Skeleton className="h-10 rounded-xl" />
      ) : query.isError ? (
        <ErrorState onRetry={() => void query.refetch()} isRetrying={query.isFetching} />
      ) : (
        <div className="flex items-center gap-3">
          <Switch id="geo-consent" checked={!!query.data?.granted} onCheckedChange={change} disabled={mutation.isPending} />
          <Label htmlFor="geo-consent" className="cursor-pointer">
            {t("geo.consent.switchLabel")}
          </Label>
        </div>
      )}
      <p className="text-xs text-muted-foreground">{t("geo.consent.withdraw")}</p>
    </section>
  );
}
