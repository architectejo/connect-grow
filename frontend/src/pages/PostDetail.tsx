import { lazy, Suspense, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { ArrowLeft, ChevronRight, Clock, Eye, Heart, Lightbulb, MapPin, Pencil, Repeat, SearchX } from "lucide-react";
import type { Post } from "@/api/types";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { AppShell } from "@/components/layout/AppShell";
import { EmptyState, ErrorState, PostCard, PostGrid, PriceTag, RatingBlock, SellerCard, ShareMenu, SharePrompt, StatusBadge } from "@/components/common";
import { ContactActions } from "@/components/post/ContactActions";
import { useTranslation } from "react-i18next";
import { useFeatures } from "@/hooks/use-features";
import { ContactDialog, ExchangeDialog } from "@/components/post/ContactDialogs";
import { PostGallery } from "@/components/post/PostGallery";
import { ReviewsSection } from "@/components/post/ReviewsSection";
import { useActiveContext } from "@/contexts/ActiveContextContext";
import { useAuth } from "@/contexts/AuthContext";
import { usePost, usePosts, useShareMeta, useToggleFavorite } from "@/hooks/use-marketplace";
import { usePageMeta } from "@/hooks/use-page-meta";
import { loginPath } from "@/lib/auth-paths";
import { allowedChannelsOf } from "@/lib/contact-reveal";
import { formatCount, formatRelativeDate } from "@/lib/format";
import { mediaUrl } from "@/lib/media";
import { getPostBadges, offerAccess, sellerDisplayName } from "@/lib/post";
import { serverShareUrl, shareUrl } from "@/lib/share";
import { cn } from "@/lib/utils";

// Graphique réservé au vendeur : Recharts (≈100 Ko) n'est téléchargé que par lui
const PostStatsCard = lazy(() => import("@/components/post/PostStatsCard").then((m) => ({ default: m.PostStatsCard })));

const safetyTips = ["publicPlace", "checkItem", "noAdvance"] as const;

function DetailSkeleton() {
  const { t } = useTranslation();
  return (
    <div className="grid gap-8 lg:grid-cols-[1fr_380px]" aria-busy>
      <span className="sr-only" role="status">
        {t("postDetail.loading")}
      </span>
      <div className="space-y-4">
        <Skeleton className="aspect-[4/3] w-full rounded-2xl" />
        <Skeleton className="h-40 w-full rounded-2xl" />
      </div>
      <div className="space-y-4">
        <Skeleton className="h-64 w-full rounded-2xl" />
        <Skeleton className="h-48 w-full rounded-2xl" />
      </div>
    </div>
  );
}

function SimilarPosts({ post }: { post: Post }) {
  const { t } = useTranslation();
  const { data = [] } = usePosts({ category: post.category }, 9);
  const toggleFavorite = useToggleFavorite();
  const similar = data.filter((p) => p.id !== post.id).slice(0, 4);
  if (similar.length === 0) return null;

  return (
    <section aria-labelledby="similaires-titre" className="mt-12 border-t pt-10">
      <div className="mb-5 flex items-end justify-between gap-4">
        <h2 id="similaires-titre" className="text-xl font-extrabold md:text-2xl">
          {t("postDetail.similar")}
        </h2>
        <Link to={`/marketplace?category=${post.category}`} className="text-sm font-semibold text-primary hover:underline">
          {t("common.seeAll")}
        </Link>
      </div>
      <PostGrid>
        {similar.map((p) => (
          <PostCard key={p.id} post={p} isFavorite={p.is_favorited} onToggleFavorite={toggleFavorite} />
        ))}
      </PostGrid>
    </section>
  );
}

const PostDetail = () => {
  const { id } = useParams();
  const navigate = useNavigate();
  const location = useLocation();
  const { user, isAuthenticated } = useAuth();
  const { contexts } = useActiveContext();
  const { data: post, isLoading, isError, error, refetch, isRefetching } = usePost(id);
  const toggleFavorite = useToggleFavorite();
  const [contactOpen, setContactOpen] = useState(false);
  const [exchangeOpen, setExchangeOpen] = useState(false);
  const { t } = useTranslation();
  const { exchangeEnabled } = useFeatures();
  const exchangeable = exchangeEnabled && !!post?.is_exchangeable;

  const { data: shareMeta } = useShareMeta(`posts/${id}`, !!post);
  const url = post ? shareUrl(shareMeta?.url ?? post.canonical_url, post.canonical_path ?? `/post/${post.id}`) : undefined;
  usePageMeta(
    post && {
      title: shareMeta?.title ?? post.title,
      description: shareMeta?.description ?? post.description,
      image: shareMeta?.image ?? mediaUrl(post.main_image),
      url,
      siteName: shareMeta?.site_name,
      locale: shareMeta?.locale,
    },
  );

  const notFound = (error as { response?: { status?: number } } | null)?.response?.status === 404;

  if (isLoading) {
    return (
      <AppShell>
        <DetailSkeleton />
      </AppShell>
    );
  }

  if (!post) {
    return (
      <AppShell>
        {isError && !notFound ? (
          <ErrorState onRetry={() => refetch()} isRetrying={isRefetching} />
        ) : (
          <EmptyState
            icon={SearchX}
            title={t("postDetail.notFoundTitle")}
            description={t("postDetail.notFoundText")}
            action={
              <Button asChild>
                <Link to="/marketplace">{t("common.seeMorePosts")}</Link>
              </Button>
            }
          />
        )}
      </AppShell>
    );
  }

  // Droits sur l'offre, déduits des profils du compte (titulaire du profil personnel ou prestataire, membre d'une organisation)
  const access = offerAccess(post, contexts);
  const isOwner = !!user && access.canEdit;
  // Membre sans droit d'édition (analyste) : il ne peut pas contacter sa propre organisation
  const isSellerMember = !isOwner && access.isMember;
  const sellerName = sellerDisplayName(post.seller);
  const badges = getPostBadges(post);
  const requireAuth = (open: () => void) => () => (isAuthenticated ? open() : navigate(loginPath(`/post/${post.id}`)));
  // Seulement pour une offre encore en ligne : l'état de navigation survit au rechargement et au retour en arrière
  const isLive = (post.status ?? "ACTIVE") === "ACTIVE" && !post.is_hidden_by_moderation;
  const shareJustPublished = isOwner && isLive && !!(location.state as { justPublished?: boolean } | null)?.justPublished;
  const shareProps = {
    url: serverShareUrl("offer", post.id, url!),
    title: post.title,
    text: t("postDetail.shareText", { title: post.title }),
  };

  return (
    <AppShell>
      {/* Fil d'Ariane (desktop) et retour (mobile) */}
      <nav aria-label={t("postDetail.breadcrumb")} className="mb-4 hidden items-center gap-1.5 text-sm text-muted-foreground md:flex">
        <Link to="/marketplace" className="hover:text-foreground">
          {t("marketplace.eyebrow")}
        </Link>
        {post.category_name && (
          <>
            <ChevronRight className="h-4 w-4" aria-hidden />
            <Link to={`/marketplace?category=${post.category}`} className="hover:text-foreground">
              {post.category_name}
            </Link>
          </>
        )}
        <ChevronRight className="h-4 w-4" aria-hidden />
        <span className="truncate text-foreground" aria-current="page">
          {post.title}
        </span>
      </nav>
      <div className="-mx-4 flex items-center justify-between px-2 py-2 md:hidden">
        <Button variant="ghost" size="sm" onClick={() => navigate(-1)}>
          <ArrowLeft aria-hidden /> {t("common.back")}
        </Button>
        <div className="flex">
          <ShareMenu {...shareProps} variant="ghost" label={t("postDetail.share")} />
          {!isOwner && (
            <Button
              variant="ghost"
              size="icon"
              onClick={() => toggleFavorite(post)}
              aria-pressed={!!post.is_favorited}
              aria-label={post.is_favorited ? t("post.removeFavorite") : t("post.addFavorite")}
            >
              <Heart className={cn(post.is_favorited && "fill-destructive text-destructive")} />
            </Button>
          )}
        </div>
      </div>

      <div className="grid gap-6 lg:grid-cols-[1fr_380px] lg:gap-8">
        <PostGallery post={post} />

        {/* Colonne d'action : résumé, vendeur, conseils */}
        <aside className="lg:col-start-2 lg:row-span-2 lg:row-start-1">
          <div className="space-y-4 lg:sticky lg:top-24">
            <section className="rounded-2xl border bg-card p-5 shadow-soft sm:p-6">
              {badges.length > 0 && (
                <div className="mb-3 flex flex-wrap gap-1.5">
                  {badges.map((badge) => (
                    <StatusBadge key={badge} kind={badge} size="md" />
                  ))}
                </div>
              )}
              {post.category_name && <p className="text-xs font-bold uppercase tracking-[0.14em] text-primary">{post.category_name}</p>}
              <h1 className="mt-1.5 text-balance text-2xl font-extrabold leading-tight">{post.title}</h1>
              <PriceTag amount={post.price} currency={post.currency} negotiable={post.is_price_negotiable} size="lg" className="mt-4" />

              <RatingBlock kind="offer" rating={post.offer_rating} className="mt-4" />

              <div className="mt-4 flex flex-wrap gap-1.5">
                {post.post_type === "SERVICE" && <StatusBadge kind="service" size="md" />}
                {post.condition && <StatusBadge kind={post.condition} size="md" />}
                {exchangeable && <StatusBadge kind="exchangeable" size="md" />}
              </div>

              <ul className="mt-5 space-y-2 border-t pt-4 text-sm text-muted-foreground">
                <li className="flex items-center gap-2.5">
                  <MapPin className="h-4 w-4 text-primary" aria-hidden /> {t("postDetail.inCommune", { commune: post.commune_name ?? "Kinshasa" })}
                </li>
                <li className="flex items-center gap-2.5">
                  <Clock className="h-4 w-4" aria-hidden /> {t("postDetail.publishedAgo", { date: formatRelativeDate(post.created_at) })}
                </li>
                <li className="flex items-center gap-2.5">
                  <Eye className="h-4 w-4" aria-hidden /> {t("postDetail.views", { count: post.views_count, formatted: formatCount(post.views_count) })}
                  {!!post.favorites_count && (
                    <>
                      <span aria-hidden>·</span>
                      <Heart className="h-4 w-4" aria-hidden /> {post.favorites_count}
                    </>
                  )}
                </li>
              </ul>

              <div className="mt-5 hidden gap-2 md:flex">
                {isOwner ? (
                  <Button asChild className="flex-1">
                    <Link to={`/edit-post/${post.id}`}>
                      <Pencil aria-hidden /> {t("postDetail.editMine")}
                    </Link>
                  </Button>
                ) : (
                  <Button variant="outline" className="flex-1" onClick={() => toggleFavorite(post)} aria-pressed={!!post.is_favorited}>
                    <Heart className={cn(post.is_favorited && "fill-destructive text-destructive")} aria-hidden />
                    {post.is_favorited ? t("postDetail.inFavorites") : t("postDetail.favorite")}
                  </Button>
                )}
                <ShareMenu {...shareProps} className="h-10 w-10 shrink-0" label={t("postDetail.shareLabel")} />
              </div>
            </section>

            {post.seller && (
              <SellerCard
                seller={post.seller}
                rating={post.seller_rating}
                actions={
                  isOwner ? undefined : isSellerMember ? (
                    <p className="text-center text-sm text-muted-foreground">{t("contact.ownOrg")}</p>
                  ) : (
                    <>
                      <ContactActions
                        offerId={post.id}
                        sellerName={sellerName}
                        sellerType={post.seller.context_type}
                        allowedChannels={allowedChannelsOf(post)}
                        onMessage={requireAuth(() => setContactOpen(true))}
                      />
                      {exchangeable && (
                        <Button variant="soft" size="lg" onClick={requireAuth(() => setExchangeOpen(true))}>
                          <Repeat aria-hidden /> {t("exchange.propose")}
                        </Button>
                      )}
                    </>
                  )
                }
              />
            )}

            {!isOwner && (
              <section className="rounded-2xl border border-sun/30 bg-sun/5 p-4">
                <h2 className="flex items-center gap-2 text-sm font-bold">
                  <Lightbulb className="h-4 w-4 text-sun" aria-hidden /> {t("postDetail.safetyTitle")}
                </h2>
                <ul className="mt-2 space-y-1.5 text-sm text-muted-foreground">
                  {safetyTips.map((tip) => (
                    <li key={tip} className="flex gap-2">
                      <span className="mt-2 h-1 w-1 shrink-0 rounded-full bg-muted-foreground" aria-hidden />
                      {t(`postDetail.safetyTips.${tip}`)}
                    </li>
                  ))}
                </ul>
              </section>
            )}
          </div>
        </aside>

        {/* Contenu : description, détails, statistiques, avis */}
        <div className="min-w-0 space-y-6">
          <section aria-labelledby="description-titre" className="rounded-2xl border bg-card p-5 shadow-soft sm:p-6">
            <h2 id="description-titre" className="text-lg font-bold">
              {t("postDetail.description")}
            </h2>
            <p className="mt-3 whitespace-pre-line leading-relaxed text-foreground/90">{post.description}</p>

            <dl className="mt-6 grid grid-cols-2 gap-3 border-t pt-5 text-sm sm:grid-cols-3">
              {[
                { label: t("postDetail.details.type"), value: post.post_type === "SERVICE" ? t("postDetail.details.service") : t("postDetail.details.product") },
                post.condition && { label: t("postDetail.details.condition"), value: t(`badge.${post.condition}`) },
                post.category_name && { label: t("postDetail.details.category"), value: post.category_name },
                post.post_type === "PRODUIT" && post.stock !== undefined && { label: t("postDetail.details.quantity"), value: String(post.stock) },
                !post.is_quote_only && { label: t("postDetail.details.currency"), value: post.currency === "CDF" ? t("postDetail.details.cdf") : t("postDetail.details.usd") },
                exchangeEnabled && { label: t("exchange.summaryLabel"), value: post.is_exchangeable ? t("exchange.accepted") : t("exchange.no") },
              ]
                .filter((item): item is { label: string; value: string } => !!item)
                .map((item) => (
                  <div key={item.label} className="rounded-xl bg-muted/60 p-3">
                    <dt className="text-xs text-muted-foreground">{item.label}</dt>
                    <dd className="mt-0.5 font-semibold">{item.value}</dd>
                  </div>
                ))}
            </dl>
          </section>

          {isOwner && (
            <Suspense fallback={<Skeleton className="h-72 w-full rounded-2xl" />}>
              <PostStatsCard postId={post.id} />
            </Suspense>
          )}

          <ReviewsSection
            postId={post.id}
            isOwner={isOwner}
            currentUserId={user?.id}
            sellerName={sellerName}
            sellerOrganization={
              post.seller.context_type === "ORGANIZATION"
                ? { id: post.seller.context_id, canViewRestrictions: contexts.some((c) => c.type === "ORGANIZATION" && c.id === post.seller.context_id && c.capabilities.includes("org.view_restrictions")) }
                : undefined
            }
          />
        </div>
      </div>

      <SimilarPosts post={post} />

      {/* Barre d'action mobile, à portée de pouce : remplace la barre de navigation sur cette page (voir BottomNav) */}
      <div className="fixed inset-x-0 bottom-0 z-40 border-t bg-background/95 px-4 py-3 pb-safe backdrop-blur-lg md:hidden">
        {isOwner ? (
          <Button asChild className="h-12 w-full rounded-xl">
            <Link to={`/edit-post/${post.id}`}>
              <Pencil aria-hidden /> {t("postDetail.editMine")}
            </Link>
          </Button>
        ) : isSellerMember ? (
          <p className="py-2 text-center text-sm text-muted-foreground">{t("contact.ownOrg")}</p>
        ) : (
          <ContactActions
            layout="bar"
            offerId={post.id}
            sellerName={sellerName}
            sellerType={post.seller?.context_type}
            allowedChannels={allowedChannelsOf(post)}
            onMessage={requireAuth(() => setContactOpen(true))}
          />
        )}
      </div>

      <ContactDialog post={post} open={contactOpen} onOpenChange={setContactOpen} />
      {exchangeable && <ExchangeDialog post={post} open={exchangeOpen} onOpenChange={setExchangeOpen} />}
      {/* Arrivée depuis l'éditeur après une première publication ; l'état est effacé à la fermeture */}
      <SharePrompt
        publication={shareJustPublished ? { kind: "offer", id: post.id, title: post.title } : null}
        onClose={() => navigate(location.pathname + location.search, { replace: true, state: null })}
      />
    </AppShell>
  );
};

export default PostDetail;
