import { useState } from "react";
import { Share2 } from "lucide-react";
import { useTranslation } from "react-i18next";
import { Button, type ButtonProps } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { ShareLinks, type ShareContent } from "./ShareLinks";

interface ShareMenuProps extends ShareContent {
  /** Nom accessible du bouton d'ouverture. */
  label: string;
  variant?: ButtonProps["variant"];
  className?: string;
}

/** Bouton « Partager » d'une page publique : les liens de `ShareLinks` dans une bulle. */
export function ShareMenu({ label, variant = "outline", className, ...content }: ShareMenuProps) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button variant={variant} size="icon" className={className} aria-label={label}>
          <Share2 />
        </Button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-64 rounded-xl p-2" aria-label={t("share.title")}>
        <p className="px-2 pb-1 text-sm font-bold">{t("share.title")}</p>
        <ShareLinks {...content} onDone={() => setOpen(false)} />
      </PopoverContent>
    </Popover>
  );
}
