import type { User } from "@/api/types";

type MaybeUser = Pick<User, "staff"> | null | undefined;

/** Affichage seulement (DEMO-5) : le serveur reste maître de l'autorisation. */
export const canSeeFeatures = (user: MaybeUser): boolean => !!user?.staff?.is_staff && !!user.staff.backoffice?.features;
export const canSeeFinance = (user: MaybeUser): boolean => !!user?.staff?.is_staff && !!user.staff.backoffice?.finance;
export const canExportFinance = (user: MaybeUser): boolean => canSeeFinance(user) && !!user?.staff?.backoffice?.finance_export;
export const canUseBackoffice = (user: MaybeUser): boolean => canSeeFeatures(user) || canSeeFinance(user);

/** Première page du back-office accessible à ce compte (`null` sans aucun droit). */
export const backofficeHome = (user: MaybeUser): string | null =>
  canSeeFeatures(user) ? "/admin/features" : canSeeFinance(user) ? "/admin/finance" : null;
