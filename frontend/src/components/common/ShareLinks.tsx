import { ExternalLink, Link as LinkIcon, Share2 } from "lucide-react";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { shareTargets } from "@/lib/share";

export interface ShareContent {
  /** Lien canonique à partager. */
  url: string;
  title: string;
  /** Texte accompagnant le lien ; par défaut, le titre. */
  text?: string;
}

const itemClass = "w-full justify-start";

/** Copie du lien, WhatsApp, Facebook, X, LinkedIn et partage natif de l'appareil s'il existe. */
export function ShareLinks({ url, title, text = title, onDone }: ShareContent & { onDone?: () => void }) {
  const { t } = useTranslation();
  const hasNativeShare = typeof navigator !== "undefined" && typeof navigator.share === "function";

  const copy = async () => {
    onDone?.();
    try {
      await navigator.clipboard.writeText(url);
      toast.success(t("feedback.linkCopied"));
    } catch {
      toast.error(t("feedback.linkCopyFailed"));
    }
  };

  const nativeShare = async () => {
    onDone?.();
    try {
      await navigator.share({ title, text, url });
    } catch (error) {
      // Fermeture par l'utilisateur : rien à signaler ; sinon on copie le lien
      if ((error as DOMException)?.name !== "AbortError") await copy();
    }
  };

  return (
    <ul className="space-y-0.5">
      {hasNativeShare && (
        <li>
          <Button variant="ghost" className={itemClass} onClick={() => void nativeShare()}>
            <Share2 aria-hidden /> {t("share.native")}
          </Button>
        </li>
      )}
      <li>
        <Button variant="ghost" className={itemClass} onClick={() => void copy()}>
          <LinkIcon aria-hidden /> {t("share.copy")}
        </Button>
      </li>
      {shareTargets(url, text).map(({ network, href }) => (
        <li key={network}>
          <Button asChild variant="ghost" className={itemClass}>
            <a
              href={href}
              target="_blank"
              rel="noopener noreferrer"
              aria-label={t("share.newTab", { network: t(`share.${network}`) })}
              onClick={onDone}
            >
              <ExternalLink aria-hidden /> {t(`share.${network}`)}
            </a>
          </Button>
        </li>
      ))}
    </ul>
  );
}
