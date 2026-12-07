import { useConversations } from "@/hooks/use-messages";
import { cn } from "@/lib/utils";

export const UnreadCount = ({ count, className }: { count: number; className?: string }) =>
  count > 0 ? (
    <span
      data-testid="unread-messages"
      className={cn(
        "flex h-4 min-w-4 items-center justify-center rounded-full bg-destructive px-1 text-[10px] font-bold text-destructive-foreground",
        className,
      )}
    >
      {count > 9 ? "9+" : count}
    </span>
  ) : null;

/** Total des messages non lus de la boîte du profil actif (poussé en temps réel, sinon actualisé par HTTP). */
export function UnreadMessagesBadge({ className }: { className?: string }) {
  const { data } = useConversations();
  const total = (data ?? []).reduce((sum, conversation) => sum + (conversation.unread_count ?? 0), 0);
  return <UnreadCount count={total} className={className} />;
}
