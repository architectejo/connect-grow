import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import apiClient, { unwrapList } from "@/api/client";
import type { FeatureSwitch, FinanceDashboard, FinanceGroupBy, StepUpStatus } from "@/api/types";
import { featuresKeys } from "@/hooks/use-features";
import { shouldRetryQuery } from "@/lib/errors";

export const backofficeKeys = {
  features: ["backoffice", "features"] as const,
  stepUp: ["backoffice", "step-up"] as const,
  finance: (from: string, to: string, groupBy: FinanceGroupBy) => ["backoffice", "finance", from, to, groupBy] as const,
};

export function useFeatureSwitches() {
  return useQuery({
    queryKey: backofficeKeys.features,
    queryFn: async () => unwrapList((await apiClient.get<{ results: FeatureSwitch[] }>("backoffice/features/")).data),
    gcTime: 0,
    retry: shouldRetryQuery,
  });
}

/** Bascule d'un interrupteur ; peut répondre 403 `second_factor_required` (géré par `useStepUp`). */
export function useToggleFeature() {
  const qc = useQueryClient();
  return useMutation({
    networkMode: "always",
    retry: false,
    mutationFn: async ({ key, enabled }: { key: string; enabled: boolean }) =>
      (await apiClient.patch<FeatureSwitch>(`backoffice/features/${key}/`, { enabled })).data,
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: backofficeKeys.features });
      void qc.invalidateQueries({ queryKey: featuresKeys.all });
    },
  });
}

export function useFinanceDashboard(from: string, to: string, groupBy: FinanceGroupBy, enabled = true) {
  return useQuery({
    queryKey: backofficeKeys.finance(from, to, groupBy),
    queryFn: async () => (await apiClient.get<FinanceDashboard>("backoffice/finance/dashboard/", { params: { from, to, group_by: groupBy } })).data,
    enabled,
    gcTime: 0,
    retry: shouldRetryQuery,
  });
}

export function useStepUpStatus(enabled = true) {
  return useQuery({
    queryKey: backofficeKeys.stepUp,
    queryFn: async () => (await apiClient.get<StepUpStatus>("backoffice/step-up/")).data,
    enabled,
    gcTime: 0,
    retry: false,
  });
}

export function useRequestStepUp() {
  return useMutation({
    networkMode: "always",
    retry: false,
    mutationFn: async () => {
      await apiClient.post("backoffice/step-up/request/");
    },
  });
}

export function useConfirmStepUp() {
  const qc = useQueryClient();
  return useMutation({
    networkMode: "always",
    retry: false,
    mutationFn: async (code: string) => (await apiClient.post<{ active: boolean; valid_until: string }>("backoffice/step-up/confirm/", { code })).data,
    onSuccess: () => void qc.invalidateQueries({ queryKey: backofficeKeys.stepUp }),
  });
}
