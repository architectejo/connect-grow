import { useEffect, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Loader2 } from "lucide-react";
import { ResponsiveDialog } from "@/components/common/ResponsiveDialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { useConfirmStepUp, useRequestStepUp } from "@/hooks/use-backoffice";
import { isValidOtpCode, stepUpErrorKey } from "@/lib/backoffice";

interface StepUpDialogProps {
  open: boolean;
  onConfirmed: () => void;
  onCancel: () => void;
}

/** « Confirmez votre identité » : code SMS à usage unique ouvrant une fenêtre de quelques minutes pour les actions sensibles. */
export function StepUpDialog({ open, onConfirmed, onCancel }: StepUpDialogProps) {
  const { t } = useTranslation();
  const request = useRequestStepUp();
  const confirm = useConfirmStepUp();
  const [sent, setSent] = useState(false);
  const [code, setCode] = useState("");
  const [error, setError] = useState<string>();

  useEffect(() => {
    if (open) {
      setSent(false);
      setCode("");
      setError(undefined);
    }
  }, [open]);

  const send = () => {
    setError(undefined);
    request.mutate(undefined, {
      onSuccess: () => setSent(true),
      onError: (err) => setError(t(stepUpErrorKey(err))),
    });
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!isValidOtpCode(code)) {
      setError(t("backoffice.stepUp.errors.otp_invalid"));
      return;
    }
    setError(undefined);
    confirm.mutate(code.trim(), {
      onSuccess: () => onConfirmed(),
      onError: (err) => {
        setError(t(stepUpErrorKey(err)));
        // Code expiré ou essais épuisés : il faut demander un nouveau code
        const key = stepUpErrorKey(err);
        if (key.endsWith("otp_expired") || key.endsWith("otp_attempts_exceeded")) setSent(false);
      },
    });
  };

  return (
    <ResponsiveDialog
      open={open}
      onOpenChange={(next) => !next && onCancel()}
      title={t("backoffice.stepUp.title")}
      description={t("backoffice.stepUp.description")}
      dismissible={false}
    >
      <form onSubmit={submit} className="space-y-4" noValidate>
        {sent ? (
          <div className="space-y-1.5">
            <Label htmlFor="step-up-code">{t("backoffice.stepUp.codeLabel")}</Label>
            <Input
              id="step-up-code"
              value={code}
              onChange={(e) => setCode(e.target.value)}
              inputMode="numeric"
              autoComplete="one-time-code"
              maxLength={8}
              aria-invalid={!!error}
              aria-describedby={error ? "step-up-error" : undefined}
              autoFocus
            />
            <p className="text-xs text-muted-foreground">{t("backoffice.stepUp.sentHint")}</p>
          </div>
        ) : (
          <p className="text-sm text-muted-foreground">{t("backoffice.stepUp.intro")}</p>
        )}
        {error && (
          <p id="step-up-error" role="alert" className="text-sm text-destructive">
            {error}
          </p>
        )}
        <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
          <Button type="button" variant="outline" onClick={onCancel}>
            {t("backoffice.stepUp.cancel")}
          </Button>
          {sent ? (
            <>
              <Button type="button" variant="ghost" onClick={send} disabled={request.isPending}>
                {t("backoffice.stepUp.resend")}
              </Button>
              <Button type="submit" disabled={confirm.isPending}>
                {confirm.isPending && <Loader2 className="mr-2 h-4 w-4 animate-spin" aria-hidden />}
                {t("backoffice.stepUp.confirm")}
              </Button>
            </>
          ) : (
            <Button type="button" onClick={send} disabled={request.isPending}>
              {request.isPending && <Loader2 className="mr-2 h-4 w-4 animate-spin" aria-hidden />}
              {t("backoffice.stepUp.send")}
            </Button>
          )}
        </div>
      </form>
    </ResponsiveDialog>
  );
}
