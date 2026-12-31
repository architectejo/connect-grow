import { useEffect, useId, useMemo, useRef, useState } from "react";
import { Link, Navigate, useNavigate, useParams } from "react-router-dom";
import { Controller, useForm, type FieldPath } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, ArrowRight, Check, Loader2, Package, Rocket, Wrench } from "lucide-react";
import { toast } from "sonner";
import apiClient from "@/api/client";
import type { Currency, Post } from "@/api/types";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Switch } from "@/components/ui/switch";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { AppShell } from "@/components/layout/AppShell";
import { RequireAuth } from "@/components/layout/AccountShell";
import { CommuneSelect } from "@/components/common/CommuneSelect";
import { AccessDenied, ErrorState, PostCard } from "@/components/common";
import { GeoPointBlock } from "@/components/geo/GeoPointBlock";
import { QuotaMessage, QuotaPanel, QuotaUpgrade } from "@/components/billing/Quota";
import { errorProps, Field, FormAlert } from "@/components/auth/FormFields";
import { MAX_PHOTOS, PhotoPicker, photoSrc, type EditorPhoto } from "@/components/post-editor/PhotoPicker";
import { useTranslation } from "react-i18next";
import i18n from "@/i18n";
import { useFeatures } from "@/hooks/use-features";
import { useActiveContext } from "@/contexts/ActiveContextContext";
import { useAuth } from "@/contexts/AuthContext";
import { marketplaceKeys, useCategories, useCities, usePost } from "@/hooks/use-marketplace";
import { accountKeys } from "@/hooks/use-account";
import { invalidateContexts } from "@/hooks/use-contexts";
import { useQuota } from "@/hooks/use-quota";
import { billingAccess } from "@/lib/billing";
import { QUOTA_SUMMARY_KEY, quotaDenial, quotaDenialText, type QuotaDenial } from "@/lib/quota";
import { categoryIcon } from "@/lib/category-icons";
import { mediaUrl } from "@/lib/media";
import { offerAccess } from "@/lib/post";
import { clearDraft, readDraft, writeDraft } from "@/lib/draft";
import { describeApiError, getApiErrorCode, isRestrictionDenial, restrictionMeasure } from "@/lib/api-errors";
import { RestrictionNotice } from "@/components/common/RestrictionNotice";
import { apiErrorMessage } from "@/lib/errors";
import { contextTypeLabel } from "@/components/layout/ContextSwitcher";
import { parseApiErrors } from "@/lib/validation-core";
import { cn } from "@/lib/utils";

// CDC 3.2 : règles de publication
const TITLE_MIN = 10;
const TITLE_MAX = 100;
const DESCRIPTION_MIN = 20;
const DESCRIPTION_MAX = 3000;

/** Clé du message d'erreur d'un prix saisi (virgule acceptée), ou null s'il est valide. */
function priceIssue(value: string, currency: Currency): "priceRequired" | "priceInvalid" | "priceNegative" | "priceCdfDecimals" | null {
  if (!value.trim()) return "priceRequired";
  const amount = Number(value.replace(",", "."));
  if (Number.isNaN(amount)) return "priceInvalid";
  if (amount < 0) return "priceNegative";
  // Le franc congolais s'affiche sans centimes : même refus que le serveur
  return currency === "CDF" && !Number.isInteger(amount) ? "priceCdfDecimals" : null;
}

const schema = z
  .object({
    post_type: z.enum(["PRODUIT", "SERVICE"]),
    category: z.string().min(1, i18n.t("editor.validation.category")),
    title: z
      .string()
      .trim()
      .min(TITLE_MIN, i18n.t("editor.validation.titleMin", { min: TITLE_MIN }))
      .max(TITLE_MAX, i18n.t("editor.validation.titleMax", { max: TITLE_MAX })),
    description: z
      .string()
      .trim()
      .min(DESCRIPTION_MIN, i18n.t("editor.validation.descriptionMin", { min: DESCRIPTION_MIN }))
      .max(DESCRIPTION_MAX, i18n.t("editor.validation.descriptionMax", { max: DESCRIPTION_MAX })),
    condition: z.enum(["", "NEUF", "OCCASION", "RECONDITIONNE"]),
    stock: z.string(),
    is_quote_only: z.boolean(),
    price: z.string(),
    currency: z.enum(["USD", "CDF"]),
    is_price_negotiable: z.boolean(),
    is_exchangeable: z.boolean(),
    commune: z.string().min(1, i18n.t("editor.validation.commune")),
  })
  .superRefine((values, ctx) => {
    // « Sur devis » : aucun prix ; sinon un prix positif est obligatoire (DEMO-B §1)
    if (!values.is_quote_only) {
      const priceError = priceIssue(values.price, values.currency);
      if (priceError) ctx.addIssue({ code: "custom", path: ["price"], message: i18n.t(`editor.validation.${priceError}`) });
    }
    if (values.post_type === "PRODUIT") {
      if (!values.condition) ctx.addIssue({ code: "custom", path: ["condition"], message: i18n.t("editor.validation.condition") });
      const stock = Number(values.stock);
      if (!Number.isInteger(stock) || stock < 1) ctx.addIssue({ code: "custom", path: ["stock"], message: i18n.t("editor.validation.stock") });
    }
  });

type FormValues = z.infer<typeof schema>;

const defaultValues: FormValues = {
  post_type: "PRODUIT",
  category: "",
  title: "",
  description: "",
  condition: "OCCASION",
  stock: "1",
  is_quote_only: false,
  price: "",
  currency: "USD",
  is_price_negotiable: true,
  is_exchangeable: false,
  commune: "",
};

const steps: { titleKey: string; fields: FieldPath<FormValues>[] }[] = [
  { titleKey: "editor.steps.photos", fields: [] },
  { titleKey: "editor.steps.description", fields: ["post_type", "category", "title", "description", "condition", "stock"] },
  { titleKey: "editor.steps.priceLocation", fields: ["is_quote_only", "price", "currency", "commune"] },
  { titleKey: "editor.steps.preview", fields: [] },
];

/** Étape où corriger un champ refusé par le serveur. */
const stepOfField = (field: string) => {
  if (field === "main_image" || field === "images") return 0;
  const index = steps.findIndex((step) => step.fields.includes(field as FieldPath<FormValues>));
  return index === -1 ? 3 : index;
};

const conditions = ["NEUF", "OCCASION", "RECONDITIONNE"] as const;

function CharCount({ value, min, max }: { value: string; min: number; max: number }) {
  const length = value.trim().length;
  return (
    <span className={cn("tabular-nums", length > 0 && length < min ? "text-destructive" : "text-muted-foreground")}>
      {length}/{max}
    </span>
  );
}

function StepIndicator({ current, onSelect, maxReached }: { current: number; onSelect: (step: number) => void; maxReached: number }) {
  const { t } = useTranslation();
  return (
    <ol className="flex items-center gap-2" aria-label={t("editor.stepsLabel")}>
      {steps.map((step, index) => {
        const done = index < current;
        const active = index === current;
        const reachable = index <= maxReached;
        return (
          <li key={step.titleKey} className="flex flex-1 items-center gap-2" aria-current={active ? "step" : undefined}>
            <button
              type="button"
              disabled={!reachable}
              onClick={() => onSelect(index)}
              className="flex min-w-0 items-center gap-2 disabled:cursor-default"
            >
              <span
                className={cn(
                  "flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-xs font-bold transition-colors",
                  done ? "bg-success text-success-foreground" : active ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground",
                )}
              >
                {done ? <Check className="h-4 w-4" aria-hidden /> : index + 1}
              </span>
              <span className={cn("hidden truncate text-sm font-semibold sm:inline", active ? "text-foreground" : "text-muted-foreground")}>
                {t(step.titleKey)}
              </span>
            </button>
            {index < steps.length - 1 && <span className={cn("h-0.5 flex-1 rounded-full", done ? "bg-success" : "bg-border")} aria-hidden />}
          </li>
        );
      })}
    </ol>
  );
}

/** Télécharge une photo déjà en ligne pour la renvoyer comme photo principale. */
async function fileFromUrl(url: string): Promise<File> {
  const response = await fetch(mediaUrl(url) ?? url);
  if (!response.ok) throw new Error(i18n.t("editor.downloadFailed"));
  const blob = await response.blob();
  return new File([blob], url.split("/").pop() || "photo.webp", { type: blob.type });
}

function PostEditorForm({ post }: { post?: Post }) {
  const isEdit = !!post;
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { user } = useAuth();
  const { active } = useActiveContext();
  // Un brouillon appartient au compte ET au profil sous lequel il a été écrit : il n'est jamais proposé (ni publié)
  // sous un autre profil que celui qui est affiché
  const draftOwner = user?.id ? `${user.id}:${active.type}:${active.id}` : undefined;
  const { data: categories = [] } = useCategories();
  const { data: cities = [] } = useCities();

  const originalPhotos = useMemo<EditorPhoto[]>(() => {
    if (!post) return [];
    const main: EditorPhoto[] = post.main_image ? [{ key: "main", kind: "existing", url: post.main_image, galleryId: null }] : [];
    const gallery: EditorPhoto[] = [...(post.images ?? [])]
      .sort((a, b) => (a.order ?? 0) - (b.order ?? 0))
      .map((img) => ({ key: `g-${img.id}`, kind: "existing", url: img.image, galleryId: img.id }));
    return [...main, ...gallery];
  }, [post]);

  const { t } = useTranslation();
  const { exchangeEnabled } = useFeatures();
  const [step, setStep] = useState(0);
  const [maxReached, setMaxReached] = useState(isEdit ? steps.length - 1 : 0);
  const [photos, setPhotos] = useState<EditorPhoto[]>(originalPhotos);
  const [photoError, setPhotoError] = useState<string>();
  const [generalError, setGeneralError] = useState<string>();
  /** Refus `DENY_RESTRICTION` (publication bloquée) : le brouillon reste dans le formulaire, la notice reçoit le focus (spec L1-17 §6.3). */
  const [restriction, setRestriction] = useState<{ measure: string | null } | null>(null);
  const restrictionRef = useRef<HTMLDivElement>(null);
  const [isSaving, setIsSaving] = useState(false);
  const topRef = useRef<HTMLDivElement>(null);
  // Quota d'offres actives (ECA-03) : seulement à la création, une modification n'ajoute rien
  const listingQuota = useQuota("CAP-PUB-LISTING", { enabled: !isEdit });
  const publishBlocked = !!listingQuota.quota?.atLimit;
  const quotaHintId = useId();
  /** Refus `DENY_ENTITLEMENT` reçu malgré la prévention (course, onglet périmé). */
  const [denial, setDenial] = useState<QuotaDenial | null>(null);
  const viewer = { canBuy: billingAccess(active).canBuy, isOrganization: active.type === "ORGANIZATION" };

  const form = useForm<FormValues>({
    resolver: zodResolver(schema),
    defaultValues: post
      ? {
          post_type: post.post_type,
          category: post.category,
          title: post.title,
          description: post.description,
          condition: post.condition ?? "",
          stock: String(post.stock ?? 1),
          is_quote_only: post.is_quote_only ?? false,
          price: post.is_quote_only || post.price === null ? "" : String(Number(post.price)),
          currency: post.currency ?? "USD",
          is_price_negotiable: post.is_price_negotiable ?? true,
          is_exchangeable: post.is_exchangeable ?? false,
          commune: post.commune,
        }
      : defaultValues,
    mode: "onTouched",
  });
  const { register, control, watch, trigger, setError, clearErrors, setValue, formState } = form;
  const errors = formState.errors;
  const values = watch();

  // Brouillon (création uniquement) : une coupure réseau ou un onglet fermé ne fait pas tout perdre
  useEffect(() => {
    if (isEdit) return;
    const draft = readDraft<Partial<FormValues>>(draftOwner);
    if (draft && (draft.title || draft.description)) {
      form.reset({ ...defaultValues, ...draft });
      toast.info(t("editor.draftRestored"), {
        description: t("editor.draftRestoredHint"),
        action: { label: t("editor.draftClear"), onClick: () => { clearDraft(); form.reset(defaultValues); } },
      });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- restauration quand le propriétaire du brouillon est connu (une fois)
  }, [draftOwner]);

  useEffect(() => {
    if (isEdit) return;
    const subscription = watch((draft) => {
      writeDraft(draftOwner, draft);
    });
    return () => subscription.unsubscribe();
  }, [watch, isEdit, draftOwner]);

  const goTo = (index: number) => {
    setStep(index);
    setMaxReached((max) => Math.max(max, index));
    topRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  const next = async () => {
    if (step === 0 && photos.length === 0) {
      setPhotoError(t("editor.photoRequired"));
      return;
    }
    setPhotoError(undefined);
    const valid = await trigger(steps[step].fields, { shouldFocus: true });
    if (valid) goTo(step + 1);
  };

  const save = async () => {
    const valid = await trigger();
    if (!valid || photos.length === 0) {
      const firstInvalid = Object.keys(form.formState.errors)[0];
      goTo(photos.length === 0 ? 0 : stepOfField(firstInvalid ?? ""));
      return;
    }
    if (publishBlocked) return;
    setGeneralError(undefined);
    setRestriction(null);
    setDenial(null);
    setIsSaving(true);
    const v = form.getValues();

    const data = new FormData();
    data.append("post_type", v.post_type);
    data.append("category", v.category);
    data.append("title", v.title.trim());
    data.append("description", v.description.trim());
    data.append("is_quote_only", String(v.is_quote_only));
    // Une offre « Sur devis » n'envoie aucun prix (le serveur refuse les deux à la fois)
    if (!v.is_quote_only) data.append("price", String(Number(v.price.replace(",", "."))));
    data.append("currency", v.currency);
    data.append("is_price_negotiable", String(!v.is_quote_only && v.is_price_negotiable));
    // Troc éteint : le serveur ignore le champ, on ne l'envoie pas
    if (exchangeEnabled) data.append("is_exchangeable", String(v.is_exchangeable));
    data.append("commune", v.commune);
    if (v.post_type === "PRODUIT") {
      data.append("condition", v.condition);
      data.append("stock", v.stock);
    }

    try {
      // Photo principale : envoyée si nouvelle ou si l'ordre a changé
      const main = photos[0];
      const mainChanged = !isEdit || main.key !== originalPhotos[0]?.key;
      if (mainChanged) {
        const file = main.kind === "new" ? main.file : await fileFromUrl(main.url).catch(() => null);
        if (!file) {
          setGeneralError(t("editor.mainPhotoFailed"));
          goTo(0);
          return;
        }
        data.append("main_image", file);
      }

      const saved = isEdit
        ? (await apiClient.patch<Post>(`marketplace/posts/${post!.id}/`, data)).data
        : (await apiClient.post<Post>("marketplace/posts/", data)).data;

      // Galerie : suppression des photos retirées (ou devenues principales), puis ajout des nouvelles
      const keptGalleryIds = new Set(
        photos.slice(1).flatMap((p) => (p.kind === "existing" && p.galleryId !== null ? [p.galleryId] : [])),
      );
      const removed = originalPhotos.filter((p) => p.kind === "existing" && p.galleryId !== null && !keptGalleryIds.has(p.galleryId));
      await Promise.all(
        removed.map((p) =>
          apiClient.delete(`marketplace/posts/${saved.id}/images/`, { params: { image_id: p.kind === "existing" ? p.galleryId : undefined } }),
        ),
      );

      const newGalleryFiles = photos.slice(1).flatMap((p) => (p.kind === "new" ? [p.file] : []));
      let galleryFailed = false;
      let galleryMessage: string | undefined;
      if (newGalleryFiles.length > 0) {
        const gallery = new FormData();
        newGalleryFiles.forEach((file) => gallery.append("image", file));
        await apiClient.post(`marketplace/posts/${saved.id}/images/`, gallery).catch((galleryError) => {
          galleryFailed = true;
          galleryMessage = apiErrorMessage(galleryError, "");
        });
      }

      if (!isEdit) clearDraft();
      // Marqué périmé sans relecture : la page est quittée, l'écran suivant relira le récapitulatif
      void queryClient.invalidateQueries({ queryKey: QUOTA_SUMMARY_KEY, refetchType: "none" });
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: marketplaceKeys.all }),
        queryClient.invalidateQueries({ queryKey: accountKeys.dashboard }),
      ]);

      if (galleryFailed) {
        toast.warning(t("editor.savedPartial"), { description: galleryMessage || undefined });
      }
      else toast.success(isEdit ? t("editor.updated") : t("editor.published"));
      // Première publication : la fiche propose le partage (CDC 3.8)
      navigate(`/post/${saved.id}`, { replace: true, state: isEdit ? null : { justPublished: true } });
    } catch (error) {
      // Quota atteint : ce n'est pas un refus d'accès ; le brouillon reste dans le formulaire
      const refused = quotaDenial(error);
      if (refused) {
        setDenial(refused);
        void queryClient.invalidateQueries({ queryKey: QUOTA_SUMMARY_KEY });
        return;
      }
      // Refus d'autorisation : message dédié, jamais d'écriture sous un autre profil (le brouillon reste dans le formulaire)
      const code = getApiErrorCode(error);
      if (isRestrictionDenial(error) && active.type === "ORGANIZATION") {
        setRestriction({ measure: restrictionMeasure(error) });
        void invalidateContexts(queryClient);
        requestAnimationFrame(() => restrictionRef.current?.focus());
        return;
      }
      if (code) {
        setGeneralError(
          code === "DENY_OBJECT_STATE" && active.type === "PROVIDER"
            ? t("scope.providerArchived")
            : code === "DENY_RELATION" && isEdit
              ? t("scope.notMember")
              : describeApiError(error, { inOrganization: active.type === "ORGANIZATION" }),
        );
        return;
      }
      const { fields, general } = parseApiErrors(error);
      if ("seller_context_id" in fields || "seller" in fields) {
        // Erreur de programmation (le formulaire n'envoie jamais de vendeur) : trace en développement, message neutre
        if (import.meta.env.DEV) console.error("L'API a refusé un vendeur dans le corps de l'offre (seller_not_settable).", fields);
        setGeneralError(t("errors.code.seller_not_settable"));
        return;
      }
      const entries = Object.entries(fields);
      entries.forEach(([field, message]) => {
        if (field in defaultValues) setError(field as FieldPath<FormValues>, { message });
        if (field === "main_image") setPhotoError(message);
      });
      setGeneralError(general ?? (entries.length ? t("editor.fieldsToFix") : t("editor.saveFailed")));
      if (entries.length) goTo(stepOfField(entries[0][0]));
    } finally {
      setIsSaving(false);
    }
  };

  const communeName = cities.flatMap((c) => c.communes).find((c) => c.id === values.commune)?.name;
  const previewPost: Post = {
    id: post?.id ?? "",
    seller: post?.seller ?? {
      context_type: active.type,
      context_id: active.id,
      display_name: active.name,
      photo: active.photo,
      org_type: active.orgType,
      verified_claims: [],
      verification_summary: { complete: false, label: null },
    },
    category: values.category,
    category_name: categories.find((c) => c.id === values.category)?.name,
    commune: values.commune,
    commune_name: communeName,
    post_type: values.post_type,
    title: values.title || t("editor.previewTitle"),
    description: values.description,
    is_quote_only: values.is_quote_only,
    price: values.is_quote_only ? null : values.price.replace(",", ".") || "0",
    currency: values.currency as Currency,
    condition: values.post_type === "PRODUIT" && values.condition ? values.condition : null,
    is_price_negotiable: !values.is_quote_only && values.is_price_negotiable,
    ...(exchangeEnabled ? { is_exchangeable: values.is_exchangeable } : {}),
    main_image: photos[0] ? photoSrc(photos[0]) : null,
    views_count: post?.views_count ?? 0,
    likes_count: 0,
    allowed_channels: post?.allowed_channels ?? ["MESSAGE"],
    created_at: post?.created_at ?? new Date().toISOString(),
  };

  const isLastStep = step === steps.length - 1;

  return (
    <div ref={topRef} className="mx-auto max-w-3xl scroll-mt-24">
      <div className="mb-6 flex items-center justify-between gap-4">
        <div>
          <p className="text-sm font-medium text-muted-foreground">{isEdit ? t("editor.modification") : t("editor.newPost")}</p>
          <h1 className="text-2xl font-extrabold md:text-3xl">{t(steps[step].titleKey)}</h1>
        </div>
        <Button asChild variant="ghost" size="sm">
          <Link to={isEdit ? `/post/${post!.id}` : "/dashboard"}>{t("common.cancel")}</Link>
        </Button>
      </div>

      {/* Profil sous lequel l'offre est publiée : non modifiable ici, le serveur le déduit de X-Context ou de l'offre */}
      <p className="-mt-3 mb-5 text-sm text-muted-foreground">
        {isEdit
          ? t("scope.offerOf", { name: post!.seller.display_name })
          : t("scope.publishAs", { name: active.name, type: contextTypeLabel(t, active) })}
        {!isEdit && (
          <>
            {" "}
            <Link to="/profiles" className="font-semibold text-primary underline-offset-2 hover:underline">
              {t("scope.change")}
            </Link>
          </>
        )}
      </p>

      {/* Après un refus, son encart (près du bouton) remplace celui-ci : le même texte n'est pas dit deux fois */}
      {!isEdit && !denial && <QuotaPanel state={listingQuota} hintId={quotaHintId} {...viewer} blockedOnly className="mb-5" />}

      <StepIndicator current={step} onSelect={(index) => index <= maxReached && goTo(index)} maxReached={maxReached} />

      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (isLastStep) save();
          else next();
        }}
        noValidate
        className="mt-8 space-y-6"
      >
        {step === 0 && (
          <section className="space-y-4 rounded-2xl border bg-card p-5 shadow-soft sm:p-6">
            <p className="text-sm text-muted-foreground">
              {t("editor.photosHint")}
            </p>
            <PhotoPicker
              photos={photos}
              onChange={(next) => {
                setPhotos(next);
                if (next.length) setPhotoError(undefined);
              }}
              error={photoError}
            />
          </section>
        )}

        {step === 1 && (
          <section className="space-y-6 rounded-2xl border bg-card p-5 shadow-soft sm:p-6">
            <fieldset>
              <legend className="mb-2 text-sm font-semibold">{t("editor.youOffer")}</legend>
              <div role="radiogroup" className="grid grid-cols-2 gap-3">
                {[
                  { value: "PRODUIT" as const, label: t("editor.product"), icon: Package },
                  { value: "SERVICE" as const, label: t("editor.service"), icon: Wrench },
                ].map(({ value, label, icon: Icon }) => {
                  const selected = values.post_type === value;
                  return (
                    <button
                      key={value}
                      type="button"
                      role="radio"
                      aria-checked={selected}
                      onClick={() => setValue("post_type", value, { shouldValidate: true })}
                      className={cn(
                        "flex items-center gap-3 rounded-xl border-2 p-4 text-left font-semibold transition-colors",
                        selected ? "border-primary bg-primary/5 text-primary" : "border-border hover:border-primary/40",
                      )}
                    >
                      <Icon className="h-5 w-5" aria-hidden /> {label}
                    </button>
                  );
                })}
              </div>
            </fieldset>

            <Field label={t("editor.category")} htmlFor="category" error={errors.category?.message}>
              <Controller
                control={control}
                name="category"
                render={({ field }) => (
                  <Select value={field.value} onValueChange={field.onChange}>
                    <SelectTrigger id="category" className={cn("h-12 rounded-xl bg-card", errors.category && "border-destructive")} {...errorProps("category", errors.category?.message)}>
                      <SelectValue placeholder={t("editor.categoryPlaceholder")} />
                    </SelectTrigger>
                    <SelectContent className="max-h-80 rounded-xl">
                      {categories.map((category) => {
                        const Icon = categoryIcon(category);
                        return (
                          <SelectItem key={category.id} value={category.id}>
                            <span className="flex items-center gap-2">
                              <Icon className="h-4 w-4 text-muted-foreground" aria-hidden /> {category.name}
                            </span>
                          </SelectItem>
                        );
                      })}
                    </SelectContent>
                  </Select>
                )}
              />
            </Field>

            <Field
              label={t("editor.titleLabel")}
              htmlFor="title"
              error={errors.title?.message}
              aside={<CharCount value={values.title} min={TITLE_MIN} max={TITLE_MAX} />}
            >
              <Input
                id="title"
                maxLength={TITLE_MAX}
                placeholder={values.post_type === "SERVICE" ? t("editor.titlePlaceholderService") : t("editor.titlePlaceholderProduct")}
                className="h-12 rounded-xl bg-card text-base"
                {...errorProps("title", errors.title?.message)}
                {...register("title")}
              />
            </Field>

            <Field
              label={t("editor.descriptionLabel")}
              htmlFor="description"
              error={errors.description?.message}
              aside={<CharCount value={values.description} min={DESCRIPTION_MIN} max={DESCRIPTION_MAX} />}
              hint={t("editor.descriptionHint")}
            >
              <Textarea
                id="description"
                maxLength={DESCRIPTION_MAX}
                className="min-h-[160px] rounded-xl bg-card text-base"
                {...errorProps("description", errors.description?.message)}
                {...register("description")}
              />
            </Field>

            {values.post_type === "PRODUIT" && (
              <>
                <fieldset>
                  <legend className="mb-2 text-sm font-semibold">{t("editor.conditionLabel")}</legend>
                  <div role="radiogroup" className="grid gap-2 sm:grid-cols-3">
                    {conditions.map((condition) => {
                      const selected = values.condition === condition;
                      return (
                        <button
                          key={condition}
                          type="button"
                          role="radio"
                          aria-checked={selected}
                          onClick={() => setValue("condition", condition, { shouldValidate: true })}
                          className={cn(
                            "rounded-xl border-2 p-3 text-left transition-colors",
                            selected ? "border-primary bg-primary/5" : "border-border hover:border-primary/40",
                          )}
                        >
                          <span className="block text-sm font-bold">{t(`badge.${condition}`)}</span>
                          <span className="block text-xs text-muted-foreground">{t(`editor.conditionHint.${condition}`)}</span>
                        </button>
                      );
                    })}
                  </div>
                  {errors.condition && (
                    <p role="alert" className="mt-2 text-sm font-medium text-destructive">
                      {errors.condition.message}
                    </p>
                  )}
                </fieldset>

                <Field label={t("editor.stock")} htmlFor="stock" error={errors.stock?.message}>
                  <Input
                    id="stock"
                    type="number"
                    inputMode="numeric"
                    min={1}
                    className="h-12 w-32 rounded-xl bg-card text-base"
                    {...errorProps("stock", errors.stock?.message)}
                    {...register("stock")}
                  />
                </Field>
              </>
            )}
          </section>
        )}

        {step === 2 && (
          <section className="space-y-6 rounded-2xl border bg-card p-5 shadow-soft sm:p-6">
            <div className="flex items-center justify-between gap-4 rounded-xl border p-4">
              <Label htmlFor="is_quote_only" className="cursor-pointer">
                <span className="block text-sm font-semibold">{t("editor.quoteOnly")}</span>
                <span className="block text-xs font-normal text-muted-foreground">{t("editor.quoteOnlyHint")}</span>
              </Label>
              <Controller
                control={control}
                name="is_quote_only"
                render={({ field }) => (
                  <Switch
                    id="is_quote_only"
                    checked={field.value}
                    onCheckedChange={(checked) => {
                      field.onChange(checked);
                      clearErrors("price");
                    }}
                  />
                )}
              />
            </div>
            {/* Refus du serveur sur le prix alors que le champ est masqué : il reste lisible */}
            {values.is_quote_only && errors.price && (
              <p role="alert" className="text-sm font-medium text-destructive">
                {errors.price.message}
              </p>
            )}

            {!values.is_quote_only && (
              <Field label={t("editor.price")} htmlFor="price" error={errors.price?.message}>
                <div className="flex gap-2">
                  <Input
                    id="price"
                    inputMode="decimal"
                    placeholder="0"
                    className="h-12 flex-1 rounded-xl bg-card font-display text-lg font-bold"
                    {...errorProps("price", errors.price?.message)}
                    {...register("price")}
                  />
                  <div role="radiogroup" aria-label={t("editor.currency")} className="flex rounded-xl bg-muted p-1">
                    {(["USD", "CDF"] as const).map((currency) => (
                      <button
                        key={currency}
                        type="button"
                        role="radio"
                        aria-checked={values.currency === currency}
                        onClick={() => {
                          setValue("currency", currency);
                          clearErrors("price");
                        }}
                        className={cn(
                          "rounded-lg px-4 text-sm font-bold transition-colors",
                          values.currency === currency ? "bg-card text-foreground shadow-soft" : "text-muted-foreground",
                        )}
                      >
                        {currency === "USD" ? t("editor.currencyUsd") : t("editor.currencyCdf")}
                      </button>
                    ))}
                  </div>
                </div>
              </Field>
            )}

            <div className="divide-y rounded-xl border empty:hidden">
              {[
                ...(values.is_quote_only
                  ? []
                  : [{ name: "is_price_negotiable" as const, label: t("editor.negotiable"), hint: t("editor.negotiableHint") }]),
                ...(exchangeEnabled
                  ? [{ name: "is_exchangeable" as const, label: t("exchange.editorLabel"), hint: t("exchange.editorHint") }]
                  : []),
              ].map(({ name, label, hint }) => (
                <div key={name} className="flex items-center justify-between gap-4 p-4">
                  <Label htmlFor={name} className="cursor-pointer">
                    <span className="block text-sm font-semibold">{label}</span>
                    <span className="block text-xs font-normal text-muted-foreground">{hint}</span>
                  </Label>
                  <Controller
                    control={control}
                    name={name}
                    render={({ field }) => <Switch id={name} checked={field.value} onCheckedChange={field.onChange} />}
                  />
                </div>
              ))}
            </div>

            <Field label={t("editor.commune")} htmlFor="commune" error={errors.commune?.message} hint={t("editor.communeHint")}>
              <Controller
                control={control}
                name="commune"
                render={({ field }) => (
                  <CommuneSelect
                    id="commune"
                    value={field.value}
                    onChange={field.onChange}
                    allowAll={false}
                    placeholder={t("editor.communePlaceholder")}
                    invalid={!!errors.commune}
                    className="h-12 rounded-xl bg-card"
                  />
                )}
              />
            </Field>
          </section>
        )}

        {/* Position approximative : seulement pour une offre existante (le serveur la rattache à l'offre publiée) */}
        {step === 2 && post && <GeoPointBlock kind="offer" id={post.id} />}

        {step === 3 && (
          <section className="grid gap-6 md:grid-cols-[260px_1fr]">
            <div>
              <p className="mb-2 text-sm font-semibold">{t("editor.inResults")}</p>
              <PostCard post={previewPost} hideSeller={false} className="pointer-events-none" />
            </div>
            <div className="space-y-4 rounded-2xl border bg-card p-5 shadow-soft">
              <h2 className="font-bold">{t("editor.summary")}</h2>
              <dl className="grid grid-cols-2 gap-3 text-sm">
                {[
                  [t("editor.summaryPhotos"), `${photos.length}/${MAX_PHOTOS}`],
                  [t("editor.category"), previewPost.category_name ?? "—"],
                  [t("editor.summaryType"), values.post_type === "SERVICE" ? t("postDetail.details.service") : t("postDetail.details.product")],
                  [t("editor.commune"), communeName ?? "—"],
                  [t("editor.negotiable"), !values.is_quote_only && values.is_price_negotiable ? t("editor.yes") : t("editor.no")],
                  ...(exchangeEnabled ? [[t("exchange.summaryLabel"), values.is_exchangeable ? t("exchange.accepted") : t("exchange.no")]] : []),
                ].map(([label, value]) => (
                  <div key={label} className="rounded-xl bg-muted/60 p-3">
                    <dt className="text-xs text-muted-foreground">{label}</dt>
                    <dd className="mt-0.5 font-semibold">{value}</dd>
                  </div>
                ))}
              </dl>
              <p className="line-clamp-4 whitespace-pre-line text-sm text-muted-foreground">{values.description}</p>
              <p className="text-xs text-muted-foreground">
                {t("editor.prohibited")}
              </p>
            </div>
          </section>
        )}

        {restriction && (
          <RestrictionNotice ref={restrictionRef} measure={restriction.measure} organizationId={active.id} canViewDetail={active.capabilities.includes("org.view_restrictions")} />
        )}
        {denial && (
          <QuotaMessage id={quotaHintId} role="alert">
            <p>{quotaDenialText(denial)}</p>
            <QuotaUpgrade upgradeAvailable={denial.upgradeAvailable} limitedScope={listingQuota.quota?.limitedScope} {...viewer} />
          </QuotaMessage>
        )}
        <FormAlert message={generalError} />

        {/* Navigation entre étapes : barre collante sur mobile */}
        <div className="fixed inset-x-0 bottom-0 z-40 flex gap-3 border-t bg-background/95 px-4 py-3 pb-safe backdrop-blur-lg md:static md:border-0 md:bg-transparent md:p-0">
          {step > 0 && (
            <Button type="button" variant="outline" size="lg" onClick={() => goTo(step - 1)} disabled={isSaving}>
              <ArrowLeft aria-hidden /> <span className="hidden sm:inline">{t("editor.previous")}</span>
            </Button>
          )}
          <Button
            type="submit"
            size="lg"
            className="flex-1 shadow-glow md:ml-auto md:flex-none md:px-8"
            disabled={isSaving || (isLastStep && publishBlocked)}
            aria-describedby={isLastStep && publishBlocked ? quotaHintId : undefined}
          >
            {isSaving ? (
              <>
                <Loader2 className="animate-spin" aria-hidden /> {t("editor.sending")}
              </>
            ) : isLastStep ? (
              <>
                <Rocket aria-hidden /> {isEdit ? t("editor.saveChanges") : t("editor.publish")}
              </>
            ) : (
              <>
                {t("editor.continue")} <ArrowRight aria-hidden />
              </>
            )}
          </Button>
        </div>
      </form>
    </div>
  );
}

/** Publication (/create-post) et modification (/edit-post/:id) d'une annonce, en 4 étapes (CDC 3.2). */
const PostEditor = () => {
  const { id } = useParams();
  const { user } = useAuth();
  const { active, contexts, isLoading: contextsLoading } = useActiveContext();
  const { t } = useTranslation();
  const { data: post, isLoading, isError, refetch } = usePost(id);

  let content: React.ReactNode;
  if (!id && active.confirmed && !active.capabilities.includes("offer.publish")) {
    // Analyste : le masquage évite un formulaire voué au refus (le serveur répondrait DENY_PERMISSION)
    content = <AccessDenied description={t("errors.deny.PERMISSION.org")} />;
  } else if (!id) content = <PostEditorForm />;
  else if (isLoading || contextsLoading) content = <div className="flex justify-center py-24"><Loader2 className="h-8 w-8 animate-spin text-primary" aria-label={t("states.loading")} /></div>;
  else if (isError || !post) content = <ErrorState onRetry={() => refetch()} />;
  else if (user && !offerAccess(post, contexts).canEdit) {
    // Les profils du compte disent s'il peut modifier cette offre ; le serveur reste le juge (DENY_*)
    content = <Navigate to={`/post/${post.id}`} replace />;
  }
  else content = <PostEditorForm key={post.id} post={post} />;

  return (
    <RequireAuth>
      <AppShell withFooter={false}>{content}</AppShell>
    </RequireAuth>
  );
};

export default PostEditor;
