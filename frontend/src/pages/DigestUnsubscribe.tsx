import { useEffect, useRef } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import { useDigestUnsubscribe } from "@/hooks/use-push";
import { httpStatus } from "@/lib/errors";

/** Page publique : désabonnement du résumé quotidien depuis le lien de l'e-mail (L1-08). */
export default function DigestUnsubscribe() {
  const { t } = useTranslation();
  const [params] = useSearchParams();
  const token = params.get("token") ?? "";
  const { mutate, isPending, isSuccess, isError, error } = useDigestUnsubscribe();
  const started = useRef(false);

  useEffect(() => {
    if (token && !started.current) {
      started.current = true;
      mutate(token);
    }
  }, [token, mutate]);

  const invalid = !token || (isError && httpStatus(error) === 400);
  return (
    <main className="mx-auto max-w-md space-y-4 p-6 text-center">
      <h1 className="text-2xl font-bold">{t("pushSettings.unsubscribe.title")}</h1>
      <div role="status" aria-live="polite" className="space-y-2">
        {invalid ? (
          <p>{t("pushSettings.unsubscribe.invalid")}</p>
        ) : isSuccess ? (
          <>
            <p className="font-medium">{t("pushSettings.unsubscribe.done")}</p>
            <p className="text-sm text-muted-foreground">{t("pushSettings.unsubscribe.doneHelp")}</p>
          </>
        ) : isError ? (
          <>
            <p>{t("pushSettings.unsubscribe.failed")}</p>
            <Button type="button" onClick={() => mutate(token)} disabled={isPending}>{t("common.retry")}</Button>
          </>
        ) : (
          <p>{t("pushSettings.unsubscribe.working")}</p>
        )}
      </div>
      <Button asChild variant="outline"><Link to="/">{t("pushSettings.unsubscribe.home")}</Link></Button>
    </main>
  );
}
