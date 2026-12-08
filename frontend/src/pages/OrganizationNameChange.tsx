import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Link, Navigate, useNavigate } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { ChevronDown, Info } from "lucide-react";
import type { NameChangeRequest, OrganizationInternal } from "@/api/types";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { Skeleton } from "@/components/ui/skeleton";
import { AccessDenied, ErrorState, PageHeader } from "@/components/common";
import { NameChangeForm } from "@/components/organizations/NameChangeForm";
import { NameChangeStatusBadge } from "@/components/organizations/NameChangeStatusBadge";
import { NameChangeTracker } from "@/components/organizations/NameChangeTracker";
import { OrganizationPage } from "@/components/organizations/OrganizationPage";
import { useOrganizationAnnouncer } from "@/components/organizations/organization-announcer";
import { organizationKeys, useNameChangeRequests } from "@/hooks/use-organizations";
import { formatLongDate } from "@/lib/format";
import { findOpenRequest, isNameLocked, isOpenNameChange } from "@/lib/name-change";

function PreviousRequests({ requests }: { requests: NameChangeRequest[] }) {
  const { t } = useTranslation();
  if (requests.length === 0) return null;
  return (
    <Collapsible className="mt-6 max-w-2xl">
      <CollapsibleTrigger className="flex min-h-11 w-full items-center justify-between gap-2 rounded-xl border bg-card px-4 text-left text-sm font-semibold focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
        {t("nameChange.previous", { count: requests.length })}
        <ChevronDown className="h-4 w-4" aria-hidden />
      </CollapsibleTrigger>
      <CollapsibleContent>
        <ul className="mt-2 divide-y overflow-hidden rounded-2xl border bg-card">
          {requests.map((request) => (
            <li key={request.id} className="space-y-1 p-4 text-sm">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-semibold">{t(`nameChange.type.${request.change_type}`, { defaultValue: request.change_type })}</span>
                <NameChangeStatusBadge status={request.status} />
              </div>
              <p className="text-muted-foreground">{formatLongDate(request.requested_at)}</p>
              {request.decision_reason && request.status === "REJECTED" && (
                <p>{t(`nameChange.decision.${request.decision_reason}`, { defaultValue: t("nameChange.decision.other") })}</p>
              )}
            </li>
          ))}
        </ul>
      </CollapsibleContent>
    </Collapsible>
  );
}

function NameChangeContent({ org }: { org: OrganizationInternal }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { announce } = useOrganizationAnnouncer();
  const canRequest = org.capabilities.includes("org.request_name_change");
  const list = useNameChangeRequests(org.id, { enabled: canRequest });
  const [notice, setNotice] = useState<string>();
  const [justCreated, setJustCreated] = useState<string>();
  // Le nom n'est plus verrouillé (course) : on garde le message et le lien plutôt que de rediriger aussitôt
  const [staySilent, setStaySilent] = useState(false);

  const requests = list.data ?? [];
  const open = findOpenRequest(requests);
  const previous = requests.filter((request) => !isOpenNameChange(request.status));

  const refetchAll = () => {
    void list.refetch();
    void queryClient.invalidateQueries({ queryKey: organizationKeys.internal(org.id) });
  };

  if (!canRequest) {
    return <AccessDenied title={t("nameChange.title")} description={t("errors.deny.PERMISSION.org")} action={backLink(org.id, t("common.back"))} />;
  }

  let body;
  if (list.isLoading) {
    body = (
      <div className="max-w-2xl space-y-3" aria-busy="true">
        <Skeleton className="h-28 rounded-2xl" />
        <Skeleton className="h-40 rounded-2xl" />
        <Skeleton className="h-24 rounded-2xl" />
      </div>
    );
  } else if (list.isError) {
    // Pas de formulaire sur une hypothèse : une demande ouverte provoquerait `name_change_already_open`
    body = <ErrorState description={t("org.loadError")} onRetry={() => void list.refetch()} isRetrying={list.isFetching} />;
  } else if (open) {
    body = (
      <div className="max-w-2xl">
        <NameChangeTracker org={org} request={open} onStale={refetchAll} focusDocuments={justCreated === open.id && open.status === "DOCUMENTS_REQUIRED"} />
        <PreviousRequests requests={previous} />
      </div>
    );
  } else if (!isNameLocked(org) && !staySilent) {
    // Le nom se modifie directement dans le profil
    return <Navigate to={`/organizations/${org.id}/edit`} replace />;
  } else {
    body = (
      <>
        <NameChangeForm
          org={org}
          onCreated={(request) => {
            setJustCreated(request.id);
            setNotice(undefined);
            announce(t("nameChange.sent"));
          }}
          onConflict={(kind) => {
            if (kind === "alreadyOpen") {
              setNotice(t("nameChange.err.alreadyOpen"));
              announce(t("nameChange.err.alreadyOpen"));
              refetchAll();
            } else {
              setStaySilent(true);
              void queryClient.invalidateQueries({ queryKey: organizationKeys.internal(org.id) });
            }
          }}
          onLeave={() => navigate(`/organizations/${org.id}/edit`)}
        />
        <PreviousRequests requests={previous} />
      </>
    );
  }

  return (
    <>
      <PageHeader title={t("nameChange.title")} description={t("nameChange.description")} />
      {notice && (
        <Alert className="mb-4 max-w-2xl">
          <Info className="h-4 w-4" aria-hidden />
          <AlertDescription>{notice}</AlertDescription>
        </Alert>
      )}
      {body}
    </>
  );
}

function backLink(orgId: string, label: string) {
  return (
    <Button asChild variant="outline">
      <Link to={`/organizations/${orgId}`}>{label}</Link>
    </Button>
  );
}

const OrganizationNameChange = () => <OrganizationPage section="profile">{(org) => <NameChangeContent org={org} />}</OrganizationPage>;

export default OrganizationNameChange;
