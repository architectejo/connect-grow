import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import i18n from "@/i18n";
import apiClient, { unwrapList } from "@/api/client";
import type { AccountDeletionBlockers, AppNotification, DashboardStats, Favorite, Post, Uuid, User } from "@/api/types";
import { ME_QUERY_KEY, useAuth } from "@/contexts/AuthContext";
import { marketplaceKeys } from "./use-marketplace";
import { apiErrorMessage } from "@/lib/errors";
import { QUOTA_SUMMARY_KEY, quotaDenial, quotaDenialText } from "@/lib/quota";
import { useRealtimeStatus } from "@/lib/realtime";

export const accountKeys = {
  dashboard: ["account", "dashboard"] as const,
  trash: ["account", "trash"] as const,
  favorites: ["account", "favorites"] as const,
  notifications: ["account", "notifications"] as const,
};

// --- Tableau de bord ---

/**
 * Statistiques du profil actif (`stats.view`). `enabled` à faux quand le profil confirmé n'a pas la capacité
 * (rôle Membre) : aucune requête vouée au refus. Un 403 `DENY_PERMISSION` n'est pas relancé (`shouldRetryQuery`) ;
 * la page le lit avec `isPermissionDenied` (lib/dashboard).
 */
export function useDashboardStats(enabled = true) {
  const { isAuthenticated } = useAuth();
  return useQuery({
    queryKey: accountKeys.dashboard,
    queryFn: async () => (await apiClient.get<DashboardStats>("marketplace/stats/dashboard/")).data,
    enabled: isAuthenticated && enabled,
  });
}

// --- Cycle de vie des annonces (corbeille, CDC 3.10) ---

/** Après une action sur une annonce, toutes les listes concernées sont rechargées. */
function useInvalidatePosts() {
  const queryClient = useQueryClient();
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: marketplaceKeys.all }),
      queryClient.invalidateQueries({ queryKey: accountKeys.trash }),
      queryClient.invalidateQueries({ queryKey: accountKeys.dashboard }),
      queryClient.invalidateQueries({ queryKey: QUOTA_SUMMARY_KEY }),
    ]);
}

export function useTrash() {
  const { isAuthenticated } = useAuth();
  return useQuery({
    queryKey: accountKeys.trash,
    queryFn: async () => unwrapList<Post>((await apiClient.get("marketplace/posts/trash/")).data),
    enabled: isAuthenticated,
  });
}

export function usePostLifecycle() {
  const invalidate = useInvalidatePosts();
  const onError = (error: unknown) => {
    // Quota du plan (restauration) : message neutre, et l'usage affiché se réaligne sur le serveur
    const denial = quotaDenial(error);
    if (denial) {
      toast.info(quotaDenialText(denial));
      return invalidate();
    }
    toast.error(apiErrorMessage(error, i18n.t("feedback.actionFailed")));
  };

  const moveToTrash = useMutation({
    mutationFn: (id: Uuid) => apiClient.post(`marketplace/posts/${id}/soft_delete/`),
    onSuccess: () => {
      toast.success(i18n.t("feedback.movedToTrash"), { description: i18n.t("feedback.movedToTrashHint") });
      return invalidate();
    },
    onError,
  });

  const restore = useMutation({
    mutationFn: (id: Uuid) => apiClient.post(`marketplace/posts/${id}/restore/`),
    onSuccess: () => {
      toast.success(i18n.t("feedback.restored"));
      return invalidate();
    },
    onError,
  });

  const destroy = useMutation({
    mutationFn: (id: Uuid) => apiClient.delete(`marketplace/posts/${id}/hard_delete/`),
    onSuccess: () => {
      toast.success(i18n.t("feedback.deleted"));
      return invalidate();
    },
    onError,
  });

  return { moveToTrash, restore, destroy };
}

// --- Favoris ---

export function useFavorites() {
  const { isAuthenticated } = useAuth();
  return useQuery({
    queryKey: accountKeys.favorites,
    queryFn: async () => unwrapList<Favorite>((await apiClient.get("marketplace/favorites/")).data),
    enabled: isAuthenticated,
  });
}

// --- Notifications (CDC 3.6) ---

export function useNotifications(options: { poll?: boolean } = {}) {
  const { isAuthenticated } = useAuth();
  const realtime = useRealtimeStatus("notifications") === "connected";
  return useQuery({
    queryKey: accountKeys.notifications,
    queryFn: async () => unwrapList<AppNotification>((await apiClient.get("interactions/notifications/")).data),
    enabled: isAuthenticated,
    // Poussées en temps réel ; repli HTTP toutes les 30 s sans WebSocket (pas en arrière-plan)
    refetchInterval: options.poll ? (realtime ? 120_000 : 30_000) : false,
    refetchIntervalInBackground: false,
  });
}

export function useNotificationActions() {
  const queryClient = useQueryClient();
  const setAll = (fn: (items: AppNotification[]) => AppNotification[]) =>
    queryClient.setQueryData<AppNotification[]>(accountKeys.notifications, (items) => (items ? fn(items) : items));

  const markRead = useMutation({
    mutationFn: (id: Uuid) => apiClient.patch(`interactions/notifications/${id}/`, { is_read: true }),
    onMutate: (id) => setAll((items) => items.map((n) => (n.id === id ? { ...n, is_read: true } : n))),
  });

  const markAllRead = useMutation({
    mutationFn: () => apiClient.post("interactions/notifications/mark_all_as_read/"),
    onMutate: () => setAll((items) => items.map((n) => ({ ...n, is_read: true }))),
    onError: () => {
      toast.error(i18n.t("feedback.markReadFailed"));
      return queryClient.invalidateQueries({ queryKey: accountKeys.notifications });
    },
  });

  return { markRead, markAllRead };
}

// --- Profil ---

/** Mise à jour du profil (multipart pour la photo et le logo) ; rafraîchit l'utilisateur courant. */
export function useUpdateProfile() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (data: FormData | Record<string, unknown>) => (await apiClient.patch<User>("accounts/me/", data)).data,
    onSuccess: (user) => {
      queryClient.setQueryData(ME_QUERY_KEY, user);
    },
  });
}

export function useChangePassword() {
  return useMutation({
    mutationFn: (input: { old_password: string; new_password: string }) => apiClient.post("accounts/change-password/", input),
  });
}

/** Blocages à la fermeture du compte (lecture seule, jamais mis en cache durablement). */
export function useAccountDeletionBlockers() {
  const { isAuthenticated } = useAuth();
  return useQuery({
    queryKey: ["account", "deletion-blockers"] as const,
    queryFn: async () => (await apiClient.get<AccountDeletionBlockers>("accounts/me/account-deletion-blockers/")).data,
    enabled: isAuthenticated,
    gcTime: 0,
  });
}
