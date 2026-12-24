import { useId, useRef, useState, type RefObject } from "react";
import { useTranslation } from "react-i18next";
import { ChevronDown, ExternalLink, Loader2 } from "lucide-react";
import { toast } from "sonner";
import type { MyLegalStatus } from "@/api/types";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { isOutdatedLegalVersion, LEGAL_KINDS, LEGAL_TITLE_KEYS, legalVersionPath, useAcceptLegal } from "@/hooks/use-legal";
import { describeApiError } from "@/lib/api-errors";
import { isRateLimited } from "@/lib/errors";
import { cn } from "@/lib/utils";

interface LegalReacceptanceProps {
  /** État du compte dont l'acceptation n'est pas à jour (`up_to_date` à false). */
  status: MyLegalStatus;
  /** Bandeau commun : replié sous 640 px (titre et bouton), complet au-delà. */
  collapsible?: boolean;
  /** Élément qui reçoit le focus après l'accord, ce bloc disparaissant avec son bouton. */
  focusAfter?: RefObject<HTMLElement>;
  className?: string;
}

/**
 * Demande d'accord sur les CGU et la politique en vigueur (ECA-04b), commune au bandeau des pages et aux paramètres.
 * Zone nommée, sans annonce forcée ni fermeture : elle reste jusqu'à l'accord, sans bloquer la page.
 * Les documents s'ouvrent dans un nouvel onglet pour ne pas perdre une saisie en cours.
 */
export function LegalReacceptance({ status, collapsible = false, focusAfter, className }: LegalReacceptanceProps) {
  const { t } = useTranslation();
  const id = useId();
  const { accept, isSending } = useAcceptLegal();
  const [open, setOpen] = useState(false);
  const [error, setError] = useState<string>();
  const sectionRef = useRef<HTMLElement>(null);
  const checkboxRef = useRef<HTMLButtonElement>(null);
  const neverAccepted = status.acceptances.length === 0;

  // L'accord ne vaut que pour les versions affichées quand la case a été cochée : si elles changent (relecture au
  // retour du réseau, refus 400 d'un envoi précédent…), la case se décoche et l'accord est redemandé.
  const shownVersions = JSON.stringify([status.current.cgu, status.current.confidentialite]);
  const [checkedFor, setCheckedFor] = useState<string | null>(null);
  const checked = checkedFor === shownVersions;
  const message = checkedFor !== null && !checked ? t("legalUpdate.versionsChanged") : error;

  const submit = async () => {
    if (!checked) return;
    const section = sectionRef.current;
    const main = section?.closest("main");
    /** Le focus n'est déplacé que s'il est resté ici ou s'il est perdu : jamais pendant une saisie ailleurs. */
    const moveFocus = (target: HTMLElement | null | undefined) => {
      const active = document.activeElement;
      if (!active || active === document.body || active === main || section?.contains(active)) target?.focus({ preventScroll: true });
    };
    setError(undefined);
    try {
      if (!(await accept(status.current))) return;
      toast.success(t("legalUpdate.accepted"));
      moveFocus(focusAfter?.current);
    } catch (err) {
      if (isOutdatedLegalVersion(err)) {
        setCheckedFor(null);
        setError(t("legalUpdate.versionsChanged"));
        moveFocus(checkboxRef.current);
      } else {
        setError(isRateLimited(err) ? t("legalUpdate.tooManyRequests") : describeApiError(err));
      }
    }
  };

  return (
    <section
      ref={sectionRef}
      aria-labelledby={`${id}-title`}
      className={cn("rounded-2xl border border-primary/30 bg-primary/5 p-4 text-sm text-foreground", className)}
    >
      <div className="flex items-center justify-between gap-3">
        <p id={`${id}-title`} className="text-base font-bold">
          {t(neverAccepted ? "legalUpdate.missingTitle" : "legalUpdate.changedTitle")}
        </p>
        {collapsible && (
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => setOpen((value) => !value)}
            aria-expanded={open}
            aria-controls={`${id}-details`}
            className="min-h-11 shrink-0 sm:hidden"
          >
            {t("legalUpdate.open")}
            <ChevronDown className={cn("transition-transform", open && "rotate-180")} aria-hidden />
          </Button>
        )}
      </div>

      {/* Hors de la partie repliable : un échec reste affiché et annoncé si le bandeau a été replié entre-temps */}
      {message && (
        <p role="alert" className="mt-2 rounded-xl border border-destructive/30 bg-destructive/10 p-3 font-medium text-destructive">
          {message}
        </p>
      )}

      {/* Repli en CSS seulement : aucun saut au premier affichage, rien à relire quand la largeur change */}
      <div id={`${id}-details`} className={cn(collapsible && !open && "hidden sm:block")}>
        <p className="mt-1">{t(neverAccepted ? "legalUpdate.missingText" : "legalUpdate.changedText")}</p>

        <ul className="mt-1 flex flex-wrap gap-x-6">
          {LEGAL_KINDS.map((kind) => (
            <li key={kind}>
              <a
                href={legalVersionPath(kind, status.current[kind])}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex min-h-11 items-center gap-1.5 rounded font-semibold text-primary underline underline-offset-2 hover:no-underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                {t("legalVersions.named", { document: t(LEGAL_TITLE_KEYS[kind]), version: status.current[kind] })}
                <ExternalLink className="h-4 w-4 shrink-0" aria-hidden />
                <span className="sr-only">{t("legalUpdate.newTab")}</span>
              </a>
            </li>
          ))}
        </ul>

        <div className="mt-1 flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between sm:gap-6">
          {/* Toute la ligne coche la case : cible tactile d'au moins 44 px */}
          <label htmlFor={`${id}-accept`} className="flex min-h-11 cursor-pointer items-center gap-3 py-2">
            <Checkbox
              ref={checkboxRef}
              id={`${id}-accept`}
              checked={checked}
              onCheckedChange={(value) => {
                setCheckedFor(value === true ? shownVersions : null);
                setError(undefined);
              }}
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
      </div>
    </section>
  );
}
