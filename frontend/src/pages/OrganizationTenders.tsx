import { useState } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { FileText, Loader2, Plus } from "lucide-react";
import { toast } from "sonner";
import type { ManagedTender, OrganizationInternal } from "@/api/types";
import { AccessDenied, EmptyState, ErrorState, PageHeader } from "@/components/common";
import { OrganizationPage } from "@/components/organizations/OrganizationPage";
import { Pill } from "@/components/recruitment/Pill";
import { TenderForm } from "@/components/tenders/TenderForm";
import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useCancelTender, useCreateTender, useOrgTenders, useUpdateTender } from "@/hooks/use-tenders";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { TENDER_TONE, formatDeadline, recruitmentErrorMessage } from "@/lib/recruitment";

type Mode = { kind: "list" } | { kind: "form"; tender?: ManagedTender };

function TenderRow({ org, tender, online, onEdit }: { org: OrganizationInternal; tender: ManagedTender; online: boolean; onEdit: (tender: ManagedTender) => void }) {
  const { t } = useTranslation();
  const cancel = useCancelTender(org.id);
  const [confirm, setConfirm] = useState(false);
  const [error, setError] = useState<string>();
  // Créer, modifier, annuler, attribuer et lire les soumissions : `contact.manage_channels` (OWNER, ADMIN)
  const canManage = org.capabilities.includes("contact.manage_channels");
  const editable = canManage && tender.status === "PUBLISHED" && tender.is_open;

  return (
    <li className="space-y-3 rounded-2xl border bg-card p-5 shadow-soft">
      <div className="flex flex-wrap items-center gap-2">
        <Pill tone={TENDER_TONE[tender.status]}>{t(`tenders.status.${tender.status}`)}</Pill>
        <span className="text-xs font-semibold text-muted-foreground">{tender.reference}</span>
      </div>
      <h3 className="text-lg font-bold leading-snug">{tender.title}</h3>
      <p className="text-sm text-muted-foreground">
        {t("tenders.closesOn", { date: formatDeadline(tender.closes_at, t("recruitment.at")) })} ·{" "}
        {t("tenders.org.submissionsCount", { count: tender.submissions_count })}
      </p>
      {tender.sealed && tender.status !== "CANCELLED" && <p className="text-xs text-muted-foreground">{t("tenders.org.sealedHint")}</p>}
      {error && (
        <p role="alert" className="text-sm font-medium text-destructive">
          {error}
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        {canManage && (
          <Button asChild variant="outline" size="sm">
            <Link to={`/organizations/${org.id}/tenders/${tender.id}`}>{t("tenders.org.openSubmissions")}</Link>
          </Button>
        )}
        {editable && (
          <>
            <Button type="button" variant="outline" size="sm" disabled={!online || cancel.isPending} onClick={() => onEdit(tender)}>
              {t("tenders.org.edit")}
            </Button>
            <Button type="button" variant="ghost" size="sm" className="text-destructive hover:bg-destructive/10 hover:text-destructive" disabled={!online || cancel.isPending} onClick={() => setConfirm(true)}>
              {cancel.isPending && <Loader2 className="animate-spin" aria-hidden />}
              {t("tenders.org.cancel")}
            </Button>
          </>
        )}
      </div>
      <AlertDialog open={confirm} onOpenChange={setConfirm}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t("tenders.org.cancelTitle")}</AlertDialogTitle>
            <AlertDialogDescription>{t("tenders.org.cancelDescription")}</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{t("tenders.org.keep")}</AlertDialogCancel>
            <AlertDialogAction
              onClick={() => {
                setError(undefined);
                cancel.mutate(tender.id, {
                  onSuccess: () => toast.success(t("tenders.org.cancelled")),
                  onError: (err) => setError(recruitmentErrorMessage(t, err)),
                });
              }}
            >
              {t("tenders.org.cancel")}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </li>
  );
}

function TendersContent({ org }: { org: OrganizationInternal }) {
  const { t } = useTranslation();
  const online = useOnlineStatus();
  const [mode, setMode] = useState<Mode>({ kind: "list" });
  const list = useOrgTenders(org.id);
  const create = useCreateTender(org.id);
  const update = useUpdateTender(org.id);
  const canManage = org.capabilities.includes("contact.manage_channels");

  if (mode.kind === "form") {
    const editing = mode.tender;
    return (
      <>
        <PageHeader title={editing ? t("tenders.org.editTitle") : t("tenders.org.newTitle")} />
        <TenderForm
          tender={editing}
          isPending={create.isPending || update.isPending}
          error={editing ? update.error : create.error}
          onCancel={() => setMode({ kind: "list" })}
          onSubmit={(body) => {
            const done = () => {
              toast.success(t("tenders.org.savedToast"));
              setMode({ kind: "list" });
            };
            if (editing) update.mutate({ id: editing.id, body }, { onSuccess: done });
            else create.mutate(body, { onSuccess: done });
          }}
        />
      </>
    );
  }

  return (
    <>
      <PageHeader
        title={t("tenders.org.title")}
        description={t("tenders.org.description")}
        actions={
          canManage && (
            <Button
              type="button"
              disabled={!online}
              onClick={() => {
                create.reset();
                setMode({ kind: "form" });
              }}
            >
              <Plus aria-hidden /> {t("tenders.org.new")}
            </Button>
          )
        }
      />
      {list.isLoading ? (
        <div className="space-y-4" aria-busy="true">
          {Array.from({ length: 3 }, (_, i) => (
            <Skeleton key={i} className="h-36 rounded-2xl" />
          ))}
        </div>
      ) : list.isError ? (
        <ErrorState onRetry={() => list.refetch()} isRetrying={list.isFetching} />
      ) : (list.data?.length ?? 0) === 0 ? (
        <EmptyState icon={FileText} title={t("tenders.org.empty")} description={t("tenders.org.emptyHint")} />
      ) : (
        <>
          <ul className="space-y-4">
            {list.data?.map((tender) => (
              <TenderRow
                key={tender.id}
                org={org}
                tender={tender}
                online={online}
                onEdit={(target) => {
                  update.reset();
                  setMode({ kind: "form", tender: target });
                }}
              />
            ))}
          </ul>
          {list.hasNextPage && (
            <div className="mt-8 flex justify-center">
              <Button variant="outline" onClick={() => list.fetchNextPage()} disabled={list.isFetchingNextPage}>
                {list.isFetchingNextPage && <Loader2 className="animate-spin" aria-hidden />}
                {t("tenders.loadMore")}
              </Button>
            </div>
          )}
        </>
      )}
    </>
  );
}

const OrganizationTenders = () => {
  const { t } = useTranslation();
  return (
    <OrganizationPage section="tenders">
      {(org) => (org.capabilities.includes("offer.view_internal") ? <TendersContent org={org} /> : <AccessDenied description={t("recruitment.noAccess")} />)}
    </OrganizationPage>
  );
};

export default OrganizationTenders;
