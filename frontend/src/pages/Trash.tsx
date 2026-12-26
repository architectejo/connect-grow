import { useId, useState } from "react";
import { Info, RotateCcw, Trash2 } from "lucide-react";
import { useTranslation } from "react-i18next";
import type { Post } from "@/api/types";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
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
import { AccountShell } from "@/components/layout/AccountShell";
import { QuotaPanel } from "@/components/billing/Quota";
import { ScopeLine } from "@/components/profiles/ScopeLine";
import { useActiveContext, useCan } from "@/contexts/ActiveContextContext";
import { EmptyState, ErrorState, ImageWithFallback, PageHeader } from "@/components/common";
import { usePostLifecycle, useTrash } from "@/hooks/use-account";
import { useQuota } from "@/hooks/use-quota";
import { billingAccess } from "@/lib/billing";
import { offerPriceLabel } from "@/lib/post";

/** Corbeille (CDC 3.10) : restauration ou suppression définitive ; purge automatique à 30 jours. */
const Trash = () => {
  const { t } = useTranslation();
  const { data: posts = [], isLoading, isError, refetch } = useTrash();
  const { restore, destroy } = usePostLifecycle();
  const [deleting, setDeleting] = useState<Post | null>(null);
  // Restaurer ou supprimer : capacités d'édition et de suppression de l'offre (le serveur reste le juge)
  const canEditOffers = useCan("offer.edit");
  const canDeleteOffers = useCan("offer.delete");
  const canManage = canEditOffers || canDeleteOffers;
  // La restauration d'une offre restée active compte dans le quota : on le dit avant le clic, sans désactiver (le
  // serveur seul sait si l'offre redeviendrait active)
  const { active } = useActiveContext();
  const listingQuota = useQuota("CAP-PUB-LISTING", { enabled: canEditOffers });
  const quotaHintId = useId();

  return (
    <AccountShell>
      <PageHeader title={t("trash.title")} description={t("trash.description")} />
      <ScopeLine className="-mt-4 mb-5 flex items-center gap-1.5 text-sm text-muted-foreground" />

      <div className="mb-5 flex items-start gap-3 rounded-xl bg-info/10 p-4 text-sm text-foreground">
        <Info className="mt-0.5 h-4 w-4 shrink-0 text-info" aria-hidden />
        {t("trash.keptNote")}
      </div>

      <QuotaPanel
        state={listingQuota}
        hintId={quotaHintId}
        canBuy={billingAccess(active).canBuy}
        isOrganization={active.type === "ORGANIZATION"}
        blockedOnly
        note={t("quota.listing.restoreNote")}
        className="mb-5"
      />

      {isLoading ? (
        <div className="space-y-3">
          {[0, 1].map((i) => (
            <Skeleton key={i} className="h-24 rounded-2xl" />
          ))}
        </div>
      ) : isError ? (
        <ErrorState onRetry={() => refetch()} />
      ) : posts.length === 0 ? (
        <EmptyState icon={Trash2} title={t("trash.emptyTitle")} description={t("trash.emptyText")} />
      ) : (
        <ul className="space-y-3">
          {posts.map((post) => (
            <li key={post.id} className="flex flex-col gap-4 rounded-2xl border bg-card p-4 shadow-soft sm:flex-row sm:items-center">
              <div className="flex min-w-0 flex-1 items-center gap-4">
                <ImageWithFallback src={post.main_image} alt="" wrapperClassName="h-16 w-16 shrink-0 rounded-xl opacity-70 grayscale" />
                <div className="min-w-0">
                  <p className="line-clamp-1 font-semibold">{post.title}</p>
                  <p className="text-sm text-muted-foreground">{offerPriceLabel(post)}</p>
                </div>
              </div>
              {canManage && (
              <div className="flex gap-2 sm:shrink-0">
                <Button
                  variant="outline"
                  className="flex-1 sm:flex-none"
                  onClick={() => restore.mutate(post.id)}
                  disabled={restore.isPending && restore.variables === post.id}
                >
                  <RotateCcw aria-hidden /> {t("common.restore")}
                </Button>
                <Button
                  variant="ghost"
                  className="flex-1 text-destructive hover:bg-destructive/10 hover:text-destructive sm:flex-none"
                  onClick={() => setDeleting(post)}
                >
                  <Trash2 aria-hidden /> {t("common.delete")}
                </Button>
              </div>
              )}
            </li>
          ))}
        </ul>
      )}

      <AlertDialog open={!!deleting} onOpenChange={(open) => !open && setDeleting(null)}>
        <AlertDialogContent className="rounded-2xl">
          <AlertDialogHeader>
            <AlertDialogTitle>{t("trash.deleteTitle")}</AlertDialogTitle>
            <AlertDialogDescription>
              {t("trash.deleteText", { title: deleting?.title })}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{t("common.cancel")}</AlertDialogCancel>
            <AlertDialogAction
              className="bg-destructive text-destructive-foreground hover:bg-destructive/90"
              onClick={() => deleting && destroy.mutate(deleting.id)}
            >
              {t("trash.deleteConfirm")}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </AccountShell>
  );
};

export default Trash;
