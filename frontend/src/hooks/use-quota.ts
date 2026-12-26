import type { Uuid } from "@/api/types";
import { useEntitlementSummary } from "@/hooks/use-billing";
import { readCredits, readQuota, type CreditState, type QuotaCapability, type QuotaState } from "@/lib/quota";

export interface QuotaRead<T> {
  quota: T | null;
  isLoading: boolean;
  isError: boolean;
  isFetching: boolean;
  retry: () => void;
}

interface QuotaOptions {
  enabled?: boolean;
  /** Organisation de l'écran, lue par son chemin (le profil actif peut être un autre). */
  organizationId?: Uuid;
}

function useSummaryRead<T>(read: (data: ReturnType<typeof useEntitlementSummary>["data"]) => T | null, options: QuotaOptions): QuotaRead<T> {
  const { enabled = true, organizationId } = options;
  const summary = useEntitlementSummary(enabled, organizationId);
  // Réponse d'un autre titulaire que celui demandé : jamais utilisée
  const foreign = !!organizationId && !!summary.data && summary.data.holder?.id !== organizationId;
  return {
    // En cas d'erreur (même après une lecture réussie), rien n'est bloqué : le serveur reste le juge
    quota: !enabled || summary.isError || foreign ? null : read(summary.data),
    isLoading: enabled && summary.isLoading,
    isError: enabled && summary.isError,
    isFetching: summary.isFetching,
    retry: () => void summary.refetch(),
  };
}

export function useQuota(capability: QuotaCapability, options: QuotaOptions = {}): QuotaRead<QuotaState> {
  return useSummaryRead((data) => readQuota(data, capability), options);
}

export function useCredits(options: QuotaOptions = {}): QuotaRead<CreditState> {
  return useSummaryRead(readCredits, options);
}
