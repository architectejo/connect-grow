import { useEffect } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { refreshSession } from "@/api/client";
import { useAuth } from "@/contexts/AuthContext";
import { accountKeys } from "@/hooks/use-account";
import { messageKeys } from "@/hooks/use-messages";
import { connectRealtime } from "@/lib/realtime";
import { tokenStorage } from "@/lib/tokens";

/** Relie les canaux temps réel au cache React Query pendant la session. N'affiche rien. */
export function RealtimeBridge() {
  const queryClient = useQueryClient();
  const { isAuthenticated, user } = useAuth();
  const userId = user?.id;

  useEffect(() => {
    if (!isAuthenticated || !userId) return;
    const session = { getToken: tokenStorage.getAccess, refreshToken: refreshSession };
    const reload = (queryKey: readonly unknown[]) => void queryClient.invalidateQueries({ queryKey });
    const closeMessaging = connectRealtime("messaging", {
      ...session,
      onReady: () => reload(messageKeys.all),
      onEvent: (event) => {
        reload(messageKeys.conversations);
        if (event.conversation) reload(messageKeys.thread(event.conversation));
      },
    });
    const closeNotifications = connectRealtime("notifications", {
      ...session,
      onReady: () => reload(accountKeys.notifications),
      onEvent: () => reload(accountKeys.notifications),
    });
    return () => {
      closeMessaging();
      closeNotifications();
    };
  }, [isAuthenticated, userId, queryClient]);

  return null;
}
