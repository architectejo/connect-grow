import { useState } from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { BarChart3, Eye, ExternalLink, Heart, Megaphone, MoreVertical, Pencil, Plus, Search, Trash2 } from "lucide-react";
import type { Post } from "@/api/types";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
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
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { AccessDenied, EmptyState, ErrorState, ImageWithFallback } from "@/components/common";
import { useActiveContext, useCan } from "@/contexts/ActiveContextContext";
import { usePostLifecycle } from "@/hooks/use-account";
import { billingAccess } from "@/lib/billing";
import { formatCount, formatRelativeDate } from "@/lib/format";
import { offerPriceLabel } from "@/lib/post";

interface MyPostsListProps {
  posts: Post[];
  isLoading: boolean;
  isError: boolean;
  /** Refus 403 `DENY_PERMISSION` (ou capacité absente du profil confirmé) : message explicite, jamais « Réessayer ». */
  isDenied?: boolean;
  onRetry: () => void;
  /** Quota d'offres atteint : « Publier » reste visible mais désactivé, expliqué par ce texte. */
  publishBlockedHintId?: string;
}

/** Liste « Mes annonces » du tableau de bord vendeur (CDC 3.9). */
export function MyPostsList({ posts, isLoading, isError, isDenied = false, onRetry, publishBlockedHintId }: MyPostsListProps) {
  const { t } = useTranslation();
  const { moveToTrash } = usePostLifecycle();
  const { active, contexts, unavailable = [] } = useActiveContext();
  const canPublish = useCan("offer.publish");
  const canEdit = useCan("offer.edit");
  const canStats = useCan("stats.view");
  const canDelete = useCan("offer.delete");
  const canPromote = billingAccess(active).canBuy;
  // Après la migration d'un ancien compte entreprise, les offres vivent sous l'organisation : on le dit à la place d'un vide trompeur
  // Une organisation suspendue ou archivée n'est plus dans le sélecteur : on renvoie vers son état (L0-09 UX-SUSP 4.4)
  const unavailableHint = active.type === "USER" && unavailable.length > 0;
  const otherProfiles = !unavailableHint && active.type === "USER" && contexts.some((c) => c.type !== "USER");
  const [query, setQuery] = useState("");
  const [trashing, setTrashing] = useState<Post | null>(null);

  const filtered = query.trim()
    ? posts.filter((post) => post.title.toLowerCase().includes(query.trim().toLowerCase()))
    : posts;

  return (
    <section aria-labelledby="mes-annonces-titre" className="rounded-2xl border bg-card shadow-soft">
      <div className="flex flex-col gap-3 border-b p-5 sm:flex-row sm:items-center sm:justify-between sm:p-6">
        <div>
          <h2 id="mes-annonces-titre" className="text-lg font-bold">
            {t("dashboardPage.myPosts.title")}
          </h2>
          {!isDenied && <p className="text-sm text-muted-foreground">{t("dashboardPage.myPosts.online", { count: posts.length })}</p>}
        </div>
        {!isDenied && !canEdit && !canDelete && posts.length > 0 && <p className="text-xs text-muted-foreground sm:order-last sm:w-full">{t("scope.readOnlyOffers")}</p>}
        {!isDenied && posts.length > 4 && (
          <label className="relative sm:w-64">
            <span className="sr-only">{t("dashboardPage.myPosts.searchLabel")}</span>
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
            <input
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder={t("dashboardPage.myPosts.searchPlaceholder")}
              className="h-10 w-full rounded-lg border bg-background pl-9 pr-3 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring"
            />
          </label>
        )}
      </div>

      {isDenied ? (
        <AccessDenied className="m-5" title={t("dashboardPage.roleRestricted.title")} description={t("dashboardPage.myPosts.denied")} />
      ) : isLoading ? (
        <ul className="divide-y">
          {[0, 1, 2].map((i) => (
            <li key={i} className="flex items-center gap-4 p-4 sm:px-6">
              <Skeleton className="h-16 w-16 rounded-xl" />
              <div className="flex-1 space-y-2">
                <Skeleton className="h-4 w-2/3" />
                <Skeleton className="h-3 w-1/3" />
              </div>
            </li>
          ))}
        </ul>
      ) : isError ? (
        <ErrorState onRetry={onRetry} className="m-5 border-0" />
      ) : posts.length === 0 ? (
        <EmptyState
          className="m-5"
          title={t("dashboardPage.myPosts.emptyTitle")}
          description={
            <>
              {t("dashboardPage.myPosts.emptyText")}
              {otherProfiles && <span className="mt-2 block">{t("emptyOffers.otherProfiles")}</span>}
              {unavailableHint && (
                <span className="mt-2 block">
                  {unavailable.length === 1 ? t("emptyOffers.unavailableOrg", { name: unavailable[0].name }) : t("emptyOffers.unavailableOrgs")}
                </span>
              )}
            </>
          }
          action={
            <div className="flex flex-wrap items-center justify-center gap-2">
              {canPublish &&
                (publishBlockedHintId ? (
                  <Button type="button" disabled aria-describedby={publishBlockedHintId}>
                    <Plus aria-hidden /> {t("dashboardPage.myPosts.publishFirst")}
                  </Button>
                ) : (
                  <Button asChild>
                    <Link to="/create-post">
                      <Plus aria-hidden /> {t("dashboardPage.myPosts.publishFirst")}
                    </Link>
                  </Button>
                ))}
              {unavailableHint && (
                <Button asChild variant="outline">
                  <Link to={unavailable.length === 1 ? `/organizations/${unavailable[0].id}` : "/profiles"}>
                    {unavailable.length === 1 ? t("emptyOffers.unavailableOrgLink", { name: unavailable[0].name }) : t("emptyOffers.unavailableOrgsLink")}
                  </Link>
                </Button>
              )}
              {otherProfiles && (
                <Button asChild variant="outline">
                  <Link to="/profiles">{t("emptyOffers.changeProfile")}</Link>
                </Button>
              )}
            </div>
          }
        />
      ) : filtered.length === 0 ? (
        <p className="p-8 text-center text-sm text-muted-foreground">{t("dashboardPage.myPosts.noMatch", { query })}</p>
      ) : (
        <ul className="divide-y">
          {filtered.map((post) => (
            <li key={post.id} className="flex items-center gap-3 p-4 transition-colors hover:bg-muted/40 sm:gap-4 sm:px-6">
              <Link to={`/post/${post.id}`} className="shrink-0 rounded-xl">
                <ImageWithFallback src={post.main_image} alt="" wrapperClassName="h-16 w-16 rounded-xl sm:h-[72px] sm:w-[72px]" />
              </Link>
              <div className="min-w-0 flex-1">
                <Link to={`/post/${post.id}`} className="line-clamp-1 font-semibold hover:text-primary">
                  {post.title}
                </Link>
                <p className="mt-0.5 font-display text-sm font-bold tabular-nums">{offerPriceLabel(post)}</p>
                <p className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-xs text-muted-foreground">
                  <span className="flex items-center gap-1">
                    <Eye className="h-3.5 w-3.5" aria-hidden /> {formatCount(post.views_count)}
                    <span className="sr-only">{t("dashboardPage.myPosts.viewsHidden")}</span>
                  </span>
                  <span className="flex items-center gap-1">
                    <Heart className="h-3.5 w-3.5" aria-hidden /> {post.favorites_count ?? 0}
                    <span className="sr-only">{t("dashboardPage.myPosts.favoritesHidden")}</span>
                  </span>
                  <span>{t("dashboardPage.myPosts.published", { date: formatRelativeDate(post.created_at) })}</span>
                  {post.status && post.status !== "ACTIVE" && (
                    <span className="font-semibold text-foreground">{t(`post.status.${post.status}`)}</span>
                  )}
                </p>
              </div>

              <div className="hidden shrink-0 gap-1 sm:flex">
                {canStats && (
                  <Button asChild variant="ghost" size="icon" aria-label={t("statsPage.openOffer", { title: post.title })}>
                    <Link to={`/stats/offers/${post.id}`}>
                      <BarChart3 />
                    </Link>
                  </Button>
                )}
                {canPromote && (!post.status || post.status === "ACTIVE") && (
                  <Button asChild variant="ghost" size="icon" aria-label={t("pay.promote.actionNamed", { title: post.title })}>
                    <Link to={`/promote/offer/${post.id}`}>
                      <Megaphone />
                    </Link>
                  </Button>
                )}
                {canEdit && (
                  <Button asChild variant="ghost" size="icon" aria-label={t("dashboardPage.myPosts.editLabel", { title: post.title })}>
                    <Link to={`/edit-post/${post.id}`}>
                      <Pencil />
                    </Link>
                  </Button>
                )}
                {canDelete && (
                  <Button
                    variant="ghost"
                    size="icon"
                    className="hover:bg-destructive/10 hover:text-destructive"
                    onClick={() => setTrashing(post)}
                    aria-label={t("dashboardPage.myPosts.trashLabel", { title: post.title })}
                  >
                    <Trash2 />
                  </Button>
                )}
              </div>

              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button variant="ghost" size="icon" className="shrink-0 sm:hidden" aria-label={t("dashboardPage.myPosts.actionsLabel", { title: post.title })}>
                    <MoreVertical />
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end" className="rounded-xl">
                  <DropdownMenuItem asChild className="gap-2">
                    <Link to={`/post/${post.id}`}>
                      <ExternalLink className="h-4 w-4" /> {t("dashboardPage.myPosts.view")}
                    </Link>
                  </DropdownMenuItem>
                  {canStats && (
                    <DropdownMenuItem asChild className="gap-2">
                      <Link to={`/stats/offers/${post.id}`}>
                        <BarChart3 className="h-4 w-4" /> {t("statsPage.open")}
                      </Link>
                    </DropdownMenuItem>
                  )}
                  {canPromote && (!post.status || post.status === "ACTIVE") && (
                    <DropdownMenuItem asChild className="gap-2">
                      <Link to={`/promote/offer/${post.id}`}>
                        <Megaphone className="h-4 w-4" /> {t("pay.promote.action")}
                      </Link>
                    </DropdownMenuItem>
                  )}
                  {canEdit && (
                    <DropdownMenuItem asChild className="gap-2">
                      <Link to={`/edit-post/${post.id}`}>
                        <Pencil className="h-4 w-4" /> {t("common.edit")}
                      </Link>
                    </DropdownMenuItem>
                  )}
                  {canDelete && <DropdownMenuSeparator />}
                  {canDelete && (
                    <DropdownMenuItem className="gap-2 text-destructive focus:text-destructive" onSelect={() => setTrashing(post)}>
                      <Trash2 className="h-4 w-4" /> {t("dashboardPage.myPosts.toTrash")}
                    </DropdownMenuItem>
                  )}
                </DropdownMenuContent>
              </DropdownMenu>
            </li>
          ))}
        </ul>
      )}

      <AlertDialog open={!!trashing} onOpenChange={(open) => !open && setTrashing(null)}>
        <AlertDialogContent className="rounded-2xl">
          <AlertDialogHeader>
            <AlertDialogTitle>{t("dashboardPage.myPosts.trashTitle")}</AlertDialogTitle>
            <AlertDialogDescription>
              {t("dashboardPage.myPosts.trashText", { title: trashing?.title })}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{t("common.cancel")}</AlertDialogCancel>
            <AlertDialogAction
              className="bg-destructive text-destructive-foreground hover:bg-destructive/90"
              onClick={() => trashing && moveToTrash.mutate(trashing.id)}
            >
              {t("dashboardPage.myPosts.toTrash")}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </section>
  );
}
