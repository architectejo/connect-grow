import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { ArrowLeft, HeartHandshake, Loader2, Megaphone, XCircle } from "lucide-react";
import type { ManagedCampaign } from "@/api/types";
import { AccessDenied, ErrorState, PageHeader } from "@/components/common";
import { PhotoField, type PhotoRemoval } from "@/components/common/PhotoField";
import { SharePrompt } from "@/components/common/SharePrompt";
import { CampaignStatusBadge } from "@/components/giving/badges";
import { CampaignForm } from "@/components/giving/CampaignForm";
import { AccountShell } from "@/components/layout/AccountShell";
import { Alert, AlertDescription } from "@/components/ui/alert";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useActiveContext } from "@/contexts/ActiveContextContext";
import { useCloseCampaign, useCreateCampaign, useManagedCampaign, useManagedDonations, usePublishCampaign, useRemoveCampaignPhoto, useUpdateCampaign } from "@/hooks/use-campaigns";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { httpStatus } from "@/lib/errors";
import { formatDateTime, formatPrice } from "@/lib/format";
import { campaignAccess, campaignPath, describeGivingError, describePhotoRemovalError, isCampaignPhotoKept } from "@/lib/giving";

function Create() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const create = useCreateCampaign();
  return (
    <>
      <PageHeader eyebrow={t("campaigns.manage.title")} title={t("campaigns.manage.createTitle")} description={t("campaigns.manage.createDescription")} />
      <div className="max-w-2xl">
        <CampaignForm
          isPending={create.isPending}
          error={create.error}
          onSubmit={(values) => create.mutate(values, { onSuccess: (campaign) => navigate(`/campaigns/manage/${campaign.id}`, { replace: true }) })}
        />
      </div>
    </>
  );
}

function Actions({ campaign, canPublish, canWithdraw }: { campaign: ManagedCampaign; canPublish: boolean; canWithdraw: boolean }) {
  const { t } = useTranslation();
  const online = useOnlineStatus();
  const publish = usePublishCampaign(campaign.id);
  const close = useCloseCampaign(campaign.id);
  const [confirmClose, setConfirmClose] = useState(false);
  const [proposeShare, setProposeShare] = useState(false);

  return (
    <section aria-labelledby="actions-title" className="space-y-4 rounded-2xl border bg-card p-5 shadow-soft">
      <h2 id="actions-title" className="font-display text-lg font-bold">{t("campaigns.actions.title")}</h2>
      <div className="flex flex-wrap gap-2">
        {campaign.status === "DRAFT" && canPublish && (
          <Button type="button" onClick={() => publish.mutate(undefined, { onSuccess: () => setProposeShare(true) })} disabled={publish.isPending || !online}>
            {publish.isPending ? <Loader2 className="animate-spin" aria-hidden /> : <Megaphone aria-hidden />}
            {t("campaigns.actions.publish")}
          </Button>
        )}
        {campaign.status === "ACTIVE" && canWithdraw && (
          <Button type="button" variant="outline" className="text-destructive" onClick={() => setConfirmClose(true)}>
            <XCircle aria-hidden /> {t("campaigns.actions.close")}
          </Button>
        )}
        {campaign.status !== "DRAFT" && campaign.status !== "SUSPENDED" && (
          <Button asChild variant="ghost">
            <Link to={campaignPath(campaign.id)}>{t("campaigns.manage.viewPublic")}</Link>
          </Button>
        )}
      </div>
      {campaign.status === "DRAFT" && <p className="text-xs text-muted-foreground">{t("campaigns.actions.publishHint")}</p>}
      {(campaign.status === "SUSPENDED" || campaign.status === "CLOSED") && <p className="text-sm text-muted-foreground">{t(`campaigns.manage.statusNote.${campaign.status}`)}</p>}
      {publish.isError && (
        <Alert variant="destructive" role="alert">
          <AlertDescription>{describeGivingError(publish.error)}</AlertDescription>
        </Alert>
      )}

      <SharePrompt publication={proposeShare ? { kind: "campaign", id: campaign.id, title: campaign.title } : null} onClose={() => setProposeShare(false)} />

      <AlertDialog open={confirmClose} onOpenChange={setConfirmClose}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t("campaigns.actions.closeTitle")}</AlertDialogTitle>
            <AlertDialogDescription>{t("campaigns.actions.closeText")}</AlertDialogDescription>
          </AlertDialogHeader>
          {close.isError && (
            <Alert variant="destructive" role="alert">
              <AlertDescription>{describeGivingError(close.error)}</AlertDescription>
            </Alert>
          )}
          <AlertDialogFooter>
            <AlertDialogCancel disabled={close.isPending}>{t("campaigns.actions.keep")}</AlertDialogCancel>
            <AlertDialogAction
              disabled={close.isPending || !online}
              onClick={(e) => {
                e.preventDefault();
                close.mutate(undefined, { onSuccess: () => setConfirmClose(false) });
              }}
            >
              {close.isPending && <Loader2 className="animate-spin" aria-hidden />}
              {t("campaigns.actions.closeConfirm")}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </section>
  );
}

/** Suivi agrégé : totaux et dons confirmés. Un donateur anonyme n'est jamais identifié (règle 10). */
function Summary({ campaign, canSeeDonations }: { campaign: ManagedCampaign; canSeeDonations: boolean }) {
  const { t } = useTranslation();
  const donations = useManagedDonations(campaign.id, "CONFIRMED", canSeeDonations);
  const rows = donations.data?.donations ?? [];
  const stats: [string, string][] = [
    [t("campaigns.summary.collected"), formatPrice(campaign.collected_amount, campaign.currency)],
    [t("campaigns.summary.confirmed"), String(campaign.donations_count)],
    [t("campaigns.summary.pending"), String(campaign.pending_donations)],
    [t("campaigns.summary.anonymous"), String(campaign.anonymous_donations_count)],
  ];
  return (
    <section aria-labelledby="summary-title" className="space-y-4 rounded-2xl border bg-card p-5 shadow-soft">
      <h2 id="summary-title" className="font-display text-lg font-bold">{t("campaigns.summary.title")}</h2>
      <dl className="grid grid-cols-2 gap-3">
        {stats.map(([label, value]) => (
          <div key={label} className="rounded-xl bg-muted/50 p-3">
            <dt className="text-xs text-muted-foreground">{label}</dt>
            <dd className="font-display text-lg font-bold tabular-nums">{value}</dd>
          </div>
        ))}
      </dl>
      <p className="text-xs text-muted-foreground">{t("campaigns.summary.note")}</p>

      <h3 className="font-semibold">{t("campaigns.summary.list")}</h3>
      {!canSeeDonations ? (
        <p className="text-sm text-muted-foreground">{t("campaigns.summary.deniedList")}</p>
      ) : donations.isLoading ? (
        <Skeleton className="h-20 rounded-xl" />
      ) : donations.isError ? (
        httpStatus(donations.error) === 403 ? (
          <p className="text-sm text-muted-foreground">{t("campaigns.summary.deniedList")}</p>
        ) : (
          <ErrorState onRetry={() => donations.refetch()} isRetrying={donations.isFetching} className="py-8" />
        )
      ) : rows.length === 0 ? (
        <p className="text-sm text-muted-foreground">{t("campaigns.summary.listEmpty")}</p>
      ) : (
        <ul className="divide-y">
          {rows.map((donation) => (
            <li key={donation.id} className="flex items-start justify-between gap-3 py-2.5 text-sm">
              <div className="min-w-0">
                <p className="font-semibold">{donation.donor && !donation.anonymous ? donation.donor.display_name : t("giving.anonymousDonor")}</p>
                {!donation.anonymous && donation.message && <p className="whitespace-pre-line text-muted-foreground">{donation.message}</p>}
                {donation.confirmed_at && <p className="text-xs text-muted-foreground">{t("campaigns.summary.confirmedOn", { date: formatDateTime(donation.confirmed_at) })}</p>}
              </div>
              <p className="shrink-0 font-display font-bold tabular-nums">{formatPrice(donation.amount, donation.currency)}</p>
            </li>
          ))}
        </ul>
      )}
      {donations.hasNextPage && (
        <Button variant="outline" size="sm" onClick={() => donations.fetchNextPage()} disabled={donations.isFetchingNextPage}>
          {donations.isFetchingNextPage && <Loader2 className="animate-spin" aria-hidden />}
          {t("giving.loadMore")}
        </Button>
      )}
    </section>
  );
}

function Edit({ id }: { id: string }) {
  const { t } = useTranslation();
  const { active } = useActiveContext();
  const access = campaignAccess(active);
  const { data: campaign, isLoading, isError, error, refetch, isFetching } = useManagedCampaign(id);
  const update = useUpdateCampaign(id);
  const removePhoto = useRemoveCampaignPhoto(id);

  if (isLoading) return <Skeleton className="h-96 rounded-2xl" />;
  if (isError && httpStatus(error) === 404) {
    return (
      <AccessDenied
        title={t("campaigns.manage.notFoundTitle")}
        description={t("campaigns.manage.notFound")}
        action={<Button asChild variant="outline"><Link to="/campaigns/manage">{t("campaigns.manage.backToList")}</Link></Button>}
      />
    );
  }
  // Relecture en échec avec une fiche déjà affichée : elle reste, la saisie en cours ne se perd pas
  if (!campaign) return <ErrorState onRetry={() => refetch()} isRetrying={isFetching} />;

  const editable = campaign.status === "DRAFT" || campaign.status === "ACTIVE";
  const photoKept = isCampaignPhotoKept(campaign);
  const photoRemoval: PhotoRemoval = {
    run: (done) => removePhoto.mutate(undefined, { onSettled: done }),
    isPending: removePhoto.isPending,
    isSuccess: removePhoto.isSuccess,
    reset: removePhoto.reset,
    error: removePhoto.isError ? describePhotoRemovalError(removePhoto.error) : null,
  };
  return (
    <div className="space-y-6">
      <PageHeader eyebrow={<CampaignStatusBadge status={campaign.status} />} title={campaign.title} className="mb-0" />
      {update.isSuccess && (
        <Alert role="status">
          <AlertDescription>{t("campaigns.manage.saved")}</AlertDescription>
        </Alert>
      )}
      <div className="grid gap-6 xl:grid-cols-[1fr_420px]">
        <section aria-labelledby="form-title" className="rounded-2xl border bg-card p-5 shadow-soft">
          <h2 id="form-title" className="mb-4 font-display text-lg font-bold">{t("campaigns.manage.details")}</h2>
          {editable && access.canEdit ? (
            <CampaignForm key={campaign.status} campaign={campaign} isPending={update.isPending} error={update.error} photoRemoval={photoRemoval} onSubmit={(values, onSaved) => update.mutate(values, { onSuccess: () => { onSaved(); removePhoto.reset(); } })} />
          ) : (
            <p className="text-sm text-muted-foreground">{editable ? t("campaigns.manage.readOnly") : t(`campaigns.manage.statusNote.${campaign.status === "SUSPENDED" ? "SUSPENDED" : "CLOSED"}`)}</p>
          )}
          {!editable && access.canWithdraw && (campaign.image || removePhoto.isSuccess) && (
            <div className="mt-5 space-y-3">
              <PhotoField id="campaign-image" label={t("campaigns.manage.photo")} saved={campaign.image} removal={photoKept ? undefined : photoRemoval} fallbackIcon={HeartHandshake} />
              {campaign.image && <p className="text-sm text-muted-foreground">{t(photoKept ? "campaigns.manage.photoKept" : "campaigns.manage.photoStillRemovable")}</p>}
            </div>
          )}
        </section>
        <div className="space-y-6">
          <Actions campaign={campaign} canPublish={access.canPublish} canWithdraw={access.canWithdraw} />
          {campaign.status !== "DRAFT" && <Summary campaign={campaign} canSeeDonations={access.canSeeDonors} />}
        </div>
      </div>
    </div>
  );
}

/** Création (`/campaigns/manage/new`) et gestion (`/campaigns/manage/:id`) d'une campagne du profil actif. */
const CampaignEditor = () => {
  const { t } = useTranslation();
  const { id } = useParams();
  const { active } = useActiveContext();
  const access = campaignAccess(active);

  return (
    <AccountShell>
      <Button asChild variant="ghost" size="sm" className="mb-4 -ml-2">
        <Link to="/campaigns/manage">
          <ArrowLeft aria-hidden /> {t("campaigns.manage.backToList")}
        </Link>
      </Button>
      {!access.canView || (!id && !access.canPublish) ? (
        <AccessDenied
          title={t("campaigns.manage.deniedTitle")}
          description={t("campaigns.manage.denied")}
          action={<Button asChild variant="outline"><Link to="/profiles">{t("campaigns.manage.switchProfile")}</Link></Button>}
        />
      ) : id ? (
        <Edit key={id} id={id} />
      ) : (
        <Create />
      )}
    </AccountShell>
  );
};

export default CampaignEditor;
