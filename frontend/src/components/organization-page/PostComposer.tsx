import { useEffect, useRef, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { ImagePlus, X } from "lucide-react";
import type { Uuid } from "@/api/types";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { fieldErrorMessage, usePublishPost } from "@/hooks/use-organization-page";

/**
 * Formulaire de publication. Affiché seulement à un membre dont la liste `contexts/` porte `offer.edit` ; le serveur
 * décide pourtant : un 403 est affiché en français (hook), le formulaire n'annonce jamais une publication réussie avant le 201.
 */
export function PostComposer({ orgId }: { orgId: Uuid }) {
  const { t } = useTranslation();
  const publish = usePublishPost(orgId);
  const [body, setBody] = useState("");
  const [image, setImage] = useState<File | null>(null);
  const [localError, setLocalError] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const [preview, setPreview] = useState<string | null>(null);

  useEffect(() => {
    if (!image) {
      setPreview(null);
      return;
    }
    const url = URL.createObjectURL(image);
    setPreview(url);
    return () => URL.revokeObjectURL(url);
  }, [image]);

  const bodyError = localError ?? fieldErrorMessage(publish.error, "body");
  const imageError = fieldErrorMessage(publish.error, "image");

  const clearImage = () => {
    setImage(null);
    if (fileRef.current) fileRef.current.value = "";
  };

  const onSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (!body.trim()) {
      setLocalError(t("orgPage.composer.bodyRequired"));
      return;
    }
    setLocalError(null);
    publish.mutate(
      { body, image },
      {
        onSuccess: () => {
          setBody("");
          clearImage();
        },
      },
    );
  };

  return (
    <form onSubmit={onSubmit} className="space-y-3 rounded-2xl border bg-card p-4 shadow-soft" noValidate>
      <Label htmlFor="org-post-body" className="text-base font-bold">
        {t("orgPage.composer.title")}
      </Label>
      <Textarea
        id="org-post-body"
        value={body}
        rows={3}
        placeholder={t("orgPage.composer.bodyPlaceholder")}
        aria-label={t("orgPage.composer.bodyLabel")}
        aria-invalid={!!bodyError}
        aria-describedby={bodyError ? "org-post-body-error" : undefined}
        onChange={(event) => setBody(event.target.value)}
      />
      {bodyError && (
        <p id="org-post-body-error" role="alert" className="text-sm text-destructive">
          {bodyError}
        </p>
      )}
      {preview && (
        <div className="relative w-40">
          <img src={preview} alt={t("orgPage.posts.imageAlt")} className="h-28 w-40 rounded-lg object-cover" />
          <Button
            type="button"
            size="icon"
            variant="secondary"
            className="absolute -right-2 -top-2 h-7 w-7 rounded-full"
            aria-label={t("orgPage.composer.removeImage")}
            onClick={clearImage}
          >
            <X aria-hidden />
          </Button>
        </div>
      )}
      {imageError && (
        <p role="alert" className="text-sm text-destructive">
          {imageError}
        </p>
      )}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <input
            ref={fileRef}
            type="file"
            accept="image/jpeg,image/png,image/webp,image/gif"
            className="sr-only"
            tabIndex={-1}
            aria-hidden
            onChange={(event) => setImage(event.target.files?.[0] ?? null)}
          />
          <Button type="button" variant="outline" size="sm" onClick={() => fileRef.current?.click()}>
            <ImagePlus aria-hidden /> {t("orgPage.composer.imageLabel")}
          </Button>
        </div>
        <Button type="submit" disabled={publish.isPending}>
          {publish.isPending ? t("orgPage.composer.submitting") : t("orgPage.composer.submit")}
        </Button>
      </div>
    </form>
  );
}
