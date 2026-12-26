import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Loader2, Plus } from "lucide-react";
import type { Currency, ManagedEvent, ManagedTicketType, TicketTypeBody } from "@/api/types";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { useCreateTicketType, useUpdateTicketType } from "@/hooks/use-events";
import { useOnlineStatus } from "@/hooks/use-online-status";
import { describeEventError, TICKET_TYPE_NAME_MAX, ticketTypePayload, validateTicketTypeDraft, type TicketTypeDraft } from "@/lib/events";
import { formatPrice } from "@/lib/format";

const CURRENCIES: Currency[] = ["USD", "CDF"];

const EMPTY: TicketTypeDraft = { name: "", description: "", price: "", currency: "USD", quota: "", maxPerOrder: "" };

const toDraft = (type: ManagedTicketType): TicketTypeDraft => ({
  name: type.name,
  description: type.description,
  price: type.price,
  currency: type.currency,
  quota: String(type.quota),
  maxPerOrder: String(type.max_per_order),
});

interface TypeFormProps {
  initial: TicketTypeDraft;
  /** Prix et devise figés dès la première commande (le serveur le garantit aussi). */
  priceLocked?: boolean;
  isPending: boolean;
  error: unknown;
  idPrefix: string;
  /** Ce que devient le plafond par commande si le champ reste vide. */
  maxHint: string;
  submitLabel: string;
  onSubmit: (draft: TicketTypeDraft) => void;
  onCancel?: () => void;
}

function TicketTypeForm({ initial, priceLocked, isPending, error, idPrefix, maxHint, submitLabel, onSubmit, onCancel }: TypeFormProps) {
  const { t } = useTranslation();
  const online = useOnlineStatus();
  const [draft, setDraft] = useState(initial);
  const [submitted, setSubmitted] = useState(false);
  const errors = submitted ? validateTicketTypeDraft(draft) : {};
  const set = <K extends keyof TicketTypeDraft>(key: K, value: TicketTypeDraft[K]) => setDraft((d) => ({ ...d, [key]: value }));

  const submit = (e: FormEvent) => {
    e.preventDefault();
    setSubmitted(true);
    if (Object.keys(validateTicketTypeDraft(draft)).length > 0 || isPending || !online) return;
    onSubmit(draft);
  };

  const err = (key: keyof typeof errors) =>
    errors[key] && (
      <p id={`${idPrefix}-${key}-error`} className="text-sm font-medium text-destructive">
        {t(`events.types.errors.${errors[key]}`)}
      </p>
    );
  const aria = (key: keyof typeof errors) => ({ "aria-invalid": errors[key] ? true : undefined, "aria-describedby": errors[key] ? `${idPrefix}-${key}-error` : undefined });

  return (
    <form onSubmit={submit} noValidate className="space-y-4 rounded-xl border bg-muted/30 p-4">
      <div className="grid gap-4 sm:grid-cols-2">
        <div className="space-y-1.5">
          <Label htmlFor={`${idPrefix}-name`}>{t("events.types.name")}</Label>
          <Input id={`${idPrefix}-name`} value={draft.name} maxLength={TICKET_TYPE_NAME_MAX} disabled={isPending} {...aria("name")} onChange={(e) => set("name", e.target.value)} className="h-11" />
          {err("name")}
        </div>
        <div className="space-y-1.5">
          <Label htmlFor={`${idPrefix}-description`}>{t("events.types.description")}</Label>
          <Input id={`${idPrefix}-description`} value={draft.description} maxLength={200} disabled={isPending} onChange={(e) => set("description", e.target.value)} className="h-11" />
        </div>
      </div>
      <div className="grid gap-4 sm:grid-cols-4">
        <div className="space-y-1.5">
          <Label htmlFor={`${idPrefix}-price`}>{t("events.types.price")}</Label>
          <Input id={`${idPrefix}-price`} inputMode="decimal" value={draft.price} disabled={isPending || priceLocked} {...aria("price")} onChange={(e) => set("price", e.target.value)} className="h-11" />
          {err("price")}
        </div>
        <div className="space-y-1.5">
          <Label htmlFor={`${idPrefix}-currency`}>{t("events.types.currency")}</Label>
          <select
            id={`${idPrefix}-currency`}
            value={draft.currency}
            disabled={isPending || priceLocked}
            onChange={(e) => set("currency", e.target.value as Currency)}
            className="h-11 w-full rounded-xl border bg-card px-3 text-base outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60"
          >
            {CURRENCIES.map((code) => (
              <option key={code} value={code}>
                {code}
              </option>
            ))}
          </select>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor={`${idPrefix}-quota`}>{t("events.types.quota")}</Label>
          <Input id={`${idPrefix}-quota`} inputMode="numeric" value={draft.quota} disabled={isPending} {...aria("quota")} onChange={(e) => set("quota", e.target.value)} className="h-11" />
          {err("quota")}
        </div>
        <div className="space-y-1.5">
          <Label htmlFor={`${idPrefix}-max`}>{t("events.types.maxPerOrder")}</Label>
          <Input id={`${idPrefix}-max`} inputMode="numeric" value={draft.maxPerOrder} disabled={isPending} {...aria("maxPerOrder")} aria-describedby={[errors.maxPerOrder && `${idPrefix}-maxPerOrder-error`, `${idPrefix}-max-help`].filter(Boolean).join(" ")} onChange={(e) => set("maxPerOrder", e.target.value)} className="h-11" />
          {err("maxPerOrder")}
        </div>
      </div>
      <p id={`${idPrefix}-max-help`} className="text-xs text-muted-foreground">{maxHint}</p>
      <p className="text-xs text-muted-foreground">{priceLocked ? t("events.types.priceLocked") : t("events.types.freeHint")}</p>
      {!!error && (
        <Alert variant="destructive" role="alert">
          <AlertDescription>{describeEventError(error)}</AlertDescription>
        </Alert>
      )}
      <div className="flex flex-wrap gap-2">
        <Button type="submit" disabled={isPending || !online}>
          {isPending && <Loader2 className="animate-spin" aria-hidden />}
          {submitLabel}
        </Button>
        {onCancel && (
          <Button type="button" variant="ghost" onClick={onCancel} disabled={isPending}>
            {t("events.types.cancel")}
          </Button>
        )}
      </div>
    </form>
  );
}

function TypeRow({ event, type, canEdit }: { event: ManagedEvent; type: ManagedTicketType; canEdit: boolean }) {
  const { t } = useTranslation();
  const update = useUpdateTicketType(event.id);
  const [editing, setEditing] = useState(false);
  const remaining = Math.max(0, type.quota - type.sold - type.held);

  return (
    <li className="space-y-3 rounded-xl border bg-card p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="flex flex-wrap items-center gap-2 font-semibold">
            {type.name}
            {!type.is_active && <Badge variant="secondary">{t("events.types.inactive")}</Badge>}
          </p>
          <p className="text-sm font-medium tabular-nums">{type.is_free ? t("events.free") : formatPrice(type.price, type.currency)}</p>
          <p className="text-xs text-muted-foreground">{t("events.types.counts", { sold: type.sold, held: type.held, remaining, quota: type.quota })}</p>
          <p className="text-xs text-muted-foreground">{t("events.types.perOrder", { count: type.max_per_order })}</p>
        </div>
        {canEdit && (
          <div className="flex items-center gap-3">
            <div className="flex items-center gap-2">
              <Switch
                id={`active-${type.id}`}
                checked={type.is_active}
                disabled={update.isPending}
                onCheckedChange={(value) => update.mutate({ typeId: type.id, body: { is_active: value } })}
              />
              <Label htmlFor={`active-${type.id}`} className="text-sm">
                {t("events.types.onSale")}
              </Label>
            </div>
            <Button type="button" variant="outline" size="sm" onClick={() => setEditing((v) => !v)} aria-expanded={editing}>
              {t("events.types.edit")}
            </Button>
          </div>
        )}
      </div>
      {update.isError && !editing && (
        <Alert variant="destructive" role="alert">
          <AlertDescription>{describeEventError(update.error)}</AlertDescription>
        </Alert>
      )}
      {editing && (
        <TicketTypeForm
          initial={toDraft(type)}
          priceLocked={type.sold > 0 || type.held > 0}
          isPending={update.isPending}
          error={update.error}
          idPrefix={`type-${type.id}`}
          maxHint={t("events.types.maxKept")}
          submitLabel={t("events.types.save")}
          onSubmit={(draft) => update.mutate({ typeId: type.id, body: ticketTypePayload(draft, type.sold > 0 || type.held > 0) }, { onSuccess: () => setEditing(false) })}
          onCancel={() => setEditing(false)}
        />
      )}
    </li>
  );
}

/** Types de billets d'un événement : quotas, ventes, mise en vente. Aucune commission n'est affichée ni prélevée (règle 6). */
export function TicketTypesPanel({ event, canEdit }: { event: ManagedEvent; canEdit: boolean }) {
  const { t } = useTranslation();
  const create = useCreateTicketType(event.id);
  const [adding, setAdding] = useState(false);

  return (
    <section aria-labelledby="types-title" className="space-y-4 rounded-2xl border bg-card p-5 shadow-soft">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id="types-title" className="font-display text-lg font-bold">
          {t("events.types.title")}
        </h2>
        {canEdit && !adding && event.status !== "CANCELLED" && (
          <Button type="button" size="sm" variant="outline" onClick={() => setAdding(true)}>
            <Plus aria-hidden /> {t("events.types.add")}
          </Button>
        )}
      </div>
      <p className="text-sm text-muted-foreground">{t("events.types.intro")}</p>

      {event.ticket_types.length === 0 ? (
        <p className="rounded-xl bg-muted/50 p-4 text-sm">{t("events.types.none")}</p>
      ) : (
        <ul className="space-y-3">
          {event.ticket_types.map((type) => (
            <TypeRow key={type.id} event={event} type={type} canEdit={canEdit && event.status !== "CANCELLED"} />
          ))}
        </ul>
      )}

      {adding && (
        <TicketTypeForm
          initial={EMPTY}
          isPending={create.isPending}
          error={create.error}
          idPrefix="new-type"
          maxHint={event.default_max_per_order ? t("events.types.maxDefault", { count: event.default_max_per_order }) : t("events.types.maxDefaultUnknown")}
          submitLabel={t("events.types.create")}
          onSubmit={(draft) => create.mutate(ticketTypePayload(draft) as TicketTypeBody, { onSuccess: () => setAdding(false) })}
          onCancel={() => setAdding(false)}
        />
      )}
    </section>
  );
}
