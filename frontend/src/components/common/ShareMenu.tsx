import { useState } from "react";
import { ExternalLink, Link as LinkIcon, Share2 } from "lucide-react";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";
import { Button, type ButtonProps } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { shareTargets } from "@/lib/share";

interface ShareMenuProps {
  /** Lien canonique à partager. */
  url: string;
  title: string;
  /** Texte accompagnant le lien ; par défaut, le titre. */
  text?: string;
  /** Nom accessible du bouton d'ouverture. */
  label: string;
  variant?: ButtonProps["variant"];
  className?: string;
}

const itemClass = "w-full justify-start";

/** Partage d'une page publique : copie du lien, WhatsApp, Facebook, X et partage natif de l'appareil s'il existe. */
export function ShareMenu({ url, title, text = title, label, variant = "outline", className }: ShareMenuProps) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const hasNativeShare = typeof navigator !== "undefined" && typeof navigator.share === "function";

  const copy = async () => {
    setOpen(false);
    try {
      await navigator.clipboard.writeText(url);
      toast.success(t("feedback.linkCopied"));
    } catch {
      toast.error(t("feedback.linkCopyFailed"));
    }
  };

  const nativeShare = async () => {
    setOpen(false);
    try {
      await navigator.share({ title, text, url });
    } catch (error) {
      // Fermeture par l'utilisateur : rien à signaler ; sinon on copie le lien
      if ((error as DOMException)?.name !== "AbortError") await copy();
    }
  };

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button variant={variant} size="icon" className={className} aria-label={label}>
          <Share2 />
        </Button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-64 rounded-xl p-2" aria-label={t("share.title")}>
        <p className="px-2 pb-1 text-sm font-bold">{t("share.title")}</p>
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
                  onClick={() => setOpen(false)}
                >
                  <ExternalLink aria-hidden /> {t(`share.${network}`)}
                </a>
              </Button>
            </li>
          ))}
        </ul>
      </PopoverContent>
    </Popover>
  );
}
