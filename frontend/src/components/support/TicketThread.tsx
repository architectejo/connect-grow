import { useState } from "react";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";
import type { SupportTicket, Uuid } from "@/api/types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { useCloseTicket, useReplyTicket, useSupportConfig } from "@/hooks/use-support";
import { formatLongDate } from "@/lib/format";
import { supportErrorMessage } from "@/lib/support";

interface Props {
  ticket: SupportTicket;
  /** Code de suivi d'un visiteur ; absent pour un membre connecté. */
  token?: string | null;
}

/** Fil de messages d'une demande, réponse et fermeture (membre seulement). */
export function TicketThread({ ticket, token }: Props) {
  const { t } = useTranslation();
  const id: Uuid = ticket.id;
  const config = useSupportConfig();
  const reply = useReplyTicket(id, token);
  const close = useCloseTicket(id);
  const [body, setBody] = useState("");
  const [error, setError] = useState<string | null>(null);
  const closed = ticket.status === "CLOSED";
  const max = config.data?.message_max_length ?? 2000;

  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    if (!body.trim()) {
      setError(t("support.validation.body"));
      return;
    }
    if (body.length > max) {
      setError(t("support.validation.bodyTooLong"));
      return;
    }
    setError(null);
    reply.mutate(body.trim(), {
      onSuccess: () => {
        setBody("");
        toast.success(t("support.thread.replySent"));
      },
      onError: (e) => setError(supportErrorMessage(e)),
    });
  };

  const onClose = () => {
    if (!window.confirm(t("support.thread.closeConfirm"))) return;
    close.mutate(undefined, {
      onSuccess: () => toast.success(t("support.thread.closedToast")),
      onError: (e) => toast.error(supportErrorMessage(e)),
    });
  };

  return (
    <section className="space-y-6" aria-label={t("support.thread.title")}>
      <header className="space-y-2 rounded-2xl border bg-card p-4">
        <div className="flex flex-wrap items-center gap-2">
          <Badge variant="outline">{ticket.reference}</Badge>
          <Badge>{t(`support.status.${ticket.status}`)}</Badge>
          <Badge variant="secondary">{t(`support.category.${ticket.category}`)}</Badge>
        </div>
        <h2 className="text-lg font-bold">{ticket.subject}</h2>
        <p className="text-xs text-muted-foreground">{formatLongDate(ticket.created_at)}</p>
      </header>

      <ol className="space-y-3" aria-label={t("support.thread.title")}>
        {ticket.messages.map((message) => (
          <li
            key={message.id}
            className={`rounded-2xl border p-4 ${message.from_staff ? "bg-primary/5" : "bg-card"}`}
          >
            <p className="mb-1 text-xs font-semibold text-muted-foreground">
              {message.from_staff ? t("support.thread.fromStaff") : t("support.thread.fromYou")} · {formatLongDate(message.created_at)}
            </p>
            <p className="whitespace-pre-wrap text-sm">{message.body}</p>
          </li>
        ))}
      </ol>

      {closed ? (
        <p className="rounded-xl bg-muted p-4 text-sm text-muted-foreground">{t("support.thread.closed")}</p>
      ) : (
        <form onSubmit={submit} className="space-y-3" noValidate>
          <div className="space-y-1.5">
            <Label htmlFor="support-reply">{t("support.thread.reply")}</Label>
            <Textarea
              id="support-reply"
              value={body}
              rows={4}
              maxLength={max}
              onChange={(e) => setBody(e.target.value)}
              aria-invalid={!!error}
              aria-describedby={error ? "support-reply-error" : undefined}
            />
            {ticket.status === "RESOLVED" && <p className="text-xs text-muted-foreground">{t("support.thread.reopenHint")}</p>}
            {error && (
              <p id="support-reply-error" role="alert" className="text-sm text-destructive">
                {error}
              </p>
            )}
          </div>
          <div className="flex flex-wrap gap-2">
            <Button type="submit" disabled={reply.isPending}>
              {t("support.thread.sendReply")}
            </Button>
            {!token && (
              <Button type="button" variant="outline" disabled={close.isPending} onClick={onClose}>
                {t("support.thread.close")}
              </Button>
            )}
          </div>
        </form>
      )}
    </section>
  );
}
