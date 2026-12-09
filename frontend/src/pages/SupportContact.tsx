import { useState } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";
import { ShieldAlert } from "lucide-react";
import type { SupportTicket, SupportTicketCategory } from "@/api/types";
import { ErrorState } from "@/components/common";
import { AppShell } from "@/components/layout/AppShell";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { useAuth } from "@/contexts/AuthContext";
import { useCreateTicket, useSupportConfig } from "@/hooks/use-support";
import { guestToken, supportErrorMessage, validateTicketForm } from "@/lib/support";

const selectClass =
  "flex h-10 w-full rounded-md border border-input bg-background px-3 py-2 text-sm ring-offset-background focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";

/** Formulaire « Contacter le support » : membre connecté ou visiteur avec e-mail. */
const SupportContact = () => {
  const { t } = useTranslation();
  const { isAuthenticated } = useAuth();
  const config = useSupportConfig();
  const create = useCreateTicket();
  const [values, setValues] = useState({ email: "", category: "", subject: "", body: "", context: "", error_reference: "" });
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [created, setCreated] = useState<SupportTicket | null>(null);
  const max = config.data?.message_max_length ?? 2000;
  const set = (key: keyof typeof values) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>) =>
    setValues((v) => ({ ...v, [key]: e.target.value }));

  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    const found = validateTicketForm(values, { guest: !isAuthenticated, maxLength: max });
    setErrors(found);
    setFormError(null);
    if (Object.keys(found).length) return;
    create.mutate(
      {
        subject: values.subject.trim(),
        category: values.category as SupportTicketCategory,
        body: values.body.trim(),
        ...(values.context.trim() && { context: values.context.trim() }),
        ...(values.error_reference.trim() && { error_reference: values.error_reference.trim() }),
        ...(!isAuthenticated && { email: values.email.trim() }),
      },
      {
        onSuccess: (ticket) => {
          if (ticket.access_token) guestToken.set(ticket.id, ticket.access_token);
          setCreated(ticket);
        },
        onError: (e) => setFormError(supportErrorMessage(e)),
      },
    );
  };

  const fieldError = (key: string) =>
    errors[key] ? (
      <p id={`err-${key}`} role="alert" className="text-sm text-destructive">
        {t(errors[key])}
      </p>
    ) : null;
  const aria = (key: string) => ({ "aria-invalid": !!errors[key], "aria-describedby": errors[key] ? `err-${key}` : undefined });

  if (created) {
    return (
      <AppShell>
        <section className="mx-auto max-w-xl space-y-4" aria-live="polite">
          <h1 className="text-2xl font-extrabold">{t("support.sentTitle")}</h1>
          <p className="text-sm">{t("support.sentText", { reference: created.reference })}</p>
          {created.access_token && (
            <Alert>
              <ShieldAlert className="h-4 w-4" aria-hidden />
              <AlertTitle>{t("support.guestTokenTitle")}</AlertTitle>
              <AlertDescription className="space-y-3">
                <p>{t("support.guestTokenText")}</p>
                <Label htmlFor="guest-token">{t("support.guestTokenLabel")}</Label>
                <Input id="guest-token" readOnly value={created.access_token} onFocus={(e) => e.currentTarget.select()} className="font-mono" />
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => {
                    void navigator.clipboard?.writeText(created.access_token as string);
                    toast.success(t("support.copied"));
                  }}
                >
                  {t("support.copy")}
                </Button>
              </AlertDescription>
            </Alert>
          )}
          <Button asChild>
            <Link to={created.access_token ? `/aide/suivi/${created.id}` : `/aide/demandes/${created.id}`}>
              {created.access_token ? t("support.guestTrack") : t("support.memberTrack")}
            </Link>
          </Button>
        </section>
      </AppShell>
    );
  }

  return (
    <AppShell>
      <header className="mb-6 space-y-1">
        <h1 className="text-2xl font-extrabold md:text-3xl">{t("support.contactTitle")}</h1>
        <p className="text-sm text-muted-foreground">{t("support.contactDescription")}</p>
      </header>
      {config.isError ? (
        <ErrorState onRetry={() => void config.refetch()} isRetrying={config.isRefetching} />
      ) : (
        <form onSubmit={submit} noValidate className="mx-auto max-w-xl space-y-4">
          {config.data?.safety_notice && (
            <Alert role="note">
              <ShieldAlert className="h-4 w-4" aria-hidden />
              <AlertTitle>{t("support.safetyTitle")}</AlertTitle>
              <AlertDescription>{config.data.safety_notice}</AlertDescription>
            </Alert>
          )}
          {!isAuthenticated && (
            <div className="space-y-1.5">
              <Label htmlFor="support-email">{t("support.fields.email")}</Label>
              <Input id="support-email" type="email" autoComplete="email" value={values.email} onChange={set("email")} {...aria("email")} />
              <p className="text-xs text-muted-foreground">{t("support.fields.emailHint")}</p>
              {fieldError("email")}
            </div>
          )}
          <div className="space-y-1.5">
            <Label htmlFor="support-category">{t("support.fields.category")}</Label>
            <select id="support-category" className={selectClass} value={values.category} onChange={set("category")} {...aria("category")}>
              <option value="">{t("support.fields.choose")}</option>
              {config.data?.ticket_categories.map((c) => (
                <option key={c.code} value={c.code}>
                  {c.label}
                </option>
              ))}
            </select>
            {fieldError("category")}
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="support-subject">{t("support.fields.subject")}</Label>
            <Input id="support-subject" maxLength={150} value={values.subject} onChange={set("subject")} {...aria("subject")} />
            {fieldError("subject")}
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="support-body">{t("support.fields.body")}</Label>
            <Textarea id="support-body" rows={6} value={values.body} onChange={set("body")} {...aria("body")} />
            <p className="text-xs text-muted-foreground">{t("support.fields.bodyCount", { count: values.body.length, max })}</p>
            {fieldError("body")}
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="support-context">{t("support.fields.context")}</Label>
            <Input id="support-context" maxLength={255} value={values.context} onChange={set("context")} />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="support-error-ref">{t("support.fields.errorReference")}</Label>
            <Input id="support-error-ref" maxLength={64} value={values.error_reference} onChange={set("error_reference")} />
          </div>
          {formError && (
            <p role="alert" className="text-sm text-destructive">
              {formError}
            </p>
          )}
          <Button type="submit" disabled={create.isPending || config.isLoading}>
            {create.isPending ? t("support.sending") : t("support.send")}
          </Button>
        </form>
      )}
    </AppShell>
  );
};

export default SupportContact;
