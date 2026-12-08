import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import apiClient from "@/api/client";
import type { NotificationPreferences, NotificationPreferencesPatch, PushDevice, VapidKey } from "@/api/types";
import { useAuth } from "@/contexts/AuthContext";
import { isPushSupported, urlBase64ToUint8Array } from "@/lib/push";

const BASE = "interactions/";

export const pushKeys = {
  vapid: ["push", "vapid"] as const,
  devices: ["push", "devices"] as const,
  current: ["push", "current-endpoint"] as const,
  prefs: ["push", "preferences"] as const,
};

export const useVapidKey = () =>
  useQuery({ queryKey: pushKeys.vapid, queryFn: async () => (await apiClient.get<VapidKey>(`${BASE}push/vapid-key/`)).data, staleTime: 5 * 60_000 });

export function usePushDevices() {
  const { isAuthenticated } = useAuth();
  return useQuery({
    queryKey: pushKeys.devices,
    queryFn: async () => (await apiClient.get<PushDevice[]>(`${BASE}push/devices/`)).data,
    enabled: isAuthenticated,
  });
}

/** Adresse (endpoint) de l'abonnement push de cet appareil, ou null. */
export function useCurrentPushEndpoint() {
  return useQuery({
    queryKey: pushKeys.current,
    queryFn: async () => {
      if (!isPushSupported()) return null;
      const registration = await navigator.serviceWorker.ready;
      return (await registration.pushManager.getSubscription())?.endpoint ?? null;
    },
    staleTime: 0,
  });
}

export function useEnablePush() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (publicKey: string) => {
      const permission = await Notification.requestPermission();
      if (permission !== "granted") throw new Error("permission_denied");
      const registration = await navigator.serviceWorker.ready;
      const subscription =
        (await registration.pushManager.getSubscription()) ??
        (await registration.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: urlBase64ToUint8Array(publicKey) as BufferSource,
        }));
      await apiClient.post(`${BASE}push/devices/`, subscription.toJSON());
    },
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: pushKeys.devices });
      void queryClient.invalidateQueries({ queryKey: pushKeys.current });
    },
  });
}

export function useDisablePush() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      const registration = await navigator.serviceWorker.ready;
      const subscription = await registration.pushManager.getSubscription();
      if (!subscription) return;
      await apiClient.delete(`${BASE}push/devices/`, { data: { endpoint: subscription.endpoint } });
      await subscription.unsubscribe();
    },
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: pushKeys.devices });
      void queryClient.invalidateQueries({ queryKey: pushKeys.current });
    },
  });
}

export function useRemovePushDevice() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (id: string) => {
      await apiClient.delete(`${BASE}push/devices/${id}/`);
    },
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: pushKeys.devices });
      void queryClient.invalidateQueries({ queryKey: pushKeys.current });
    },
  });
}

export function useNotificationPreferences() {
  const { isAuthenticated } = useAuth();
  return useQuery({
    queryKey: pushKeys.prefs,
    queryFn: async () => (await apiClient.get<NotificationPreferences>(`${BASE}notification-preferences/`)).data,
    enabled: isAuthenticated,
  });
}

export function useUpdateNotificationPreferences() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (patch: NotificationPreferencesPatch) =>
      (await apiClient.patch<NotificationPreferences>(`${BASE}notification-preferences/`, patch)).data,
    onSuccess: (data) => queryClient.setQueryData(pushKeys.prefs, data),
  });
}

/** Désabonnement du résumé par le lien de l'e-mail (public, jeton signé). */
export const useDigestUnsubscribe = () =>
  useMutation({
    mutationFn: async (token: string) =>
      (await apiClient.post<{ digest_enabled: boolean }>(`${BASE}digest/unsubscribe/`, null, { params: { token } })).data,
  });
