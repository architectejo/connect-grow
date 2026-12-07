import { useRef } from "react";
import { useTranslation } from "react-i18next";
import { FileText, Upload, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { formatFileSize } from "@/lib/image";
import { PDF_ACCEPT_ATTR } from "@/lib/recruitment";

interface PdfFieldProps {
  id: string;
  label: string;
  hint: string;
  file: File | null;
  onChange: (file: File | null) => void;
  error?: string;
  disabled?: boolean;
}

/**
 * Choix d'un fichier PDF (CV, document de soumission). Le contrôle de type et de taille se fait à l'envoi
 * (`validateApplication`, `validateBid`) ; le contenu n'est jamais lu ni affiché ici.
 */
export function PdfField({ id, label, hint, file, onChange, error, disabled }: PdfFieldProps) {
  const { t } = useTranslation();
  const inputRef = useRef<HTMLInputElement>(null);
  return (
    <div className="space-y-1.5">
      <Label htmlFor={id}>{label}</Label>
      <p id={`${id}-hint`} className="text-sm text-muted-foreground">
        {hint}
      </p>
      <input
        ref={inputRef}
        id={id}
        type="file"
        accept={PDF_ACCEPT_ATTR}
        className="sr-only"
        disabled={disabled}
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? [`${id}-hint`, `${id}-error`].join(" ") : `${id}-hint`}
        onChange={(event) => {
          onChange(event.target.files?.[0] ?? null);
          event.target.value = "";
        }}
      />
      <div className="flex flex-wrap items-center gap-2">
        <Button type="button" variant="outline" disabled={disabled} onClick={() => inputRef.current?.click()}>
          <Upload aria-hidden />
          {file ? t("recruitment.file.change") : t("recruitment.file.choose")}
        </Button>
        {file && (
          <>
            <span className="inline-flex min-w-0 items-center gap-1.5 text-sm">
              <FileText className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden />
              <span className="truncate">{file.name}</span>
              <span className="shrink-0 text-muted-foreground">({formatFileSize(file.size)})</span>
            </span>
            <Button type="button" variant="ghost" size="sm" disabled={disabled} onClick={() => onChange(null)} aria-label={t("recruitment.file.remove")}>
              <X aria-hidden />
            </Button>
          </>
        )}
      </div>
      {error && (
        <p id={`${id}-error`} role="alert" className="text-sm font-medium text-destructive">
          {error}
        </p>
      )}
    </div>
  );
}
