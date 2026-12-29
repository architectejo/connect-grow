import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import { serverShareUrl, shareUrl, type ShareKind } from "@/lib/share";
import { ResponsiveDialog } from "./ResponsiveDialog";
import { ShareLinks } from "./ShareLinks";

export interface Publication {
  kind: ShareKind;
  id: string;
  title: string;
}

const paths: Record<ShareKind, string> = { offer: "/post", event: "/events", job: "/jobs", campaign: "/campaigns" };

/**
 * « Publier aussi sur mes réseaux » (CDC 3.8) : proposé après une publication réussie. De simples liens de partage :
 * aucune publication automatique, aucun compte tiers connecté. `publication` à `null` : rien n'est affiché.
 */
export function SharePrompt({ publication, onClose }: { publication: Publication | null; onClose: () => void }) {
  const { t } = useTranslation();
  if (!publication) return null;
  const { kind, id, title } = publication;

  return (
    <ResponsiveDialog open onOpenChange={(open) => !open && onClose()} title={t("sharePrompt.title")} description={t("sharePrompt.description")}>
      <ShareLinks
        url={serverShareUrl(kind, id, shareUrl(null, `${paths[kind]}/${id}`))}
        title={title}
        text={t("share.text", { title })}
      />
      <Button type="button" variant="outline" className="mt-3 w-full" onClick={onClose}>
        {t("sharePrompt.later")}
      </Button>
    </ResponsiveDialog>
  );
}
