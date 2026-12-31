import { useRef, useState, type MouseEvent } from "react";
import { useTranslation } from "react-i18next";
import { Copy, Info, MessageCircle, Share2 } from "lucide-react";
import type { ManagedEvent } from "@/api/types";
import { Button } from "@/components/ui/button";
import { formatDateTime } from "@/lib/format";
import { copyText, shareTargets } from "@/lib/share";

interface NotifyStaffBlockProps {
  event: Pick<ManagedEvent, "title" | "status" | "starts_at" | "venue_name">;
}

/**
 * La désignation n'envoie aucune notification : l'organisateur prévient lui-même. Le message ne contient ni le nom de la
 * personne ni un téléphone, et n'est proposé à aucun réseau public.
 */
export function NotifyStaffBlock({ event }: NotifyStaffBlockProps) {
  const { t } = useTranslation();
  const field = useRef<HTMLTextAreaElement>(null);
  const [feedback, setFeedback] = useState<"copied" | "copyFailed" | null>(null);
  const draft = event.status === "DRAFT";
  const url = new URL("/events/check-ins", window.location.origin).toString();
  const text = t("events.staff.shareText", { title: event.title, date: formatDateTime(event.starts_at), venue: event.venue_name });
  const message = `${text} ${url}`;
  const canShare = typeof navigator !== "undefined" && typeof navigator.share === "function";

  const copy = async (e: MouseEvent<HTMLButtonElement>) => {
    const button = e.currentTarget;
    setFeedback(null);
    setFeedback((await copyText(message, field.current)) ? "copied" : "copyFailed");
    button.focus(); // le repli `execCommand` a pu déplacer le focus sur le champ caché
  };
  const share = async () => {
    try {
      await navigator.share({ text, url });
    } catch {
      /* annulation ou refus de l'appareil : « Copier le message » reste proposé */
    }
  };

  return (
    <div className="space-y-3 rounded-xl bg-muted/50 p-4">
      <p className="flex items-start gap-2 text-sm">
        <Info className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
        {t(draft ? "events.staff.notifyDraft" : "events.staff.notifyText")}
      </p>
      {!draft && (
        <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap">
          {canShare ? (
            <Button type="button" variant="outline" className="min-h-11" onClick={share}>
              <Share2 aria-hidden /> {t("events.staff.share")}
            </Button>
          ) : (
            <Button asChild variant="outline" className="min-h-11">
              <a href={shareTargets(url, text)[0].href} target="_blank" rel="noopener noreferrer">
                <MessageCircle aria-hidden /> {t("events.staff.shareWhatsapp")}
              </a>
            </Button>
          )}
          <Button type="button" variant="outline" className="min-h-11" onClick={copy}>
            <Copy aria-hidden /> {t("events.staff.copy")}
          </Button>
        </div>
      )}
      {!draft && (
        // Repli de copie pour les navigateurs sans presse-papiers
        <textarea ref={field} readOnly value={message} tabIndex={-1} aria-hidden className="sr-only" />
      )}
      {/* Région propre au bloc et toujours montée : celle du panneau est masquée aux lecteurs d'écran sous la fenêtre modale */}
      <p role="status" className="text-sm font-medium">
        {feedback ? t(`events.staff.${feedback}`) : ""}
      </p>
    </div>
  );
}
