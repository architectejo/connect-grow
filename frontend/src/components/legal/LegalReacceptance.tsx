import { useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { ExternalLink, Loader2 } from "lucide-react";
import { toast } from "sonner";
import type { MyLegalStatus } from "@/api/types";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { isOutdatedLegalVersion, LEGAL_KINDS, LEGAL_PATHS, LEGAL_TITLE_KEYS, useAcceptLegal } from "@/hooks/use-legal";
import { describeApiError } from "@/lib/api-errors";
import { cn } from "@/lib/utils";

interface LegalReacceptanceProps {
  /** État du compte dont l'acceptation n'est pas à jour (`up_to_date` à false). */
  status: MyLegalStatus;
  /** Appelé après l'enregistrement : l'appelant replace le focus, ce bloc disparaissant avec son bouton. */
  onAccepted?: () => void;
  className?: string;
}

/**
 * Demande d'accord sur les CGU et la politique en vigueur (ECA-04b), commune au bandeau des pages et aux paramètres.
 * Zone nommée, sans annonce forcée ni fermeture : elle reste jusqu'à l'accord, sans bloquer la page.
 * Les documents s'ouvrent dans un nouvel onglet pour ne pas perdre une saisie en cours.
 */
export function LegalReacceptance({ status, onAccepted, className }: LegalReacceptanceProps) {
  const { t } = useTranslation();
  const id = useId();
  const { accept, isSending } = useAcceptLegal();
  const [checked, setChecked] = useState(false);
  const [error, setError] = useState<string>();
  const checkboxRef = useRef<HTMLButtonElement>(null);
  const neverAccepted = status.acceptances.length === 0;

  const submit = async () => {
    if (!checked) return;
    setError(undefined);
    try {
      if (!(await accept(status.current))) return;
      toast.success(t("legalUpdate.accepted"));
      onAccepted?.();
    } catch (err) {
      if (isOutdatedLegalVersion(err)) {
        // L'accord portait sur une version remplacée : il doit être donné de nouveau
        setChecked(false);
        setError(t("legalUpdate.versionsChanged"));
        checkboxRef.current?.focus();
      } else {
        setError(describeApiError(err));
      }
    }
  };

  return (
    <section aria-labelledby={`${id}-title`} className={cn("rounded-2xl border border-primary/30 bg-primary/5 p-4 text-sm text-foreground", className)}>
      <p id={`${id}-title`} className="text-base font-bold">
        {t(neverAccepted ? "legalUpdate.missingTitle" : "legalUpdate.changedTitle")}
      </p>
      <p className="mt-1">{t(neverAccepted ? "legalUpdate.missingText" : "legalUpdate.changedText")}</p>

      <ul className="mt-1 flex flex-wrap gap-x-6">
        {LEGAL_KINDS.map((kind) => (
          <li key={kind}>
            <a
              href={LEGAL_PATHS[kind]}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex min-h-11 items-center gap-1.5 rounded font-semibold text-primary underline underline-offset-2 hover:no-underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              {t(LEGAL_TITLE_KEYS[kind])}
              <ExternalLink className="h-4 w-4 shrink-0" aria-hidden />
              <span className="sr-only">{t("legalUpdate.newTab")}</span>
            </a>
          </li>
        ))}
      </ul>

      {error && (
        <p role="alert" className="mt-1 rounded-xl border border-destructive/30 bg-destructive/10 p-3 font-medium text-destructive">
          {error}
        </p>
      )}

      <div className="mt-1 flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between sm:gap-6">
        {/* Toute la ligne coche la case : cible tactile d'au moins 44 px */}
        <label htmlFor={`${id}-accept`} className="flex min-h-11 cursor-pointer items-center gap-3 py-2">
          <Checkbox
            ref={checkboxRef}
            id={`${id}-accept`}
            checked={checked}
            onCheckedChange={(value) => setChecked(value === true)}
            className="h-5 w-5 rounded-md"
          />
          <span>{t("legalUpdate.checkbox")}</span>
        </label>
        {/* Pendant l'envoi, aria-disabled et non disabled : le bouton garde le focus si l'envoi échoue */}
        <Button
          type="button"
          onClick={() => void submit()}
          disabled={!checked}
          aria-disabled={isSending || undefined}
          className="min-h-11 w-full shrink-0 aria-disabled:cursor-not-allowed aria-disabled:opacity-50 sm:w-auto"
        >
          {isSending && <Loader2 className="animate-spin" aria-hidden />}
          {t("legalUpdate.accept")}
        </Button>
      </div>
    </section>
  );
}
