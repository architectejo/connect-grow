import { useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { CheckCircle2, Clock, FileText, Loader2, Upload, XCircle, type LucideIcon } from "lucide-react";
import type { KycStatus, NameChangeRequest, OrganizationInternal } from "@/api/types";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { useOrganizationAnnouncer } from "@/components/organizations/organization-announcer";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { useUploadNameChangeDocument } from "@/hooks/use-organizations";
import { getApiErrorCode } from "@/lib/api-errors";
import { httpStatus } from "@/lib/errors";
import { formatFileSize } from "@/lib/image";
import { checkKycFile, KYC_ACCEPT_ATTR, uploadErrorMessage } from "@/lib/kyc-files";
import { proofTypesFor } from "@/lib/name-change";
import { cn } from "@/lib/utils";

const SELECT_CLASS =
  "h-12 w-full rounded-xl border bg-card px-3 text-base outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-60";

const STATE: Record<KycStatus, { icon: LucideIcon; tone: string }> = {
  EN_ATTENTE: { icon: Clock, tone: "bg-warning/15 text-foreground" },
  VALIDE: { icon: CheckCircle2, tone: "bg-success/10 text-success" },
  REFUSE: { icon: XCircle, tone: "bg-destructive/10 text-destructive" },
};

interface NameChangeDocumentsProps {
  org: Pick<OrganizationInternal, "id" | "org_type" | "capabilities">;
  request: NameChangeRequest;
  /** Relire la liste des demandes (la demande n'est plus ouverte ou a changé). */
  onStale: () => void;
  /** Place le focus sur le titre de la section (demande créée en attente de pièces). */
  focusTitle?: boolean;
}

/**
 * E26 : justificatifs d'une demande ouverte. Liste des pièces (type et état seulement : le serveur ne renvoie ni fichier ni URL) et
 * ajout d'une pièce rattachée via `kyc/documents/` avec `name_change_request_id`. Une pièce rattachée ne donne aucune mention de
 * vérification avant la décision (règle 3). Le fichier reste en mémoire : rien n'est mis en file ni en cache.
 */
export function NameChangeDocuments({ org, request, onStale, focusTitle }: NameChangeDocumentsProps) {
  const { t } = useTranslation();
  const online = useOnlineStatus();
  const { announce } = useOrganizationAnnouncer();
  const upload = useUploadNameChangeDocument(org.id);
  const canSubmit = org.capabilities.includes("org.verification_submit");
  const types = proofTypesFor(org.org_type);
  const [type, setType] = useState<string>(types[0]);
  const [file, setFile] = useState<File | null>(null);
  const [fileError, setFileError] = useState<string>();
  const [typeError, setTypeError] = useState<string>();
  const titleRef = useRef<HTMLHeadingElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const baseId = useId();
  const mustSend = request.status === "DOCUMENTS_REQUIRED";

  useEffect(() => {
    if (focusTitle) titleRef.current?.focus();
  }, [focusTitle]);

  const choose = (picked?: File) => {
    if (!picked) return;
    setFileError(undefined);
    const problem = checkKycFile(picked);
    if (problem) {
      setFile(null);
      setFileError(problem.kind === "format" ? t("verif.badFormat") : t("verif.tooHeavy", { size: formatFileSize(problem.size) }));
      return;
    }
    setFile(picked);
  };

  const send = async () => {
    if (!file) {
      setFileError(t("nameChange.docs.chooseFirst"));
      return;
    }
    if (upload.isPending || !online) return;
    setFileError(undefined);
    setTypeError(undefined);
    try {
      await upload.mutateAsync({ requestId: request.id, type, file });
      setFile(null);
      announce(mustSend ? t("nameChange.docs.sentReview") : t("nameChange.docs.sent"));
    } catch (error) {
      const code = getApiErrorCode(error);
      if (code === "name_change_not_open" || code === "name_change_request_not_found") {
        announce(t("nameChange.err.notOpen"));
        onStale();
      } else if (httpStatus(error) === 400 && !code && (error as { response?: { data?: Record<string, unknown> } }).response?.data?.document_type) {
        setTypeError(t("verif.notRequired"));
      } else {
        // Le fichier choisi reste sélectionné pour réessayer ; un échec réseau demande de le choisir de nouveau (aucune mise en file)
        setFileError(uploadErrorMessage(t, error));
      }
    }
  };

  const typeId = `${baseId}-type`;
  const fileId = `${baseId}-file`;
  return (
    <section aria-labelledby={`${baseId}-title`} className="space-y-3">
      <h3 id={`${baseId}-title`} ref={titleRef} tabIndex={-1} className="font-display text-base font-bold outline-none">
        {t("nameChange.docs.title")}
      </h3>
      <p className="text-sm text-muted-foreground">{t("nameChange.docs.hint")}</p>
      <p className="text-sm text-muted-foreground">{t("nameChange.docs.noBadge")}</p>

      {request.documents.length === 0 ? (
        <p className="text-sm">{t("nameChange.docs.empty")}</p>
      ) : (
        <ul aria-label={t("nameChange.docs.listAria")} className="divide-y overflow-hidden rounded-2xl border bg-card">
          {request.documents.map((doc) => {
            const { icon: Icon, tone } = STATE[doc.status] ?? STATE.EN_ATTENTE;
            return (
              <li key={doc.id} className="flex flex-wrap items-center gap-3 p-3">
                <FileText className="h-5 w-5 shrink-0 text-primary" aria-hidden />
                <span className="min-w-0 flex-1 text-sm font-semibold">{t(`kyc.docs.${doc.document_type}.title`, { defaultValue: doc.document_type })}</span>
                <span className={cn("inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-semibold", tone)}>
                  <Icon className="h-3.5 w-3.5" aria-hidden />
                  {t(`nameChange.docs.state.${doc.status}`, { defaultValue: doc.status })}
                </span>
              </li>
            );
          })}
        </ul>
      )}

      {canSubmit ? (
        <div className="space-y-3 rounded-2xl border bg-card p-4">
          <div className="space-y-1.5">
            <Label htmlFor={typeId} className="text-sm font-semibold">
              {t("nameChange.docs.typeLabel")}
            </Label>
            <select
              id={typeId}
              value={type}
              className={SELECT_CLASS}
              disabled={upload.isPending}
              aria-invalid={!!typeError || undefined}
              aria-describedby={typeError ? `${typeId}-error` : undefined}
              onChange={(event) => {
                setType(event.target.value);
                setTypeError(undefined);
              }}
            >
              {types.map((docType) => (
                <option key={docType} value={docType}>
                  {t(`kyc.docs.${docType}.title`)}
                </option>
              ))}
            </select>
            {typeError && (
              <p id={`${typeId}-error`} role="alert" className="text-sm font-medium text-destructive">
                {typeError}
              </p>
            )}
          </div>

          <div className="space-y-1.5">
            <Button type="button" variant="outline" className="min-h-11" disabled={!online || upload.isPending} onClick={() => inputRef.current?.click()}>
              <Upload aria-hidden /> {t("nameChange.docs.choose")}
            </Button>
            <input
              ref={inputRef}
              id={fileId}
              type="file"
              accept={KYC_ACCEPT_ATTR}
              className="sr-only"
              tabIndex={-1}
              aria-label={t("nameChange.docs.fileLabel")}
              onChange={(event) => {
                choose(event.target.files?.[0]);
                event.target.value = "";
              }}
            />
            {file && <p className="text-sm text-muted-foreground">{t("nameChange.docs.chosen", { name: file.name, size: formatFileSize(file.size) })}</p>}
            {fileError && (
              <p role="alert" className="text-sm font-medium text-destructive">
                {fileError}
              </p>
            )}
          </div>

          {upload.isPending && (
            <p role="status" className="flex items-center gap-2 text-sm text-muted-foreground">
              <Loader2 className="h-4 w-4 animate-spin" aria-hidden /> {t("nameChange.docs.sending")}
            </p>
          )}
          <Button type="button" variant={mustSend ? "default" : "outline"} className="min-h-11" disabled={!online || upload.isPending || !file} onClick={() => void send()}>
            {upload.isPending && <Loader2 className="animate-spin" aria-hidden />}
            {t("nameChange.docs.submit")}
          </Button>
          {!online && <p className="text-xs text-muted-foreground">{t("common.offlineAction")}</p>}
        </div>
      ) : (
        <p className="text-sm text-muted-foreground">{t("nameChange.docs.askAdmin")}</p>
      )}
    </section>
  );
}
