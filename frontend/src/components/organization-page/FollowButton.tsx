import { Link, useLocation } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { BellRing, UserCheck, UserPlus } from "lucide-react";
import { toast } from "sonner";
import type { FollowTargetType, Uuid } from "@/api/types";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { useAuth } from "@/contexts/AuthContext";
import { useFollowState, useFollowToggle, useNotifyPreference } from "@/hooks/use-follows";
import { describeApiError } from "@/lib/api-errors";
import { loginPath } from "@/lib/auth-paths";

interface FollowButtonProps {
  type: FollowTargetType;
  id: Uuid;
  name: string;
}

/**
 * Bouton Suivre / Ne plus suivre (L1-07). L'état vient du serveur (`follows/<type>/<id>/`) ; l'affichage bascule tout
 * de suite et revient en arrière si le serveur refuse. Masqué pour un membre de l'organisation (`is_own_context`).
 */
export function FollowButton({ type, id, name }: FollowButtonProps) {
  const { t } = useTranslation();
  const { isAuthenticated } = useAuth();
  const location = useLocation();
  const state = useFollowState(type, id);
  const { follow, unfollow } = useFollowToggle(type, id);
  const notify = useNotifyPreference(type, id);

  if (!isAuthenticated) {
    return (
      <Button asChild>
        <Link to={loginPath(location.pathname + location.search)}>
          <UserPlus aria-hidden /> {t("orgPage.loginToFollow")}
        </Link>
      </Button>
    );
  }
  if (state.isLoading) return <Skeleton className="h-10 w-32" aria-hidden />;
  if (state.isError || !state.data) {
    return (
      <Button variant="outline" onClick={() => void state.refetch()} disabled={state.isRefetching}>
        {t("states.retry")}
      </Button>
    );
  }
  const { following, notify_posts, is_own_context } = state.data;
  if (is_own_context) return null;

  const pending = follow.isPending || unfollow.isPending;
  const onError = (error: unknown) => toast.error(describeApiError(error));

  return (
    <div className="flex flex-col items-start gap-2 md:items-end">
      {following ? (
        <Button
          variant="outline"
          disabled={pending}
          aria-label={t("orgPage.unfollowAria", { name })}
          onClick={() => unfollow.mutate(undefined, { onError })}
        >
          <UserCheck aria-hidden /> {t("orgPage.unfollow")}
        </Button>
      ) : (
        <Button disabled={pending} aria-label={t("orgPage.followAria", { name })} onClick={() => follow.mutate(undefined, { onError })}>
          <UserPlus aria-hidden /> {t("orgPage.follow")}
        </Button>
      )}
      {following && (
        <div className="flex items-center gap-2">
          <BellRing className="h-4 w-4 text-muted-foreground" aria-hidden />
          <Label htmlFor={`notify-${id}`} className="text-xs font-normal text-muted-foreground">
            {t("orgPage.notifyPosts")}
          </Label>
          <Switch
            id={`notify-${id}`}
            checked={notify_posts}
            disabled={notify.isPending}
            onCheckedChange={(value) => notify.mutate(value, { onError })}
          />
        </div>
      )}
    </div>
  );
}
