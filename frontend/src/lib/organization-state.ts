import type { LifecycleStatus, OrganizationInternal, RestrictionMeasure, RestrictionSummary, TargetedMeasure, UnavailableOrganization } from "@/api/types";

/**
 * Ordre d'affichage des mesures (spec L1-17 §2.3) : du plus large au plus étroit. Le serveur renvoie l'ordre alphabétique,
 * le front retrie. Une mesure absente de cette liste (serveur plus récent) est ignorée à l'affichage.
 */
export const MEASURE_ORDER: readonly RestrictionMeasure[] = [
  "FULL_SUSPENSION",
  "PUBLIC_VISIBILITY_HIDDEN",
  "PUBLICATION_BLOCK",
  "CONTACT_BLOCK",
  "MESSAGING_BLOCK",
  "REVIEW_REPLY_BLOCK",
  "TEAM_CHANGES_BLOCK",
  "PROFILE_EDIT_BLOCK",
];

const LIFECYCLES: readonly LifecycleStatus[] = ["ACTIVE", "DORMANT", "CLOSING", "ARCHIVED"];

export const isKnownMeasure = (value: unknown): value is RestrictionMeasure => typeof value === "string" && (MEASURE_ORDER as readonly string[]).includes(value);

/** Trois axes indépendants d'une organisation (spec L1-17 §2.2, règle 8) : cycle de vie, suspension, mesures ciblées. */
export interface OrganizationStates {
  lifecycle: LifecycleStatus;
  suspended: boolean;
  /** Mesures ciblées (sans `FULL_SUSPENSION`), dans l'ordre de `MEASURE_ORDER`, sans doublon. */
  targetedMeasures: TargetedMeasure[];
  canViewRestrictions: boolean;
}

interface StateSource {
  lifecycle_status?: LifecycleStatus;
  lifecycle?: { status?: LifecycleStatus } | null;
  restrictions?: Partial<RestrictionSummary> | null;
  capabilities?: string[];
}

/**
 * Dérive les états d'un élément de `contexts/` (`results` ou `unavailable`) ou d'un `OrganizationInternal`.
 * Champ absent (serveur antérieur) : `ACTIVE`, non suspendue, sans mesure. Le champ `status` déprécié n'est jamais lu.
 */
export function organizationStates(source: StateSource | OrganizationInternal | UnavailableOrganization): OrganizationStates {
  const s = source as StateSource;
  const raw = s.lifecycle_status ?? s.lifecycle?.status;
  const lifecycle = raw && LIFECYCLES.includes(raw) ? raw : "ACTIVE";
  const measures = Array.isArray(s.restrictions?.measures) ? s.restrictions.measures : [];
  const suspended = s.restrictions?.suspended === true;
  const targetedMeasures = MEASURE_ORDER.filter((measure): measure is TargetedMeasure => measure !== "FULL_SUSPENSION" && measures.includes(measure));
  if (import.meta.env?.DEV && measures.some((measure) => !isKnownMeasure(measure))) console.warn("Mesure de restriction inconnue ignorée à l'affichage");
  return { lifecycle, suspended, targetedMeasures, canViewRestrictions: (s.capabilities ?? []).includes("org.view_restrictions") };
}

/** Toutes les mesures connues d'un résumé (suspension comprise), dans l'ordre de `MEASURE_ORDER` : vue réduite d'un rôle sans détail (spec §3.5). */
export function orderedMeasures(restrictions: Partial<RestrictionSummary> | null | undefined): RestrictionMeasure[] {
  const measures = Array.isArray(restrictions?.measures) ? restrictions.measures : [];
  return MEASURE_ORDER.filter((measure) => measures.includes(measure));
}

/** Badge d'état affichable (clé de `org.status.*`) ; un badge par axe actif. */
export type OrganizationBadgeKind = "ARCHIVED" | "CLOSING" | "DORMANT" | "SUSPENDED" | "RESTRICTED";

/**
 * Badges d'une organisation, dans l'ordre cycle de vie puis suspension puis restriction ciblée (spec §4.1, §4.7).
 * `includeRestricted` : faux dans la vue indisponible, où une restriction ciblée n'a pas de bloc (spec §4.1).
 */
export function organizationBadgeKinds(states: OrganizationStates, { includeRestricted = true }: { includeRestricted?: boolean } = {}): OrganizationBadgeKind[] {
  const kinds: OrganizationBadgeKind[] = [];
  if (states.lifecycle === "ARCHIVED" || states.lifecycle === "CLOSING" || states.lifecycle === "DORMANT") kinds.push(states.lifecycle);
  if (states.suspended) kinds.push("SUSPENDED");
  if (includeRestricted && states.targetedMeasures.length > 0) kinds.push("RESTRICTED");
  return kinds;
}

/** Capacité retirée par une restriction ciblée (QD-1) : sert à expliquer l'absence d'un bouton. */
export const isCapabilityRestricted = (source: { restricted_capabilities?: string[] }, capability: string) =>
  (source.restricted_capabilities ?? []).includes(capability);

/** Date d'effet dépassée : la finalisation attend le cron ou une obligation (spec §4.4). */
export const isPastDate = (iso: string | null | undefined, now: number = Date.now()) => !!iso && Date.parse(iso) <= now;
