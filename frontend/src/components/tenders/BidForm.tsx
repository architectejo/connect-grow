import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Loader2, Send } from "lucide-react";
import { toast } from "sonner";
import type { Currency, TenderDetail, TenderSubmission } from "@/api/types";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { PdfField } from "@/components/recruitment/PdfField";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { useSubmitBid } from "@/hooks/use-tenders";
import { fieldErrors, recruitmentErrorMessage, validateBid, type BidDraft } from "@/lib/recruitment";
import { isUnreadable } from "@/lib/tender-submissions";

interface BidFormProps {
  tender: TenderDetail;
  /** Nom du profil actif, au nom duquel la soumission est déposée. */
  bidderName: string;
  /** Soumission existante : le formulaire la remplace (jusqu'à la clôture). */
  existing?: TenderSubmission | null;
  onDone?: () => void;
}

/**
 * Dépôt ou remplacement d'une soumission : montant, devise, document PDF, note. L'accusé de réception n'est affiché
 * qu'après la réponse du serveur ; jamais de relance automatique, le document est à re-sélectionner après un échec.
 */
export function BidForm({ tender, bidderName, existing, onDone }: BidFormProps) {
  const { t } = useTranslation();
  const online = useOnlineStatus();
  const submit = useSubmitBid(tender.id);
  const form = tender.submission_form;
  const [draft, setDraft] = useState<BidDraft>({ amount: existing?.amount ?? "", currency: existing?.currency ?? "USD", note: existing?.note ?? "", document: null });
  const [submitted, setSubmitted] = useState(false);
  const [serverError, setServerError] = useState<string>();
  const [serverFields, setServerFields] = useState<Record<string, string>>({});

  const local = submitted ? validateBid(draft, form) : {};
  const messageFor = (key: "amount" | "document" | "note") =>
    local[key] ? t(`tenders.bid.errors.${local[key]}`, { max: form.document_max_mb, length: form.note_max_length }) : serverFields[key];
  const amountError = messageFor("amount");
  const documentError = messageFor("document");
  const noteError = messageFor("note");

  const onSubmit = (event: FormEvent) => {
    event.preventDefault();
    setSubmitted(true);
    setServerError(undefined);
    setServerFields({});
    if (Object.keys(validateBid(draft, form)).length > 0 || submit.isPending || !online) return;
    submit.mutate(draft, {
      onSuccess: ({ replaced }) => {
        toast.success(t(replaced ? "tenders.bid.replaced" : "tenders.bid.sent"));
        onDone?.();
      },
      onError: (error) => {
        setServerFields(fieldErrors(error));
        setServerError(recruitmentErrorMessage(t, error));
        setDraft((d) => ({ ...d, document: null }));
      },
    });
  };

  return (
    <form onSubmit={onSubmit} noValidate className="space-y-5" aria-labelledby="bid-title">
      <div className="space-y-1">
        <h2 id="bid-title" className="text-xl font-bold">
          {existing ? t("tenders.bid.replaceTitle") : t("tenders.bid.title")}
        </h2>
        <p className="text-sm text-muted-foreground">{t("tenders.bid.asBidder", { name: bidderName })}</p>
        {existing && <p className="text-sm text-muted-foreground">{t("tenders.bid.replaceHint")}</p>}
        {/* Soumission actuelle illisible (ECA-02) : montant et note ne peuvent pas être repris, ils sont à ressaisir */}
        {existing && isUnreadable(existing) && <p className="text-sm font-medium">{t("tenders.unreadable.replaceHint")}</p>}
      </div>

      <div className="grid gap-5 sm:grid-cols-[1fr_8rem]">
        <div className="space-y-1.5">
          <Label htmlFor="bid-amount">{t("tenders.bid.amount")}</Label>
          <Input
            id="bid-amount"
            inputMode="decimal"
            autoComplete="off"
            value={draft.amount}
            disabled={submit.isPending}
            aria-invalid={amountError ? true : undefined}
            aria-describedby={amountError ? "bid-amount-error" : undefined}
            onChange={(e) => setDraft((d) => ({ ...d, amount: e.target.value }))}
          />
          {amountError && (
            <p id="bid-amount-error" role="alert" className="text-sm font-medium text-destructive">
              {amountError}
            </p>
          )}
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="bid-currency">{t("tenders.bid.currency")}</Label>
          <select
            id="bid-currency"
            className="h-10 w-full rounded-xl border bg-card px-3 text-base outline-none focus-visible:ring-2 focus-visible:ring-ring"
            value={draft.currency}
            disabled={submit.isPending}
            onChange={(e) => setDraft((d) => ({ ...d, currency: e.target.value as Currency }))}
          >
            {form.currencies.map((currency) => (
              <option key={currency} value={currency}>
                {currency}
              </option>
            ))}
          </select>
        </div>
      </div>

      <PdfField
        id="bid-document"
        label={t("tenders.bid.document")}
        hint={t("tenders.bid.documentHint", { max: form.document_max_mb })}
        file={draft.document}
        onChange={(document) => setDraft((d) => ({ ...d, document }))}
        error={documentError}
        disabled={submit.isPending}
      />

      <div className="space-y-1.5">
        <Label htmlFor="bid-note">{t("tenders.bid.note")}</Label>
        <Textarea
          id="bid-note"
          rows={3}
          value={draft.note}
          disabled={submit.isPending}
          aria-invalid={noteError ? true : undefined}
          aria-describedby={noteError ? "bid-note-error" : undefined}
          onChange={(e) => setDraft((d) => ({ ...d, note: e.target.value }))}
        />
        {noteError && (
          <p id="bid-note-error" role="alert" className="text-sm font-medium text-destructive">
            {noteError}
          </p>
        )}
      </div>

      <p className="text-xs text-muted-foreground">{t("tenders.bid.sealedNote")}</p>
      {serverError && (
        <Alert variant="destructive" role="alert">
          <AlertDescription>{serverError}</AlertDescription>
        </Alert>
      )}
      {!online && <p className="text-sm text-muted-foreground">{t("common.offlineAction")}</p>}
      <Button type="submit" size="lg" disabled={!online || submit.isPending}>
        {submit.isPending ? <Loader2 className="animate-spin" aria-hidden /> : <Send aria-hidden />}
        {submit.isPending ? t("tenders.bid.sending") : existing ? t("tenders.bid.replace") : t("tenders.bid.submit")}
      </Button>
    </form>
  );
}
