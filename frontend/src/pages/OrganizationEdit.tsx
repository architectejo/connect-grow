import { GeoPointBlock } from "@/components/geo/GeoPointBlock";
import { useEffect, useId, useMemo, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Controller, useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { useTranslation } from "react-i18next";
import { Loader2, Lock, Save } from "lucide-react";
import { toast } from "sonner";
import type { OrganizationInternal } from "@/api/types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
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
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { AccessDenied, PageHeader } from "@/components/common";
import { CategoryPicker } from "@/components/common/CategoryPicker";
import { CommuneSelect } from "@/components/common/CommuneSelect";
import { ImageField } from "@/components/common/ImageField";
import { errorProps, Field, fieldInputClass, FormAlert } from "@/components/auth/FormFields";
import { OrganizationPage } from "@/components/organizations/OrganizationPage";
import { useCities } from "@/hooks/use-marketplace";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { organizationKeys, useOrganizationLimits, useUpdateOrganization } from "@/hooks/use-organizations";
import { describeApiError, getApiErrorCode, isRestrictionDenial, restrictionMeasure } from "@/lib/api-errors";
import { RestrictionNotice } from "@/components/common/RestrictionNotice";
import { invalidateContexts } from "@/hooks/use-contexts";
import { useQueryClient } from "@tanstack/react-query";
import { isNameLocked } from "@/lib/name-change";
import {
  buildOrganizationBody,
  diffOrganizationInput,
  FALLBACK_LIMITS,
  lockedFields,
  NIF_MAX_LENGTH,
  organizationSchema,
  toOrganizationInput,
  type OrganizationFormValues,
} from "@/lib/organization-form";
import { parseApiErrors } from "@/lib/validation-core";

const valuesOf = (org: OrganizationInternal): OrganizationFormValues => ({
  org_type: org.org_type,
  name: org.name,
  description: org.description,
  commune_id: org.commune_id ?? "",
  nif: org.nif ?? "",
  ...(typeof org.legal_name === "string" ? { legal_name: org.legal_name } : {}),
  category_ids: org.category_ids,
});

function EditForm({ org }: { org: OrganizationInternal }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const online = useOnlineStatus();
  const { data: cities = [] } = useCities();
  const { data: limitsData } = useOrganizationLimits();
  const limits = limitsData ?? FALLBACK_LIMITS;
  const update = useUpdateOrganization(org.id);
  const locks = lockedFields(org);
  /** `name_locked` du serveur fait foi ; verrou posé entre-temps (409) : relu, et le lien de demande reste affiché. */
  const [lockRace, setLockRace] = useState(false);
  const nameLocked = isNameLocked(org) || lockRace;
  const canRequestNameChange = org.capabilities.includes("org.request_name_change");
  const openRequestId = org.name_change?.open_request_id ?? null;
  const showLegalName = typeof org.legal_name === "string";
  const [logo, setLogo] = useState<{ file: File; preview: string } | null>(null);
  const [removeLogo, setRemoveLogo] = useState(false);
  const [formError, setFormError] = useState<string>();
  /** Refus `DENY_RESTRICTION` (modification du profil bloquée) : les champs saisis sont conservés (spec L1-17 §6.3). */
  const [restriction, setRestriction] = useState<{ measure: string | null } | null>(null);
  const restrictionRef = useRef<HTMLDivElement>(null);
  const queryClient = useQueryClient();
  const [leaveOpen, setLeaveOpen] = useState(false);
  const categoriesLabelId = useId();

  const schema = useMemo(() => organizationSchema(limits, t, { requireType: false }), [limits, t]);
  const form = useForm<OrganizationFormValues>({ resolver: zodResolver(schema), defaultValues: valuesOf(org) });
  const { errors, isDirty } = form.formState;
  const description = form.watch("description");
  const dirty = isDirty || !!logo || removeLogo;

  // Modifications non enregistrées : l'avertissement du navigateur couvre la fermeture de l'onglet et le rechargement
  useEffect(() => {
    if (!dirty) return;
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault();
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  const lockedText = t("orgEdit.nameLocked");

  const onSubmit = form.handleSubmit(async (values) => {
    setFormError(undefined);
    setRestriction(null);
    if (!online || update.isPending) return;
    const changes = diffOrganizationInput(org, toOrganizationInput(values, cities));
    // Un champ verrouillé n'est jamais envoyé : le serveur resterait de toute façon la référence (409)
    if (nameLocked) {
      delete changes.name;
      delete changes.legal_name;
    }
    if (locks.nif) delete changes.nif;
    if (Object.keys(changes).length === 0 && !logo && !removeLogo) return;
    try {
      const saved = await update.mutateAsync(buildOrganizationBody(changes, { logo: logo?.file, removeLogo }));
      form.reset(valuesOf(saved));
      setLogo(null);
      setRemoveLogo(false);
      toast.success(t("orgEdit.saved"));
    } catch (error) {
      if (isRestrictionDenial(error)) {
        setRestriction({ measure: restrictionMeasure(error) });
        void invalidateContexts(queryClient);
        requestAnimationFrame(() => restrictionRef.current?.focus());
        return;
      }
      const code = getApiErrorCode(error);
      if (code === "name_locked_by_verification") {
        // Le serveur fait foi : les noms sont remis à leur valeur d'origine, le verrou est relu
        const legalOnly = changes.name === undefined && changes.legal_name !== undefined;
        form.setValue("name", org.name, { shouldDirty: false });
        if (showLegalName) form.setValue("legal_name", org.legal_name ?? "", { shouldDirty: false });
        form.setError(legalOnly ? "legal_name" : "name", { message: t("errors.code.name_locked_by_verification") }, { shouldFocus: true });
        setLockRace(true);
        void queryClient.invalidateQueries({ queryKey: organizationKeys.internal(org.id) });
        return;
      }
      if (code === "nif_locked_by_verification") {
        form.setValue("nif", org.nif ?? "", { shouldDirty: false });
        form.setError("nif", { message: t("errors.code.nif_locked_by_verification") }, { shouldFocus: true });
        return;
      }
      if (code) {
        setFormError(describeApiError(error, { inOrganization: true }));
        return;
      }
      const { fields, general } = parseApiErrors(error);
      let first = true;
      const mapped: [keyof OrganizationFormValues, string | undefined][] = [
        ["name", fields.name],
        ["legal_name", fields.legal_name],
        ["description", fields.description],
        ["nif", fields.nif],
        ["category_ids", fields.category_ids],
        ["commune_id", fields.commune_id ?? fields.city_id],
      ];
      for (const [field, message] of mapped) {
        if (!message) continue;
        form.setError(field, { message }, { shouldFocus: first });
        first = false;
      }
      setFormError(general ?? fields.logo ?? fields.org_type ?? (first ? describeApiError(error, { inOrganization: true }) : undefined));
    }
  });

  const back = () => (dirty ? setLeaveOpen(true) : navigate(`/organizations/${org.id}`));

  return (
    <>
      <PageHeader title={t("orgEdit.title")} description={t("orgEdit.description")} />
      <form onSubmit={onSubmit} noValidate className="max-w-2xl space-y-6">
        <div>
          <p className="mb-1.5 text-sm font-semibold">{t("orgEdit.typeLabel")}</p>
          <Badge variant="secondary">{t(`orgType.${org.org_type}`)}</Badge>
          <p className="mt-1.5 text-xs text-muted-foreground">{t("orgEdit.typeFixed")}</p>
        </div>

        <Field label={t("orgEdit.displayNameLabel")} htmlFor="org-name" error={errors.name?.message} hint={nameLocked ? lockedText : t("orgNew.nameHint")}>
          <Input
            id="org-name"
            readOnly={nameLocked}
            autoComplete="organization"
            className={fieldInputClass}
            {...errorProps("org-name", errors.name?.message)}
            {...form.register("name")}
          />
        </Field>

        {showLegalName && (
          <Field label={t("orgEdit.legalNameLabel")} htmlFor="org-legal-name" error={errors.legal_name?.message} hint={nameLocked ? lockedText : t("orgEdit.legalNameHint")}>
            <Input
              id="org-legal-name"
              readOnly={nameLocked}
              autoComplete="off"
              className={fieldInputClass}
              {...errorProps("org-legal-name", errors.legal_name?.message)}
              {...form.register("legal_name")}
            />
          </Field>
        )}

        {nameLocked && canRequestNameChange && (
          <div className="-mt-3 text-sm">
            {openRequestId ? (
              <p className="flex flex-wrap items-center gap-x-3">
                <span>{t("orgEdit.nameChangeOpen")}</span>
                <Button asChild variant="link" className="h-auto p-0">
                  <Link to={`/organizations/${org.id}/name-change`}>{t("orgEdit.followNameChange")}</Link>
                </Button>
              </p>
            ) : (
              <Button asChild variant="link" className="h-auto p-0">
                <Link to={`/organizations/${org.id}/name-change`}>{t("orgEdit.requestNameChange")}</Link>
              </Button>
            )}
          </div>
        )}

        <Field
          label={t("orgNew.descriptionLabel")}
          htmlFor="org-description"
          error={errors.description?.message}
          aside={
            <span className="text-xs tabular-nums text-muted-foreground">
              {description.length}/{limits.description_max_length}
            </span>
          }
        >
          <Textarea id="org-description" className="min-h-[110px] rounded-xl bg-card" {...errorProps("org-description", errors.description?.message)} {...form.register("description")} />
        </Field>

        <div className="space-y-2">
          <p id={categoriesLabelId} className="text-sm font-semibold">
            {t("orgNew.categories")}
          </p>
          <Controller
            control={form.control}
            name="category_ids"
            render={({ field }) => <CategoryPicker value={field.value} onChange={field.onChange} max={limits.max_categories_per_context} labelledBy={categoriesLabelId} />}
          />
          {errors.category_ids?.message && (
            <p role="alert" className="text-sm font-medium text-destructive">
              {errors.category_ids.message}
            </p>
          )}
        </div>

        <Field label={t("orgNew.commune")} htmlFor="org-commune" error={errors.commune_id?.message} hint={t("orgNew.communeHint")}>
          <Controller
            control={form.control}
            name="commune_id"
            render={({ field }) => (
              <CommuneSelect id="org-commune" value={field.value} onChange={field.onChange} allowAll={false} placeholder={t("orgNew.communePlaceholder")} className="h-12 rounded-xl bg-card" />
            )}
          />
        </Field>

        <Field label={t("orgNew.nif")} htmlFor="org-nif" error={errors.nif?.message} hint={locks.nif ? t("orgEdit.nifLocked") : t("orgNew.nifHint")}>
          <Input
            id="org-nif"
            readOnly={locks.nif}
            maxLength={NIF_MAX_LENGTH + 10}
            autoComplete="off"
            className={fieldInputClass}
            {...errorProps("org-nif", errors.nif?.message)}
            {...form.register("nif")}
          />
        </Field>

        <ImageField
          label={t("imageField.changeLogo")}
          src={removeLogo ? null : (logo?.preview ?? org.logo)}
          name={org.name}
          shape="square"
          onSelect={(file, preview) => {
            setLogo({ file, preview });
            setRemoveLogo(false);
          }}
          extra={
            (org.logo || logo) && !removeLogo ? (
              <Button
                type="button"
                variant="ghost"
                onClick={() => {
                  setLogo(null);
                  // Retirer un logo qui n'existe pas encore sur le serveur ne demande aucun envoi
                  setRemoveLogo(!!org.logo);
                }}
              >
                {t("orgEdit.removeLogo")}
              </Button>
            ) : null
          }
        />

        {restriction && (
          <RestrictionNotice ref={restrictionRef} measure={restriction.measure} organizationId={org.id} canViewDetail={org.capabilities.includes("org.view_restrictions")} />
        )}
        <FormAlert message={formError} />
        {!online && <p className="text-sm text-muted-foreground">{t("common.offlineAction")}</p>}

        <div className="flex flex-col-reverse gap-3 sm:flex-row sm:items-center">
          <Button type="button" variant="ghost" onClick={back}>
            {t("common.back")}
          </Button>
          <Button type="submit" size="lg" className="w-full sm:w-auto" disabled={update.isPending || !online || !dirty}>
            {update.isPending ? <Loader2 className="animate-spin" aria-hidden /> : <Save aria-hidden />}
            {t("orgEdit.save")}
          </Button>
        </div>
      </form>

      {org.capabilities.includes("org.edit_profile") && (
        <div className="mt-6 max-w-2xl">
          <GeoPointBlock kind="organization" id={org.id} />
        </div>
      )}

      <AlertDialog open={leaveOpen} onOpenChange={setLeaveOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t("orgEdit.unsavedTitle")}</AlertDialogTitle>
            <AlertDialogDescription>{t("orgEdit.unsavedBody")}</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{t("orgEdit.unsavedStay")}</AlertDialogCancel>
            <AlertDialogAction onClick={() => navigate(`/organizations/${org.id}`)}>{t("orgEdit.unsavedLeave")}</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}

const OrganizationEdit = () => {
  const { t } = useTranslation();
  return (
    <OrganizationPage section="profile">
      {(org) =>
        org.capabilities.includes("org.edit_profile") ? (
          <EditForm key={org.id} org={org} />
        ) : (
          <AccessDenied
            title={t("orgEdit.title")}
            description={t("orgEdit.readOnly")}
            action={
              <Button asChild variant="outline">
                <Link to={`/organizations/${org.id}`}>
                  <Lock aria-hidden /> {t("common.back")}
                </Link>
              </Button>
            }
          />
        )
      }
    </OrganizationPage>
  );
};

export default OrganizationEdit;
