import { Link, useParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { ArrowLeft, HeartHandshake } from "lucide-react";
import { ErrorState, ImageWithFallback, ShareMenu, UserAvatar } from "@/components/common";
import { CampaignGauge } from "@/components/giving/CampaignCardItem";
import { CampaignStatusBadge } from "@/components/giving/badges";
import { DonationForm } from "@/components/giving/DonationForm";
import { AppShell } from "@/components/layout/AppShell";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useCampaign } from "@/hooks/use-campaigns";
import { formatLongDate, formatPrice } from "@/lib/format";
import { httpStatus } from "@/lib/errors";
import { sellerPath } from "@/lib/post";
import { serverShareUrl, shareUrl } from "@/lib/share";
import NotFound from "./NotFound";

/** Fiche publique d'une campagne : description, usage des fonds, jauge (total seulement) et formulaire de don. */
const CampaignDetailPage = () => {
  const { t } = useTranslation();
  const { id = "" } = useParams();
  const { data: campaign, isLoading, isError, error, refetch, isFetching } = useCampaign(id);

  if (isError && httpStatus(error) === 404) return <NotFound />;

  return (
    <AppShell>
      <Button asChild variant="ghost" size="sm" className="mb-4 -ml-2">
        <Link to="/campaigns">
          <ArrowLeft aria-hidden /> {t("campaigns.back")}
        </Link>
      </Button>

      {isLoading ? (
        <div className="space-y-4">
          <Skeleton className="aspect-[21/9] rounded-2xl" />
          <Skeleton className="h-10 w-2/3" />
          <Skeleton className="h-40 rounded-2xl" />
        </div>
      ) : isError || !campaign ? (
        <ErrorState onRetry={() => refetch()} isRetrying={isFetching} />
      ) : (
        <div className="grid gap-8 lg:grid-cols-[1fr_400px]">
          <article className="space-y-5">
            <ImageWithFallback src={campaign.image} alt={campaign.title} wrapperClassName="aspect-[21/9] rounded-2xl" className="h-full w-full object-cover" fallbackIcon={HeartHandshake} />
            <header className="space-y-2">
              {campaign.status !== "ACTIVE" && <CampaignStatusBadge status={campaign.status} />}
              <div className="flex items-start justify-between gap-3">
                <h1 className="text-balance text-2xl font-extrabold md:text-3xl">{campaign.title}</h1>
                <ShareMenu
                  url={serverShareUrl("campaign", campaign.id, shareUrl(null, `/campaigns/${campaign.id}`))}
                  title={campaign.title}
                  text={t("share.text", { title: campaign.title })}
                  label={t("share.campaignLabel")}
                  className="shrink-0"
                />
              </div>
              <div className="flex items-center gap-3">
                <UserAvatar src={campaign.organization.photo} name={campaign.organization.display_name} size="sm" shape="square" />
                <p className="text-sm">
                  <span className="text-muted-foreground">{t("campaigns.detail.organizedBy")} </span>
                  <Link to={sellerPath("ORGANIZATION", campaign.organization.id)} className="font-semibold hover:underline">
                    {campaign.organization.display_name}
                  </Link>
                </p>
              </div>
            </header>

            <section aria-label={t("campaigns.detail.goal")} className="space-y-3 rounded-2xl border bg-card p-5 shadow-soft">
              <CampaignGauge campaign={campaign} />
              <p className="text-xs text-muted-foreground">
                {t("campaigns.detail.goal")} : {formatPrice(campaign.goal_amount, campaign.currency)}
                {campaign.starts_at && new Date(campaign.starts_at).getTime() > Date.now() && <> · {t("campaigns.detail.startsOn", { date: formatLongDate(campaign.starts_at) })}</>}
                {" · "}
                {campaign.closed_at ? t("campaigns.detail.closedOn", { date: formatLongDate(campaign.closed_at) }) : t("campaigns.detail.endsOn", { date: formatLongDate(campaign.ends_at) })}
              </p>
              <p className="text-xs text-muted-foreground">{t("campaigns.noPublicDonors")}</p>
            </section>

            <section aria-labelledby="about-title">
              <h2 id="about-title" className="mb-2 font-display text-lg font-bold">{t("campaigns.detail.about")}</h2>
              <p className="whitespace-pre-line text-sm leading-relaxed text-muted-foreground">{campaign.description}</p>
            </section>
            <section aria-labelledby="funds-title">
              <h2 id="funds-title" className="mb-2 font-display text-lg font-bold">{t("campaigns.detail.fundsUse")}</h2>
              <p className="whitespace-pre-line text-sm leading-relaxed text-muted-foreground">{campaign.funds_use}</p>
            </section>
          </article>

          <aside className="lg:sticky lg:top-28 lg:self-start">
            <DonationForm campaign={campaign} />
          </aside>
        </div>
      )}
    </AppShell>
  );
};

export default CampaignDetailPage;
