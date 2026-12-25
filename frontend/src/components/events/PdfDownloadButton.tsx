import { useTranslation } from "react-i18next";
import { Download, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { usePrivateDownload } from "@/hooks/use-private-download";
import { describeEventError } from "@/lib/events";

interface PdfDownloadButtonProps {
  /** Route de l'API, relative (`events/tickets/<id>/pdf/`). */
  url: string;
  filename: string;
  label: string;
  /** Nom complet quand plusieurs boutons portent le même texte ; commence par `label`. */
  accessibleLabel?: string;
}

/** Billets en PDF. Le fichier porte le QR : il passe par le jeton de session, sans adresse publique ni cache. */
export function PdfDownloadButton({ url, filename, label, accessibleLabel }: PdfDownloadButtonProps) {
  const { t } = useTranslation();
  const online = useOnlineStatus();
  const download = usePrivateDownload();

  return (
    <div className="flex flex-col items-center gap-1.5">
      <Button type="button" variant="outline" className="min-h-11" aria-label={accessibleLabel} disabled={!online || download.isPending} onClick={() => download.mutate({ url, filename })}>
        {download.isPending ? <Loader2 className="animate-spin" aria-hidden /> : <Download aria-hidden />}
        {label}
      </Button>
      {!online && <p className="text-center text-xs text-muted-foreground">{t("events.ticket.pdfOffline")}</p>}
      {download.isError && (
        <p role="alert" className="max-w-xs text-center text-sm font-medium text-destructive">
          {describeEventError(download.error)}
        </p>
      )}
    </div>
  );
}
