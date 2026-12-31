import type { ManagedEvent, OrganizationRole } from "@/api/types";
import type { ActiveContext } from "@/contexts/ActiveContextContext";
import i18n from "@/i18n";
import { describeApiError, isNetworkError, restrictionMeasure } from "@/lib/api-errors";
import { isFieldRefused } from "@/lib/events";
import { apiErrorCode, httpStatus, isRateLimited, retryAfterSeconds } from "@/lib/errors";

// Équipe de contrôle d'un événement (ECA-06-S4). Masquage et textes seulement : le serveur décide de tout.

export const MANAGE_STAFF_CAPABILITY = "event.manage_staff";

type StaffActor = Pick<ActiveContext, "type" | "id" | "capabilities" | "restrictedCapabilities" | "confirmed">;

/** Panneau affiché à qui gère l'équipe, pour un événement de cette organisation ; capacités inconnues : pas de requête. */
export function canSeeStaffPanel(active: StaffActor, event: Pick<ManagedEvent, "organizer" | "status">): boolean {
  if (!active.confirmed || event.status === "CANCELLED") return false;
  if (event.organizer.type !== "ORGANIZATION" || event.organizer.id !== active.id) return false;
  return active.capabilities.includes(MANAGE_STAFF_CAPABILITY) || !!active.restrictedCapabilities?.includes(MANAGE_STAFF_CAPABILITY);
}

/** La capacité existe pour ce rôle mais une mesure la retire : seul l'ajout est refusé. */
export const isStaffAssignBlocked = (active: StaffActor): boolean => !active.capabilities.includes(MANAGE_STAFF_CAPABILITY);

/** Rôles qui contrôlent les entrées sans désignation. */
export const controlsByRole = (role: OrganizationRole): boolean => role === "OWNER" || role === "ADMIN" || role === "EDITOR";

export type StaffRefusal =
  | { kind: "member" }
  | { kind: "permission" }
  | { kind: "restriction"; measure: string | null }
  | { kind: "not_found" }
  | { kind: "event_closed" }
  | { kind: "limit"; limit: number }
  | { kind: "rate_limited"; seconds?: number }
  | { kind: "message"; message: string };

/** Refus d'une désignation ou d'un retrait. Jamais `describeEventError` : son texte accuserait le compte pour un refus d'organisation. */
export function classifyStaffRefusal(error: unknown, action: "assign" | "remove" = "assign"): StaffRefusal {
  if (isNetworkError(error)) return { kind: "message", message: i18n.t(action === "remove" ? "events.staff.errRemoveNetwork" : "events.staff.errNetwork") };
  if (isFieldRefused(error, "membership_id")) return { kind: "member" };
  if (isRateLimited(error)) return { kind: "rate_limited", seconds: retryAfterSeconds(error) };
  const status = httpStatus(error);
  const code = apiErrorCode(error);
  if (status === 404) return { kind: "not_found" };
  if (status === 403 && code === "DENY_PERMISSION") return { kind: "permission" };
  if (status === 403 && code === "DENY_RESTRICTION") return { kind: "restriction", measure: restrictionMeasure(error) };
  if (code === "event_not_editable") return { kind: "event_closed" };
  if (code === "event_staff_limit_reached") {
    // Le nombre vient du serveur, jamais du front
    const limit = (error as { response?: { data?: { limit?: unknown } } }).response?.data?.limit;
    if (typeof limit === "number") return { kind: "limit", limit };
  }
  if (code === "event_staff_not_supported") return { kind: "message", message: i18n.t("events.errors.event_staff_not_supported") };
  return { kind: "message", message: describeApiError(error) };
}
