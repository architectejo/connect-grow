import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { CheckCircle2, Download, Loader2 } from "lucide-react";
import type { TenderSubmission } from "@/api/types";
import { Button } from "@/components/ui/button";
import { usePrivateDownload } from "@/hooks/use-private-download";
import { formatPrice } from "@/lib/format";
import { downloadErrorMessage, formatDeadline } from "@/lib/recruitment";

interface SubmissionReceiptProps {
  submission: TenderSubmission;
  online: boolean;
  /** Montré tant que l'appel est ouvert : remplacer ou retirer. */
  actions?: ReactNode;
  /** Titre de la carte (par défaut « Accusé de réception »). */
  headingLevel?: 2 | 3;
}

/**
 * Accusé de réception d'une soumission, tel que renvoyé par le serveur (jamais construit par le client) :
 * référence `SOU-…`, montant, date de dépôt, empreinte SHA-256 du document.
 */
export function SubmissionReceipt({ submission, online, actions, headingLevel = 3 }: SubmissionReceiptProps) {
  const { t } = useTranslation();
  const download = usePrivateDownload();
  const [error, setError] = useState<string>();
  const Heading = headingLevel === 2 ? "h2" : "h3";
  return (
    <div className="space-y-3 rounded-2xl border bg-card p-5 shadow-soft" role="group" aria-label={t("tenders.receipt.title")}>
      <Heading className="flex items-center gap-2 text-lg font-bold">
        <CheckCircle2 className="h-5 w-5 text-success" aria-hidden />
        {t("tenders.receipt.title")}
      </Heading>
      <dl className="grid gap-x-6 gap-y-2 text-sm sm:grid-cols-2">
        <div>
          <dt className="text-muted-foreground">{t("tenders.receipt.reference")}</dt>
          <dd className="font-mono text-base font-bold">{submission.receipt_reference}</dd>
        </div>
        <div>
          <dt className="text-muted-foreground">{t("tenders.receipt.amount")}</dt>
          <dd className="font-semibold">{formatPrice(submission.amount, submission.currency)}</dd>
        </div>
        <div>
          <dt className="text-muted-foreground">{t("tenders.receipt.submittedAt")}</dt>
          <dd>{formatDeadline(submission.submitted_at, t("recruitment.at"))}</dd>
        </div>
        <div className="sm:col-span-2">
          <dt className="text-muted-foreground">{t("tenders.receipt.fingerprint")}</dt>
          <dd className="break-all font-mono text-xs">{submission.document_sha256}</dd>
        </div>
        {submission.note && (
          <div className="sm:col-span-2">
            <dt className="text-muted-foreground">{t("tenders.receipt.note")}</dt>
            <dd className="whitespace-pre-line">{submission.note}</dd>
          </div>
        )}
      </dl>
      {submission.is_awarded && <p className="text-sm font-semibold text-success">{t("tenders.receipt.awarded")}</p>}
      {error && (
        <p role="alert" className="text-sm font-medium text-destructive">
          {error}
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={!online || download.isPending}
          onClick={() => {
            setError(undefined);
            download.mutate({ url: submission.document_url, filename: `${submission.receipt_reference}.pdf` }, { onError: (err) => setError(downloadErrorMessage(t, err)) });
          }}
        >
          {download.isPending ? <Loader2 className="animate-spin" aria-hidden /> : <Download aria-hidden />}
          {t("tenders.receipt.download")}
        </Button>
        {actions}
      </div>
    </div>
  );
}
