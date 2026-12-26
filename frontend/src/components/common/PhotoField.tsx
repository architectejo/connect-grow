import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Loader2, Trash2, Undo2, type LucideIcon } from "lucide-react";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button, buttonVariants } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { ACCEPTED_IMAGE_TYPES, compressImage } from "@/lib/image";
import { ImageWithFallback } from "./ImageWithFallback";

/** Retrait de la photo enregistrée : envoyé seul, tout de suite, sans attendre l'enregistrement du formulaire. */
export interface PhotoRemoval {
  /** Envoie le retrait ; `done` est appelé à la réponse, acceptée ou refusée. */
  run: (done: () => void) => void;
  isPending: boolean;
  isSuccess: boolean;
  /** Refus déjà traduit. */
  error: string | null;
  /** Oublie le dernier retrait, réussi ou refusé : une autre photo est choisie ou enregistrée. */
  reset: () => void;
}

interface PhotoFieldProps {
  id: string;
  label: string;
  /** Photo enregistrée sur le serveur. */
  saved?: string | null;
  /** Photo choisie, pas encore enregistrée. */
  file?: File | null;
  /** Absent : aucune photo ne peut être choisie, seul le retrait reste possible. */
  onFile?: (file: File | null) => void;
  /** La photo choisie est en cours d'allègement : l'écran n'enregistre pas avant la fin, sinon le fichier lourd partirait. */
  onPreparing?: (preparing: boolean) => void;
  /** Absent : la photo enregistrée ne se retire pas (création, contenu conservé). */
  removal?: PhotoRemoval;
  /** Le serveur a refusé la photo choisie. */
  invalid?: boolean;
  disabled?: boolean;
  /** Visuel neutre affiché sans photo, le même que sur la carte et la fiche. */
  fallbackIcon: LucideIcon;
}

/** Photo d'une fiche (événement, campagne) : aperçu, choix, annulation du choix et retrait définitif confirmé. */
export function PhotoField({ id, label, saved, file = null, onFile, onPreparing, removal, invalid, disabled, fallbackIcon }: PhotoFieldProps) {
  const { t } = useTranslation();
  const online = useOnlineStatus();
  const inputRef = useRef<HTMLInputElement>(null);
  const removeRef = useRef<HTMLButtonElement>(null);
  const statusRef = useRef<HTMLParagraphElement>(null);
  const current = useRef<File | null>(null);
  const [preview, setPreview] = useState<string>();
  const [confirming, setConfirming] = useState(false);
  const [preparing, setPreparing] = useState(false);
  const errorId = `${id}-error`;
  const src = file ? preview : saved;
  const busy = disabled || !!removal?.isPending;

  useEffect(() => {
    current.current = file;
    if (!file) {
      // Choix annulé ou enregistré : le même fichier doit pouvoir être choisi de nouveau
      setPreview(undefined);
      if (inputRef.current) inputRef.current.value = "";
      return;
    }
    const url = URL.createObjectURL(file);
    setPreview(url);
    return () => URL.revokeObjectURL(url);
  }, [file]);

  useEffect(() => {
    if (invalid) inputRef.current?.focus();
  }, [invalid]);

  const prepare = (value: boolean) => {
    setPreparing(value);
    onPreparing?.(value);
  };
  const choose = async (chosen: File | null) => {
    current.current = chosen;
    onFile?.(chosen);
    prepare(!!chosen);
    if (!chosen) return;
    removal?.reset();
    const light = await compressImage(chosen); // réseau faible et taille maximale du serveur
    if (current.current !== chosen) return; // choix annulé ou remplacé entre-temps
    onFile?.(light);
    prepare(false);
  };

  const status = preparing ? t("photoField.preparing") : file ? t(saved ? "photoField.pendingReplace" : "photoField.pending") : !saved && removal?.isSuccess ? t("photoField.removed") : "";

  return (
    <div className="space-y-2">
      {onFile ? <Label htmlFor={id}>{label}</Label> : <p className="text-sm font-medium">{label}</p>}
      <ImageWithFallback
        src={src}
        alt={t(file ? "photoField.chosenAlt" : "photoField.savedAlt")}
        fallbackIcon={fallbackIcon}
        fallbackLabel={t(src ? "photoField.unreadable" : "photoField.none")}
        wrapperClassName="aspect-[16/9] w-full max-w-xs rounded-xl border"
      />
      {onFile && (
        <>
          <Input
            ref={inputRef}
            id={id}
            type="file"
            accept={ACCEPTED_IMAGE_TYPES.join(",")}
            disabled={busy}
            aria-invalid={invalid || undefined}
            aria-describedby={[invalid && errorId, `${id}-help`].filter(Boolean).join(" ")}
            onChange={(e) => void choose(e.target.files?.[0] ?? null)}
            className="h-auto py-2"
          />
          <p id={`${id}-help`} className="text-xs text-muted-foreground">
            {t("imageField.hint")}
          </p>
        </>
      )}
      <p ref={statusRef} tabIndex={-1} role="status" className="text-sm text-muted-foreground outline-none">
        {status}
      </p>
      {invalid ? (
        <p id={errorId} className="text-sm font-medium text-destructive">
          {t("photoField.refused")}
        </p>
      ) : (
        saved && // réponse perdue mais photo bien retirée : la relecture le montre, l'erreur ne vaut plus
        removal?.error && (
          <p id={errorId} role="alert" className="text-sm font-medium text-destructive">
            {removal.error}
          </p>
        )
      )}

      {file ? (
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={busy}
          onClick={() => {
            void choose(null);
            inputRef.current?.focus();
          }}
        >
          <Undo2 aria-hidden /> {t("photoField.undo")}
        </Button>
      ) : (
        saved &&
        removal && (
          <Button
            ref={removeRef}
            type="button"
            variant="outline"
            size="sm"
            className="text-destructive"
            disabled={busy || !online}
            aria-describedby={removal.error ? errorId : undefined}
            onClick={() => setConfirming(true)}
          >
            <Trash2 aria-hidden /> {t("photoField.remove")}
          </Button>
        )
      )}

      {!onFile && saved && removal && !online && <p className="text-sm text-muted-foreground">{t("common.offlineAction")}</p>}

      {removal && (
        <AlertDialog open={confirming} onOpenChange={(open) => !removal.isPending && setConfirming(open)}>
          <AlertDialogContent
            onCloseAutoFocus={(e) => {
              // Photo retirée : son bouton n'existe plus, le focus va au champ, sinon à la phrase qui le confirme
              e.preventDefault();
              (removeRef.current ?? inputRef.current ?? statusRef.current)?.focus();
            }}
          >
            <AlertDialogHeader>
              <AlertDialogTitle>{t("photoField.confirmTitle")}</AlertDialogTitle>
              <AlertDialogDescription>{t("photoField.confirmText")}</AlertDialogDescription>
            </AlertDialogHeader>
            <p role="status" className="text-sm text-muted-foreground">
              {!online && t("common.offlineAction")}
            </p>
            <AlertDialogFooter>
              <AlertDialogCancel disabled={removal.isPending}>{t("photoField.keep")}</AlertDialogCancel>
              <AlertDialogAction
                className={buttonVariants({ variant: "destructive" })}
                disabled={removal.isPending || !online}
                onClick={(e) => {
                  e.preventDefault();
                  removal.run(() => setConfirming(false));
                }}
              >
                {removal.isPending && <Loader2 className="animate-spin" aria-hidden />}
                {t("photoField.confirm")}
              </AlertDialogAction>
            </AlertDialogFooter>
          </AlertDialogContent>
        </AlertDialog>
      )}
    </div>
  );
}
