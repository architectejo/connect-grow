import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Megaphone, Trash2 } from "lucide-react";
import type { OrganizationPost, Uuid } from "@/api/types";
import { EmptyState, ErrorState } from "@/components/common";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useDeletePost, useOrganizationPosts } from "@/hooks/use-organization-page";
import { formatDateTime } from "@/lib/format";
import { mediaUrl } from "@/lib/media";
import { PostComposer } from "./PostComposer";

function PostItem({ post, canManage, onDelete, deleting }: { post: OrganizationPost; canManage: boolean; onDelete: () => void; deleting: boolean }) {
  const { t } = useTranslation();
  const date = formatDateTime(post.created_at);
  return (
    <li className="rounded-2xl border bg-card p-4 shadow-soft">
      <div className="flex items-start justify-between gap-3">
        <time dateTime={post.created_at} className="text-xs text-muted-foreground">
          {date}
        </time>
        {canManage && (
          <Button variant="ghost" size="sm" disabled={deleting} aria-label={t("orgPage.posts.deleteAria", { date })} onClick={onDelete}>
            <Trash2 aria-hidden /> {t("orgPage.posts.delete")}
          </Button>
        )}
      </div>
      <p className="mt-2 whitespace-pre-line text-sm leading-relaxed">{post.body}</p>
      {post.image && (
        <img
          src={mediaUrl(post.image)}
          alt={t("orgPage.posts.imageAlt")}
          loading="lazy"
          className="mt-3 max-h-96 w-full rounded-xl object-cover"
        />
      )}
    </li>
  );
}

/** Onglet Publications : formulaire (si autorisé), fil paginé, états vide/erreur/chargement. */
export function PostsTab({ orgId, canPost }: { orgId: Uuid; canPost: boolean }) {
  const { t } = useTranslation();
  const posts = useOrganizationPosts(orgId);
  const remove = useDeletePost(orgId);
  const [toDelete, setToDelete] = useState<Uuid | null>(null);

  return (
    <div className="space-y-4">
      {canPost && <PostComposer orgId={orgId} />}
      {posts.isLoading ? (
        <div className="space-y-3" role="status" aria-busy>
          <span className="sr-only">{t("states.loading")}</span>
          {[0, 1, 2].map((i) => (
            <Skeleton key={i} className="h-28 w-full rounded-2xl" />
          ))}
        </div>
      ) : posts.isError ? (
        <ErrorState onRetry={() => void posts.refetch()} isRetrying={posts.isRefetching} />
      ) : posts.data.items.length === 0 ? (
        <EmptyState icon={Megaphone} title={t("orgPage.posts.empty")} description={canPost ? t("orgPage.posts.emptyOwner") : undefined} />
      ) : (
        <>
          <ul aria-label={t("orgPage.posts.title")} className="space-y-3">
            {posts.data.items.map((post) => (
              <PostItem
                key={post.id}
                post={post}
                canManage={canPost}
                deleting={remove.isPending && remove.variables === post.id}
                onDelete={() => setToDelete(post.id)}
              />
            ))}
          </ul>
          {posts.hasNextPage && (
            <div className="text-center">
              <Button variant="outline" disabled={posts.isFetchingNextPage} onClick={() => void posts.fetchNextPage()}>
                {t("orgPage.posts.loadMore")}
              </Button>
            </div>
          )}
        </>
      )}
      <AlertDialog open={toDelete !== null} onOpenChange={(open) => !open && setToDelete(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t("orgPage.posts.confirmTitle")}</AlertDialogTitle>
            <AlertDialogDescription>{t("orgPage.posts.confirmBody")}</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{t("orgPage.posts.confirmCancel")}</AlertDialogCancel>
            <AlertDialogAction onClick={() => toDelete && remove.mutate(toDelete)}>{t("orgPage.posts.confirmDelete")}</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
